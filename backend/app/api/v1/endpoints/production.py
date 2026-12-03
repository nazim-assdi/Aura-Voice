import hashlib
import io
import wave
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.core.client_ip import get_client_ip
from app.core.config import settings
from app.core.limits import consume_feature_quota, enforce_rate_limit, refund_feature_quota
from app.engines.registry import get_speech_provider
from app.models import LipSyncJob, ProVoiceEnrollment, VoiceConsentEvent, VoiceProfile
from app.services.audio_processing import process_audio
from app.services.media_features import elevenlabs, sync_labs

router = APIRouter(prefix="/production")
CONSENT_VERSION = "2026-12-03"
PRO_CLONE_CONSENT = (
    "I own this voice or have the speaker's explicit, informed permission to submit "
    "at least 30 minutes of their voice recordings to Cartesia for professional voice training."
)
LIPSYNC_CONSENT = (
    "I have permission to upload this video and audio, and the person shown has agreed "
    "to AI lip-sync alteration of their likeness."
)
AUDIO_TYPES = {
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/ogg": "audio/ogg",
    "audio/flac": "audio/flac",
    "audio/x-flac": "audio/flac",
    "audio/mp4": "audio/mp4",
    "audio/webm": "audio/webm",
    "application/ogg": "audio/ogg",
}


def wav_duration_seconds(content: bytes) -> float:
    """Read duration from PCM WAV headers and reject incomplete/malformed samples."""
    try:
        with wave.open(io.BytesIO(content), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate()
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            if rate < 8000 or rate > 96000:
                raise ValueError("WAV sample rate must be between 8 kHz and 96 kHz.")
            if channels not in {1, 2} or width not in {2, 3, 4}:
                raise ValueError("Use mono or stereo 16-, 24- or 32-bit PCM WAV files.")
            if not frames or rate <= 0:
                raise ValueError("The WAV sample contains no readable audio frames.")
            if frames * channels * width > len(content):
                raise ValueError("The WAV file is incomplete or its audio data is missing.")
            return frames / rate
    except (wave.Error, EOFError) as exc:
        raise ValueError("Professional voice enrollment accepts valid PCM WAV files only.") from exc


def _provider_error(exc: RuntimeError) -> HTTPException:
    return HTTPException(status_code=502, detail=str(exc))


class ElevenLabsSpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice_id: str = Field(min_length=1, max_length=128)
    stability: float = Field(default=0.55, ge=0.0, le=1.0)
    clarity: float = Field(default=0.8, ge=0.0, le=1.0)
    style: float = Field(default=0.0, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.7, le=1.2)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)


class SoundEffectRequest(BaseModel):
    prompt: str = Field(min_length=4, max_length=450)
    duration_seconds: float | None = Field(default=None, ge=0.5, le=30.0)
    loop: bool = False
    prompt_influence: float = Field(default=0.5, ge=0.0, le=1.0)


