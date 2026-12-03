import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, SessionDep
from app.core.client_ip import get_client_ip
from app.core.limits import consume_feature_quota, enforce_rate_limit, refund_feature_quota
from app.engines.registry import get_speech_provider
from app.models import PronunciationDictionary, VoiceConsentEvent, VoiceFavorite, VoiceProfile

router = APIRouter(prefix="/voices")


class FavoriteRequest(BaseModel):
    voice_id: str = Field(min_length=1, max_length=128)
    voice_name: str = Field(min_length=1, max_length=120)
    language: str = Field(default="en", min_length=2, max_length=16)


@router.get("")
async def list_voices(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    language: str | None = None,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"voice-library:{user.id}", limit=30)
    await enforce_rate_limit(session, f"voice-library-ip:{get_client_ip(request)}", limit=120)
    provider = get_speech_provider()
    if not provider.is_ready:
        raise HTTPException(
            status_code=503,
            detail={"code": "speech_engine_not_configured", "message": "Configure the Cartesia API key on the backend."},
        )
    try:
        voices = await provider.list_voices(language=language, limit=100)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    owned_profiles = await session.scalars(
        select(VoiceProfile).where(
            VoiceProfile.owner_id == user.id,
            VoiceProfile.revoked_at.is_(None),
        )
    )
    owned_ids = {item.provider_voice_id for item in owned_profiles}
    visible_voices = []
    for voice in voices:
        access = voice.get("access") if isinstance(voice.get("access"), dict) else {}
        is_public = (
            voice.get("is_public") is True
            or voice.get("access") == "public"
            or access.get("type") == "public"
            or access.get("visibility") == "public"
        )
        if voice.get("id") in owned_ids or is_public:
            visible_voices.append(voice)
    return {"provider": provider.name, "voices": visible_voices}


@router.get("/favorites")
async def favorites(user: CurrentUser, session: SessionDep) -> dict[str, object]:
    await enforce_rate_limit(session, f"voice-favorites:{user.id}", limit=120)
    rows = await session.scalars(
        select(VoiceFavorite)
        .where(VoiceFavorite.owner_id == user.id)
        .order_by(VoiceFavorite.created_at.desc())
    )
    return {
        "favorites": [
            {"voice_id": item.voice_id, "voice_name": item.voice_name, "language": item.language}
            for item in rows
        ]
    }


@router.post("/favorites")
async def add_favorite(
    payload: FavoriteRequest,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"voice-favorite-write:{user.id}", limit=60)
    existing = await session.scalar(
        select(VoiceFavorite).where(
            VoiceFavorite.owner_id == user.id,
            VoiceFavorite.voice_id == payload.voice_id,
        )
    )
    if existing:
        return {"ok": True, "voice_id": existing.voice_id}
    session.add(VoiceFavorite(
        id=str(uuid4()),
        owner_id=user.id,
        voice_id=payload.voice_id,
        voice_name=payload.voice_name,
        language=payload.language,
    ))
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
    return {"ok": True, "voice_id": payload.voice_id}


@router.delete("/favorites/{voice_id}")
async def remove_favorite(
    voice_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, bool]:
    await enforce_rate_limit(session, f"voice-favorite-write:{user.id}", limit=60)
    favorite = await session.scalar(
        select(VoiceFavorite).where(
            VoiceFavorite.owner_id == user.id,
            VoiceFavorite.voice_id == voice_id,
        )
    )
    if favorite:
        await session.delete(favorite)
        await session.commit()
    return {"ok": True}


CLONE_MAX_BYTES = 16 * 1024 * 1024
CLONE_CONSENT_VERSION = "2026-12-03"
CLONE_CONSENT_TEXT = (
    "I own this voice or have explicit permission from the voice owner to create and use this clone."
)
AUDIO_TYPES = {
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/ogg": "audio/ogg",
    "application/ogg": "audio/ogg",
    "audio/flac": "audio/flac",
    "audio/x-flac": "audio/flac",
    "audio/webm": "audio/webm",
    "audio/mp4": "audio/mp4",
    "application/octet-stream": "application/octet-stream",
}


def upload_media_type(file: UploadFile) -> str:
    raw = (file.content_type or "application/octet-stream").lower().split(";", 1)[0]
    return AUDIO_TYPES.get(raw, "")


