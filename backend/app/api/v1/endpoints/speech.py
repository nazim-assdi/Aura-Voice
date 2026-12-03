import hashlib
import html
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, SessionDep
from app.core.client_ip import get_client_ip
from app.core.limits import (
    consume_feature_quota,
    consume_generation_quota,
    enforce_rate_limit,
    refund_feature_quota,
    refund_generation_quota,
)
from app.engines.registry import get_speech_provider
from app.models import PronunciationDictionary, VoiceConsentEvent, VoiceProfile

router = APIRouter()


class SpeechGenerateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    language: str = Field(default="en", min_length=2, max_length=16)
    audio_format: Literal["wav", "mp3"] = "wav"
    voice_profile_id: str | None = Field(default=None, max_length=128)
    speed: float = Field(default=1.0, ge=0.6, le=1.5)
    volume: float = Field(default=1.0, ge=0.5, le=2.0)
    emotion: Literal[
        "neutral", "happy", "excited", "enthusiastic", "content", "peaceful",
        "calm", "grateful", "affectionate", "sympathetic", "curious",
        "angry", "frustrated", "sad", "melancholic", "disappointed",
        "apologetic", "hesitant", "confused", "anxious", "scared",
        "proud", "confident", "skeptical", "contemplative", "determined",
    ] | None = None
    pronunciation_dict_id: str | None = Field(default=None, max_length=36)
    emphasis_phrases: list[str] = Field(default_factory=list, max_length=20)


def _cartesia_emphasis_text(text: str, phrases: list[str]) -> str:
    """Escape caller text and apply Cartesia's supported volume tag to selected phrases."""
    safe_text = html.escape(text, quote=False)
    selected = sorted(
        {item.strip() for item in phrases if item and item.strip()},
        key=len,
        reverse=True,
    )
    for phrase in selected:
        if len(phrase) > 120:
            raise HTTPException(status_code=422, detail="Each emphasis phrase is limited to 120 characters.")
        safe_phrase = html.escape(phrase, quote=False)
        safe_text = re.sub(
            re.escape(safe_phrase),
            lambda match: f'<volume ratio="1.25"/>{match.group(0)}<volume ratio="1"/>',
            safe_text,
            count=5,
            flags=re.IGNORECASE,
        )
    return safe_text


def client_bucket(request: Request) -> str:
    host = get_client_ip(request)
    return host[:64]


@router.get("/voices")
async def list_voices(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    language: str | None = Query(default=None, min_length=2, max_length=16),
    limit: int = Query(default=100, ge=1, le=100),
) -> dict[str, object]:
    await enforce_rate_limit(session, f"voices-user:{user.id}", limit=30)
    await enforce_rate_limit(session, f"voices-ip:{client_bucket(request)}", limit=120)
    provider = get_speech_provider()
    if not provider.is_ready:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "speech_engine_not_configured",
                "message": "Cartesia is not configured. Add the backend API key.",
            },
        )
    try:
        voices = await provider.list_voices(language=language, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "voice_catalogue_unavailable", "message": str(exc)},
        ) from exc

    # The Cartesia account can contain private profiles made by other Aura users.
    # Only show public voices and the signed-in user's own private clones.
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


@router.post("/generate")
async def generate_speech(
    payload: SpeechGenerateRequest,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> Response:
    await enforce_rate_limit(session, f"tts-user:{user.id}", limit=10)
    await enforce_rate_limit(session, f"tts-ip:{client_bucket(request)}", limit=60)

    provider = get_speech_provider()
    if not provider.is_ready:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "speech_engine_not_configured",
                "message": "Configure a valid Cartesia API key on the backend.",
            },
        )

    if payload.voice_profile_id:
        await _target_voice_is_allowed(
            target_voice_id=payload.voice_profile_id,
            language=payload.language,
            owner_id=user.id,
            session=session,
            provider=provider,
        )

    provider_dictionary_id = None
    if payload.pronunciation_dict_id:
        dictionary = await session.scalar(
            select(PronunciationDictionary).where(
                PronunciationDictionary.id == payload.pronunciation_dict_id,
                PronunciationDictionary.owner_id == user.id,
            )
        )
        if not dictionary:
            raise HTTPException(status_code=404, detail="Pronunciation dictionary not found.")
        provider_dictionary_id = dictionary.provider_dictionary_id

    await consume_generation_quota(session, user.id, len(payload.text))
    try:
        audio_bytes = await provider.synthesize(
            text=_cartesia_emphasis_text(payload.text, payload.emphasis_phrases),
            language=payload.language,
            audio_format=payload.audio_format,
            voice_profile_id=payload.voice_profile_id,
            speed=payload.speed,
            volume=payload.volume,
            emotion=payload.emotion,
            pronunciation_dict_id=provider_dictionary_id,
        )
    except ValueError as exc:
        await refund_generation_quota(session, user.id, len(payload.text))
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        await refund_generation_quota(session, user.id, len(payload.text))
        raise HTTPException(
            status_code=502,
            detail={"code": "speech_generation_failed", "message": str(exc)},
        ) from exc
    except Exception:
        await refund_generation_quota(session, user.id, len(payload.text))
        raise

    media_type = "audio/mpeg" if payload.audio_format == "mp3" else "audio/wav"
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