@router.post("/voices/pro-clones", status_code=201)
async def create_professional_voice_clone(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    files: list[UploadFile] = File(...),
    name: str = Form(min_length=2, max_length=120),
    language: str = Form(default="en", min_length=2, max_length=16),
    consent_confirmed: bool = Form(default=False),
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pro-clone-user:{user.id}", limit=2, window_seconds=86400)
    await enforce_rate_limit(session, f"pro-clone-ip:{get_client_ip(request)[:64]}", limit=5, window_seconds=86400)
    if not consent_confirmed:
        raise HTTPException(
            status_code=400,
            detail={"code": "pro_clone_consent_required", "message": "Explicit speaker permission is required."},
        )
    if not settings.cartesia_api_key.strip():
        raise HTTPException(status_code=503, detail="Cartesia is not configured on the Aura server.")
    if not files or len(files) > 10:
        raise HTTPException(status_code=422, detail="Upload between 1 and 10 WAV training samples.")
    language_code = language.strip().lower().split("-", 1)[0]
    allowed_languages = {"en", "bn", "ar", "hi", "es", "fr", "de", "ja", "pt", "it", "ur", "or"}
    if language_code not in allowed_languages:
        raise HTTPException(status_code=422, detail="This language is not currently enabled for professional clone enrollment.")

    provider = get_speech_provider()
    if not provider.is_ready or not hasattr(provider, "create_dataset"):
        raise HTTPException(status_code=503, detail="Cartesia Professional Voice Clone is unavailable.")
    samples: list[tuple[str, bytes]] = []
    duration_total = 0.0
    total_bytes = 0
    digest = hashlib.sha256()
    try:
        for upload in files:
            if not upload.filename or not upload.filename.lower().endswith(".wav"):
                raise ValueError("Professional clone samples must use the .wav extension.")
            raw = await upload.read(96 * 1024 * 1024 + 1)
            if not raw or len(raw) > 96 * 1024 * 1024:
                raise ValueError("Each WAV sample is limited to 96 MB.")
            duration_total += wav_duration_seconds(raw)
            total_bytes += len(raw)
            if total_bytes > 300 * 1024 * 1024:
                raise ValueError("All training files together are limited to 300 MB.")
            digest.update(raw)
            samples.append((upload.filename[:180], raw))
        if duration_total < 1800:
            raise ValueError(
                f"Cartesia professional cloning requires at least 30 minutes of voice audio. "
                f"Uploaded: {int(duration_total // 60)} minutes."
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await consume_feature_quota(session, user.id, "pro_voice_clone")
    dataset_id: str | None = None
    try:
        dataset_id = await provider.create_dataset(
            name=f"Aura PVC {name.strip()[:80]}",
            description="Speaker-consented professional voice clone enrolled through Aura Voice.",
        )
        for filename, raw in samples:
            await provider.upload_dataset_file(dataset_id, audio=raw, filename=filename)
        fine_tune = await provider.create_fine_tune(
            dataset_id=dataset_id,
            name=name.strip(),
            language=language_code,
            description="Private speaker-consented Aura Voice professional clone.",
        )
        fine_tune_id = str(fine_tune["id"])
        enrollment = ProVoiceEnrollment(
            id=str(uuid4()),
            owner_id=user.id,
            name=name.strip(),
            language=language_code,
            dataset_id=dataset_id,
            fine_tune_id=fine_tune_id,
            status=str(fine_tune.get("status") or "created").lower(),
            source_sha256=digest.hexdigest(),
            total_duration_seconds=int(duration_total),
            consent_version=CONSENT_VERSION,
        )
        session.add(enrollment)
        session.add(VoiceConsentEvent(
            id=str(uuid4()),
            owner_id=user.id,
            voice_profile_id=None,
            action="pro_voice_clone",
            source_sha256=digest.hexdigest(),
            target_voice_id=None,
            consent_text=PRO_CLONE_CONSENT,
            consent_version=CONSENT_VERSION,
        ))
        await session.commit()
    except (RuntimeError, ValueError, KeyError) as exc:
        await session.rollback()
        if dataset_id:
            try:
                await provider.delete_dataset(dataset_id)
            except Exception:
                pass
        await refund_feature_quota(session, user.id, "pro_voice_clone")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception:
        await session.rollback()
        if dataset_id:
            try:
                await provider.delete_dataset(dataset_id)
            except Exception:
                pass
        await refund_feature_quota(session, user.id, "pro_voice_clone")
        raise

    return {
        "id": enrollment.id,
        "name": enrollment.name,
        "language": enrollment.language,
        "status": enrollment.status,
        "duration_seconds": enrollment.total_duration_seconds,
        "files_uploaded": len(samples),
        "source_audio_retained_by_aura": False,
        "note": "The original recordings are uploaded to Cartesia for training. Check this job for completion before using the new voice.",
    }


@router.get("/voices/pro-clones")
async def list_professional_voice_clones(
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pro-clone-list:{user.id}", limit=60)
    rows = await session.scalars(
        select(ProVoiceEnrollment)
        .where(ProVoiceEnrollment.owner_id == user.id)
        .order_by(ProVoiceEnrollment.created_at.desc())
    )
    return {
        "enrollments": [
            {
                "id": row.id,
                "name": row.name,
                "language": row.language,
                "status": row.status,
                "duration_seconds": row.total_duration_seconds,
                "voice_id": row.provider_voice_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/voices/pro-clones/{enrollment_id}")
async def refresh_professional_voice_clone(
    enrollment_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"pro-clone-refresh:{user.id}", limit=30)
    enrollment = await session.scalar(
        select(ProVoiceEnrollment).where(
            ProVoiceEnrollment.id == enrollment_id,
            ProVoiceEnrollment.owner_id == user.id,
        )
    )
    if not enrollment:
        raise HTTPException(status_code=404, detail="Professional clone enrollment not found.")
    provider = get_speech_provider()
    if enrollment.status not in {"completed", "failed"}:
        try:
            status_data = await provider.get_fine_tune(enrollment.fine_tune_id)
            enrollment.status = str(status_data.get("status") or enrollment.status).lower()
            if enrollment.status == "completed" and not enrollment.provider_voice_id:
                voices = await provider.list_fine_tune_voices(enrollment.fine_tune_id)
                if voices:
                    voice_id = str(voices[0]["id"])
                    profile_exists = await session.scalar(
                        select(VoiceProfile).where(VoiceProfile.provider_voice_id == voice_id)
                    )
                    if not profile_exists:
                        session.add(VoiceProfile(
                            id=str(uuid4()),
                            owner_id=user.id,
                            provider_voice_id=voice_id,
                            name=enrollment.name,
                            language=enrollment.language,
                            source_sha256=enrollment.source_sha256,
                            consent_version=enrollment.consent_version,
                        ))
                    enrollment.provider_voice_id = voice_id
            await session.commit()
        except RuntimeError as exc:
            raise _provider_error(exc) from exc
    return {
        "id": enrollment.id,
        "name": enrollment.name,
        "language": enrollment.language,
        "status": enrollment.status,
        "duration_seconds": enrollment.total_duration_seconds,
        "voice_id": enrollment.provider_voice_id,
        "note": "Cartesia reports the training status. A completed voice is added to your private voice library.",
    }


@router.delete("/voices/pro-clones/{enrollment_id}")
async def delete_professional_voice_clone(
    enrollment_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, bool]:
    await enforce_rate_limit(session, f"pro-clone-delete:{user.id}", limit=10)
    enrollment = await session.scalar(
        select(ProVoiceEnrollment).where(
            ProVoiceEnrollment.id == enrollment_id,
            ProVoiceEnrollment.owner_id == user.id,
        )
    )
    if not enrollment:
        raise HTTPException(status_code=404, detail="Professional clone enrollment not found.")
    provider = get_speech_provider()
    try:
        if enrollment.provider_voice_id:
            await provider.delete_voice(enrollment.provider_voice_id)
        await provider.delete_fine_tune(enrollment.fine_tune_id)
        await provider.delete_dataset(enrollment.dataset_id)
    except RuntimeError as exc:
        raise _provider_error(exc) from exc
    if enrollment.provider_voice_id:
        profile = await session.scalar(
            select(VoiceProfile).where(
                VoiceProfile.owner_id == user.id,
                VoiceProfile.provider_voice_id == enrollment.provider_voice_id,
            )
        )
        if profile:
            await session.delete(profile)
    await session.delete(enrollment)
    await session.commit()
    return {"ok": True}


class ElevenLabsSpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice_id: str = Field(min_length=1, max_length=128)
    stability: float = Field(default=0.55, ge=0.0, le=1.0)
    clarity: float = Field(default=0.8, ge=0.0, le=1.0)
    style: float = Field(default=0.0, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.7, le=1.2)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)


class SoundEffectRequest(BaseModel):
    prompt: str = Field(min_length=4, max_length=450)
    duration_seconds: float | None = Field(default=None, ge=0.5, le=30.0)
    loop: bool = False
    prompt_influence: float = Field(default=0.5, ge=0.0, le=1.0)


@router.get("/elevenlabs/voices")
async def list_elevenlabs_voices(
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, object]:
    await enforce_rate_limit(session, f"elevenlabs-voices:{user.id}", limit=30)
    if not elevenlabs.is_ready:
        raise HTTPException(status_code=503, detail="ElevenLabs is not configured on the Aura server.")
    try:
        return {"provider": "elevenlabs", "voices": await elevenlabs.list_voices()}
    except RuntimeError as exc:
        raise _provider_error(exc) from exc


@router.post("/elevenlabs/tts")
async def generate_elevenlabs_speech(
    payload: ElevenLabsSpeechRequest,
    user: CurrentUser,
    session: SessionDep,
) -> Response:
    await enforce_rate_limit(session, f"elevenlabs-tts:{user.id}", limit=10)
    if not elevenlabs.is_ready:
        raise HTTPException(status_code=503, detail="ElevenLabs is not configured on the Aura server.")
    await consume_feature_quota(session, user.id, "elevenlabs_tts", units=len(payload.text))
    try:
        audio = await elevenlabs.synthesize(
            voice_id=payload.voice_id,
            text=payload.text,
            stability=payload.stability,
            clarity=payload.clarity,
            style=payload.style,
            speed=payload.speed,
        )
        if abs(payload.pitch_semitones) > 0.001:
            audio = process_audio(audio, pitch_semitones=payload.pitch_semitones)
    except (ValueError, RuntimeError) as exc:
        await refund_feature_quota(session, user.id, "elevenlabs_tts", units=len(payload.text))
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/audio/process")
async def process_uploaded_audio(
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    pitch_semitones: float = Form(default=0.0, ge=-6.0, le=6.0),
    clarity: float = Form(default=0.0, ge=0.0, le=1.0),
) -> Response:
    await enforce_rate_limit(session, f"audio-process:{user.id}", limit=20)
    media_type = (file.content_type or "").lower().split(";", 1)[0]
    if media_type not in AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Upload WAV, MP3, OGG, FLAC, M4A or WebM audio.")
    content = await file.read(32 * 1024 * 1024 + 1)
    if not content or len(content) > 32 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio processing uploads are limited to 32 MB.")
    await consume_feature_quota(session, user.id, "audio_processing")
    try:
        output = process_audio(content, pitch_semitones=pitch_semitones, clarity=clarity)
    except (ValueError, RuntimeError) as exc:
        await refund_feature_quota(session, user.id, "audio_processing")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(content=output, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/audio/noise-removal")
async def remove_audio_noise(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    consent_confirmed: bool = Form(default=False),
) -> Response:
    await enforce_rate_limit(session, f"noise-removal:{user.id}", limit=10)
    await enforce_rate_limit(session, f"noise-removal-ip:{get_client_ip(request)[:64]}", limit=30)
    if not consent_confirmed:
        raise HTTPException(status_code=400, detail="Confirm permission to upload this recording for AI noise removal.")
    if not elevenlabs.is_ready:
        raise HTTPException(status_code=503, detail="ElevenLabs is required for AI noise removal.")
    media_type = (file.content_type or "").lower().split(";", 1)[0]
    if media_type not in AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Upload WAV, MP3, OGG, FLAC, M4A or WebM audio.")
    content = await file.read(25 * 1024 * 1024 + 1)
    if not content or len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Noise-removal uploads are limited to 25 MB.")
    await consume_feature_quota(session, user.id, "noise_removal")
    try:
        output = await elevenlabs.isolate_audio(
            audio=content, filename=file.filename or "noise-removal-source.wav", media_type=media_type
        )
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "noise_removal")
        raise _provider_error(exc) from exc
    session.add(VoiceConsentEvent(
        id=str(uuid4()), owner_id=user.id, voice_profile_id=None,
        action="noise_removal", source_sha256=hashlib.sha256(content).hexdigest(),
        target_voice_id=None,
        consent_text="I have permission to send this audio to ElevenLabs for audio isolation.",
        consent_version=CONSENT_VERSION,
    ))
    await session.commit()
    return Response(content=output, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/sound-effects")
async def create_sound_effect(payload: SoundEffectRequest, user: CurrentUser, session: SessionDep) -> Response:
    await enforce_rate_limit(session, f"sound-effects:{user.id}", limit=10)
    if not elevenlabs.is_ready:
        raise HTTPException(status_code=503, detail="ElevenLabs is required for prompt-to-SFX.")
    await consume_feature_quota(session, user.id, "sound_effect")
    try:
        audio = await elevenlabs.generate_sound_effect(
            prompt=payload.prompt,
            duration_seconds=payload.duration_seconds,
            loop=payload.loop,
            prompt_influence=payload.prompt_influence,
        )
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "sound_effect")
        raise _provider_error(exc) from exc
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/lipsync", status_code=201)
async def create_lipsync_job(
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    video: UploadFile = File(...),
    audio: UploadFile = File(...),
    consent_confirmed: bool = Form(default=False),
    model: str = Form(default="lipsync-2"),
) -> dict[str, object]:
    await enforce_rate_limit(session, f"lipsync:{user.id}", limit=3, window_seconds=3600)
    await enforce_rate_limit(session, f"lipsync-ip:{get_client_ip(request)[:64]}", limit=10, window_seconds=3600)
    if not consent_confirmed:
        raise HTTPException(status_code=400, detail={
            "code": "lipsync_consent_required",
            "message": "The video speaker's permission is required before AI lip-sync alteration.",
        })
    if not sync_labs.is_ready:
        raise HTTPException(status_code=503, detail="Sync Labs is not configured on the Aura server.")
    if model not in {"lipsync-2", "sync-3"}:
        raise HTTPException(status_code=422, detail="Choose lipsync-2 or sync-3.")
    video_type = (video.content_type or "").lower().split(";", 1)[0]
    audio_type = (audio.content_type or "").lower().split(";", 1)[0]
    if video_type not in {"video/mp4", "application/mp4"}:
        raise HTTPException(status_code=415, detail="Lip-sync video must be MP4.")
    if audio_type not in {"audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp3"}:
        raise HTTPException(status_code=415, detail="Lip-sync audio must be WAV or MP3.")
    video_bytes = await video.read(120 * 1024 * 1024 + 1)
    audio_bytes = await audio.read(32 * 1024 * 1024 + 1)
    if not video_bytes or len(video_bytes) > 120 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Video upload is limited to 120 MB.")
    if not audio_bytes or len(audio_bytes) > 32 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio upload is limited to 32 MB.")
    await consume_feature_quota(session, user.id, "lipsync")
    source_hash = hashlib.sha256(video_bytes + audio_bytes).hexdigest()
    try:
        provider_result = await sync_labs.create_lipsync(
            video=video_bytes,
            video_filename=video.filename or "source-video.mp4",
            audio=audio_bytes,
            audio_filename=audio.filename or "voice-track.wav",
            model=model,
            idempotency_key=str(uuid4()),
        )
    except RuntimeError as exc:
        await refund_feature_quota(session, user.id, "lipsync")
        raise _provider_error(exc) from exc
    job = LipSyncJob(
        id=str(uuid4()), owner_id=user.id, provider_job_id=str(provider_result["id"]),
        model=model, status=str(provider_result.get("status") or "PENDING").upper(),
        output_url=provider_result.get("outputUrl"),
    )
    session.add(job)
    session.add(VoiceConsentEvent(
        id=str(uuid4()), owner_id=user.id, voice_profile_id=None,
        action="video_lipsync", source_sha256=source_hash, target_voice_id=None,
        consent_text=LIPSYNC_CONSENT, consent_version=CONSENT_VERSION,
    ))
    await session.commit()
    return {"id": job.id, "status": job.status, "model": model}


@router.get("/lipsync/{job_id}")
async def get_lipsync_job(job_id: str, user: CurrentUser, session: SessionDep) -> dict[str, object]:
    await enforce_rate_limit(session, f"lipsync-status:{user.id}", limit=60)
    job = await session.scalar(
        select(LipSyncJob).where(LipSyncJob.id == job_id, LipSyncJob.owner_id == user.id)
    )
    if not job:
        raise HTTPException(status_code=404, detail="Lip-sync job not found.")
    if job.status not in {"COMPLETED", "FAILED", "REJECTED", "NO_OP"}:
        try:
            remote = await sync_labs.get_generation(job.provider_job_id)
        except RuntimeError as exc:
            raise _provider_error(exc) from exc
        job.status = str(remote.get("status") or job.status).upper()
        job.output_url = remote.get("outputUrl") or job.output_url
        job.error = remote.get("error") or remote.get("errorCode")
        await session.commit()
    return {"id": job.id, "status": job.status, "model": job.model, "output_url": job.output_url, "error": job.error}