@router.post("/clone", status_code=201)
async def create_voice_clone(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    name: str = Form(min_length=2, max_length=120),
    language: str = Form(default="en", min_length=2, max_length=16),
    consent_confirmed: bool = Form(default=False),
) -> dict[str, object]:
    await enforce_rate_limit(session, f"voice-clone-user:{user.id}", limit=2, window_seconds=86400)
    await enforce_rate_limit(session, f"voice-clone-ip:{get_client_ip(request)[:64]}", limit=5, window_seconds=86400)
    if not consent_confirmed:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "voice_consent_required",
                "message": "Confirm that you own this voice or have explicit permission from its owner before cloning.",
            },
        )
    media_type = upload_media_type(file)
    if not media_type:
        raise HTTPException(status_code=415, detail="Upload WAV, MP3, OGG, FLAC, M4A or WebM audio.")
    content = await file.read(CLONE_MAX_BYTES + 1)
    if not content or len(content) > CLONE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Voice clone samples are limited to 16 MB.")
    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "clone_voice"):
        raise HTTPException(status_code=503, detail="Voice cloning is not configured on this server.")

    await consume_feature_quota(session, user.id, "voice_clone")
    source_hash = hashlib.sha256(content).hexdigest()
    provider_voice_id = None
    try:
        result = await provider.clone_voice(
            audio=content,
            filename=(file.filename or "authorized-voice-sample.wav"),
            media_type=media_type,
            name=name.strip(),
            language=language.split("-", 1)[0].lower(),
        )
        provider_voice_id = result.get("id") if isinstance(result, dict) else None
        if not isinstance(provider_voice_id, str) or not provider_voice_id:
            raise RuntimeError("Cartesia did not return a voice ID.")
        profile = VoiceProfile(
            id=str(uuid4()),
            owner_id=user.id,
            provider_voice_id=provider_voice_id,
            name=name.strip(),
            language=language.split("-", 1)[0].lower(),
            source_sha256=source_hash,
            consent_version=CLONE_CONSENT_VERSION,
        )
        session.add(profile)
        session.add(VoiceConsentEvent(
            id=str(uuid4()),
            owner_id=user.id,
            voice_profile_id=profile.id,
            action="voice_clone",
            source_sha256=source_hash,
            target_voice_id=provider_voice_id,
            consent_text=CLONE_CONSENT_TEXT,
            consent_version=CLONE_CONSENT_VERSION,
        ))
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            try:
                await provider.delete_voice(provider_voice_id)
            except Exception:
                pass
            raise
    except ValueError as exc:
        await refund_feature_quota(session, user.id, "voice_clone")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "voice_clone")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception:
        await refund_feature_quota(session, user.id, "voice_clone")
        raise
    return {
        "id": profile.id,
        "voice_id": profile.provider_voice_id,
        "name": profile.name,
        "language": profile.language,
        "access": "private",
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
        "source_audio_retained": False,
    }


@router.get("/clones")
async def list_voice_clones(user: CurrentUser, session: SessionDep) -> dict[str, object]:
    await enforce_rate_limit(session, f"voice-clones:{user.id}", limit=60)
    rows = await session.scalars(
        select(VoiceProfile)
        .where(VoiceProfile.owner_id == user.id, VoiceProfile.revoked_at.is_(None))
        .order_by(VoiceProfile.created_at.desc())
    )
    return {
        "voices": [
            {
                "id": item.id,
                "voice_id": item.provider_voice_id,
                "name": item.name,
                "language": item.language,
                "access": "private",
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in rows
        ]
    }


@router.delete("/clones/{profile_id}")
async def revoke_voice_clone(
    profile_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, bool]:
    await enforce_rate_limit(session, f"voice-clone-delete:{user.id}", limit=20)
    profile = await session.scalar(
        select(VoiceProfile).where(
            VoiceProfile.id == profile_id,
            VoiceProfile.owner_id == user.id,
            VoiceProfile.revoked_at.is_(None),
        )
    )
    if not profile:
        raise HTTPException(status_code=404, detail="Private voice profile not found.")
    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "delete_voice"):
        raise HTTPException(status_code=503, detail="Voice profile management is unavailable.")
    try:
        await provider.delete_voice(profile.provider_voice_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    profile.revoked_at = datetime.now(timezone.utc)
    await session.commit()
    return {"ok": True}


class PronunciationItem(BaseModel):
    text: str = Field(min_length=1, max_length=120)
    pronunciation: str = Field(min_length=1, max_length=300)
    case_sensitive: bool = False


class PronunciationDictionaryPayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)
    items: list[PronunciationItem] = Field(default_factory=list, max_length=200)