VOICE_AUDIO_TYPES = {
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
    "video/mp4": "video/mp4",
    "application/octet-stream": "application/octet-stream",
}
VOICE_CONSENT_VERSION = "2026-12-03"
VOICE_CHANGE_CONSENT = (
    "I have permission to upload and transform this source recording, "
    "and I have permission to use the selected target voice."
)
WATERMARK_CONSENT = "I have the right to upload and analyze this audio file."


def validated_audio_type(file: UploadFile) -> str:
    raw = (file.content_type or "application/octet-stream").lower().split(";", 1)[0]
    return VOICE_AUDIO_TYPES.get(raw, "")


async def _target_voice_is_allowed(
    *,
    target_voice_id: str,
    language: str,
    owner_id: str,
    session: SessionDep,
    provider,
) -> VoiceProfile | None:
    own_profile = await session.scalar(
        select(VoiceProfile).where(
            VoiceProfile.owner_id == owner_id,
            VoiceProfile.provider_voice_id == target_voice_id,
            VoiceProfile.revoked_at.is_(None),
        )
    )
    if own_profile:
        return own_profile
    try:
        catalogue = await provider.list_voices(language=language, limit=100)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    for item in catalogue:
        access = item.get("access") if isinstance(item.get("access"), dict) else {}
        is_public = (
            item.get("is_public") is True
            or item.get("access") == "public"
            or access.get("type") == "public"
            or access.get("visibility") == "public"
        )
        if item.get("id") == target_voice_id and is_public:
            return None
    raise HTTPException(
        status_code=404,
        detail="Choose a public library voice or a private clone owned by your account.",
    )


@router.post("/voice-changer")
async def change_voice(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    target_voice_id: str = Form(min_length=1, max_length=128),
    language: str = Form(default="en", min_length=2, max_length=16),
    consent_confirmed: bool = Form(default=False),
) -> Response:
    await enforce_rate_limit(session, f"voice-change-user:{user.id}", limit=10)
    await enforce_rate_limit(session, f"voice-change-ip:{client_bucket(request)}", limit=30)
    if not consent_confirmed:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "voice_change_consent_required",
                "message": "Confirm that you have permission to use the source recording and target voice.",
            },
        )
    media_type = validated_audio_type(file)
    if not media_type:
        raise HTTPException(status_code=415, detail="Upload WAV, MP3, OGG, FLAC, M4A or WebM audio.")
    content = await file.read(16 * 1024 * 1024 + 1)
    if not content or len(content) > 16 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Voice conversion source files are limited to 16 MB.")

    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "voice_changer"):
        raise HTTPException(status_code=503, detail="Voice conversion is not configured on this server.")
    own_profile = await _target_voice_is_allowed(
        target_voice_id=target_voice_id,
        language=language,
        owner_id=user.id,
        session=session,
        provider=provider,
    )
    await consume_feature_quota(session, user.id, "voice_change")
    source_hash = hashlib.sha256(content).hexdigest()
    try:
        audio = await provider.voice_changer(
            audio=content,
            filename=(file.filename or "voice-source.wav"),
            media_type=media_type,
            target_voice_id=target_voice_id,
            audio_format="mp3",
        )
    except ValueError as exc:
        await refund_feature_quota(session, user.id, "voice_change")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "voice_change")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    session.add(VoiceConsentEvent(
        id=str(uuid4()),
        owner_id=user.id,
        voice_profile_id=own_profile.id if own_profile else None,
        action="voice_change",
        source_sha256=source_hash,
        target_voice_id=target_voice_id,
        consent_text=VOICE_CHANGE_CONSENT,
        consent_version=VOICE_CONSENT_VERSION,
    ))
    await session.commit()
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/watermark/detect")
async def detect_audio_watermark(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    consent_confirmed: bool = Form(default=False),
) -> dict[str, object]:
    await enforce_rate_limit(session, f"watermark-user:{user.id}", limit=20)
    await enforce_rate_limit(session, f"watermark-ip:{client_bucket(request)}", limit=40)
    if not consent_confirmed:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "audio_upload_consent_required",
                "message": "Confirm that you have the right to upload this audio for watermark analysis.",
            },
        )
    media_type = validated_audio_type(file)
    if not media_type:
        raise HTTPException(status_code=415, detail="Upload WAV, MP3, OGG, FLAC, M4A or WebM audio.")
    content = await file.read(32 * 1024 * 1024 + 1)
    if not content or len(content) > 32 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Watermark analysis files are limited to 32 MB.")

    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "detect_watermark"):
        raise HTTPException(status_code=503, detail="Watermark detection is not configured.")
    await consume_feature_quota(session, user.id, "watermark")
    try:
        result = await provider.detect_watermark(
            audio=content,
            filename=(file.filename or "audio-to-check.wav"),
            media_type=media_type,
        )
    except ValueError as exc:
        await refund_feature_quota(session, user.id, "watermark")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "watermark")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    session.add(VoiceConsentEvent(
        id=str(uuid4()),
        owner_id=user.id,
        voice_profile_id=None,
        action="watermark_check",
        source_sha256=hashlib.sha256(content).hexdigest(),
        target_voice_id=None,
        consent_text=WATERMARK_CONSENT,
        consent_version=VOICE_CONSENT_VERSION,
    ))
    await session.commit()
    return result