@router.get("/pronunciation-dictionaries")
async def list_pronunciation_dictionaries(
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pronunciation-dictionaries:{user.id}", limit=60)
    rows = await session.scalars(
        select(PronunciationDictionary)
        .where(PronunciationDictionary.owner_id == user.id)
        .order_by(PronunciationDictionary.created_at.desc())
    )
    return {
        "dictionaries": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in rows
        ]
    }


@router.post("/pronunciation-dictionaries", status_code=201)
async def create_pronunciation_dictionary(
    payload: PronunciationDictionaryPayload,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pronunciation-dictionary-create:{user.id}", limit=20)
    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "create_pronunciation_dictionary"):
        raise HTTPException(status_code=503, detail="Pronunciation dictionaries are not configured.")
    await consume_feature_quota(session, user.id, "dictionary")
    try:
        result = await provider.create_pronunciation_dictionary(
            name=payload.name.strip(),
            description=payload.description.strip(),
            items=[item.model_dump() for item in payload.items],
        )
        provider_id = result.get("id") if isinstance(result, dict) else None
        if not isinstance(provider_id, str) or not provider_id:
            raise RuntimeError("Cartesia did not return a dictionary ID.")
        record = PronunciationDictionary(
            id=str(uuid4()),
            owner_id=user.id,
            provider_dictionary_id=provider_id,
            name=payload.name.strip(),
            description=payload.description.strip(),
        )
        session.add(record)
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            try:
                await provider.delete_pronunciation_dictionary(provider_id)
            except Exception:
                pass
            raise
    except (ValueError, RuntimeError) as exc:
        await refund_feature_quota(session, user.id, "dictionary")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception:
        await refund_feature_quota(session, user.id, "dictionary")
        raise
    return {"id": record.id, "name": record.name, "description": record.description, "items_count": len(payload.items)}


@router.patch("/pronunciation-dictionaries/{dictionary_id}")
async def update_pronunciation_dictionary(
    dictionary_id: str,
    payload: PronunciationDictionaryPayload,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pronunciation-dictionary-update:{user.id}", limit=30)
    record = await session.scalar(
        select(PronunciationDictionary).where(
            PronunciationDictionary.id == dictionary_id,
            PronunciationDictionary.owner_id == user.id,
        )
    )
    if not record:
        raise HTTPException(status_code=404, detail="Pronunciation dictionary not found.")
    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "update_pronunciation_dictionary"):
        raise HTTPException(status_code=503, detail="Pronunciation dictionary management is unavailable.")
    try:
        await provider.update_pronunciation_dictionary(
            record.provider_dictionary_id,
            name=payload.name.strip(),
            description=payload.description.strip(),
            items=[item.model_dump() for item in payload.items],
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record.name = payload.name.strip()
    record.description = payload.description.strip()
    await session.commit()
    return {"id": record.id, "name": record.name, "description": record.description}


@router.delete("/pronunciation-dictionaries/{dictionary_id}")
async def delete_pronunciation_dictionary(
    dictionary_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, bool]:
    await enforce_rate_limit(session, f"pronunciation-dictionary-delete:{user.id}", limit=20)
    record = await session.scalar(
        select(PronunciationDictionary).where(
            PronunciationDictionary.id == dictionary_id,
            PronunciationDictionary.owner_id == user.id,
        )
    )
    if not record:
        raise HTTPException(status_code=404, detail="Pronunciation dictionary not found.")
    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "delete_pronunciation_dictionary"):
        raise HTTPException(status_code=503, detail="Pronunciation dictionary management is unavailable.")
    try:
        await provider.delete_pronunciation_dictionary(record.provider_dictionary_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    await session.delete(record)
    await session.commit()
    return {"ok": True}
