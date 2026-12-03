import httpx

from app.core.config import settings


class ElevenLabsService:
    BASE_URL = "https://api.elevenlabs.io"

    @property
    def is_ready(self) -> bool:
        return bool(settings.elevenlabs_api_key.strip())

    def _headers(self) -> dict[str, str]:
        return {"xi-api-key": settings.elevenlabs_api_key}

    async def list_voices(self) -> list[dict[str, object]]:
        if not self.is_ready:
            raise RuntimeError("ElevenLabs is not configured on the Aura server.")
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds) as client:
                response = await client.get(
                    f"{self.BASE_URL}/v2/voices",
                    headers=self._headers(),
                    params={"page_size": 100},
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to ElevenLabs voice library.") from exc
        if not response.is_success:
            raise RuntimeError(f"ElevenLabs voice library returned HTTP {response.status_code}.")
        payload = response.json()
        rows = payload.get("voices", []) if isinstance(payload, dict) else []
        return [
            {
                "voice_id": item.get("voice_id"),
                "name": item.get("name") or "Unnamed voice",
                "category": item.get("category"),
                "preview_url": item.get("preview_url"),
            }
            for item in rows
            if isinstance(item, dict) and item.get("voice_id")
        ]

    async def synthesize(
        self,
        *,
        voice_id: str,
        text: str,
        stability: float,
        clarity: float,
        style: float,
        speed: float,
    ) -> bytes:
        if not self.is_ready:
            raise RuntimeError("ElevenLabs is not configured on the Aura server.")
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds * 2) as client:
                response = await client.post(
                    f"{self.BASE_URL}/v1/text-to-speech/{voice_id}",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    params={"output_format": "mp3_44100_128"},
                    json={
                        "text": text,
                        "model_id": settings.elevenlabs_tts_model_id,
                        "voice_settings": {
                            "stability": stability,
                            "similarity_boost": clarity,
                            "style": style,
                            "use_speaker_boost": True,
                            "speed": speed,
                        },
                    },
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("ElevenLabs TTS timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to ElevenLabs TTS.") from exc
        if not response.is_success:
            raise RuntimeError(f"ElevenLabs TTS returned HTTP {response.status_code}.")
        if not response.content:
            raise RuntimeError("ElevenLabs returned an empty speech file.")
        return response.content

    async def generate_sound_effect(
        self,
        *,
        prompt: str,
        duration_seconds: float | None,
        loop: bool,
        prompt_influence: float,
    ) -> bytes:
        if not self.is_ready:
            raise RuntimeError("ElevenLabs is not configured on the Aura server.")
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds * 2) as client:
                response = await client.post(
                    f"{self.BASE_URL}/v1/sound-generation",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    params={"output_format": "mp3_44100_128"},
                    json={
                        "text": prompt,
                        "model_id": "eleven_text_to_sound_v3",
                        "duration_seconds": duration_seconds,
                        "loop": loop,
                        "prompt_influence": prompt_influence,
                    },
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("ElevenLabs sound-effect generation timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to ElevenLabs sound generation.") from exc
        if not response.is_success:
            raise RuntimeError(f"ElevenLabs sound-effect generation returned HTTP {response.status_code}.")
        if not response.content:
            raise RuntimeError("ElevenLabs returned an empty sound effect.")
        return response.content

    async def isolate_audio(self, *, audio: bytes, filename: str, media_type: str) -> bytes:
        if not self.is_ready:
            raise RuntimeError("ElevenLabs is not configured on the Aura server.")
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds * 3) as client:
                response = await client.post(
                    f"{self.BASE_URL}/v1/audio-isolation/stream",
                    headers=self._headers(),
                    files={"audio": (filename, audio, media_type)},
                    data={"file_format": "other"},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("AI noise removal timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to ElevenLabs audio isolation.") from exc
        if not response.is_success:
            raise RuntimeError(f"ElevenLabs audio isolation returned HTTP {response.status_code}.")
        if not response.content:
            raise RuntimeError("ElevenLabs returned an empty isolated audio file.")
        return response.content


class SyncLabsService:
    BASE_URL = "https://api.sync.so"

    @property
    def is_ready(self) -> bool:
        return bool(settings.sync_api_key.strip())

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": settings.sync_api_key}

    async def _upload_asset(
        self, *, filename: str, media_type: str, content: bytes, asset_type: str
    ) -> str:
        if not self.is_ready:
            raise RuntimeError("Sync Labs is not configured on the Aura server.")
        async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds * 3) as client:
            try:
                presign = await client.post(
                    f"{self.BASE_URL}/v2/assets/upload",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    json={"fileName": filename, "contentType": media_type, "size": len(content)},
                )
                if not presign.is_success:
                    raise RuntimeError(f"Sync Labs upload reservation failed (HTTP {presign.status_code}).")
                reservation = presign.json()
                upload_url = reservation.get("uploadUrl")
                canonical_url = reservation.get("url")
                if not isinstance(upload_url, str) or not isinstance(canonical_url, str):
                    raise RuntimeError("Sync Labs returned an invalid upload reservation.")
                uploaded = await client.put(
                    upload_url, content=content, headers={"Content-Type": media_type}
                )
                if not uploaded.is_success:
                    raise RuntimeError(f"Sync Labs media upload failed (HTTP {uploaded.status_code}).")
                registered = await client.post(
                    f"{self.BASE_URL}/v2/assets",
                    headers={**self._headers(), "Content-Type": "application/json"},
                    json={"url": canonical_url, "type": asset_type, "name": filename},
                )
                if not registered.is_success:
                    raise RuntimeError(f"Sync Labs asset registration failed (HTTP {registered.status_code}).")
                asset = registered.json()
                if not isinstance(asset, dict) or not isinstance(asset.get("id"), str):
                    raise RuntimeError("Sync Labs did not return a registered asset ID.")
                return asset["id"]
            except httpx.TimeoutException as exc:
                raise RuntimeError("Sync Labs media upload timed out.") from exc
            except httpx.RequestError as exc:
                raise RuntimeError("Could not connect to Sync Labs media storage.") from exc

    async def create_lipsync(
        self,
        *,
        video: bytes,
        video_filename: str,
        audio: bytes,
        audio_filename: str,
        model: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        video_id = await self._upload_asset(
            filename=video_filename, media_type="video/mp4", content=video, asset_type="VIDEO"
        )
        audio_type = "audio/mpeg" if audio_filename.lower().endswith(".mp3") else "audio/wav"
        audio_id = await self._upload_asset(
            filename=audio_filename, media_type=audio_type, content=audio, asset_type="AUDIO"
        )
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds) as client:
                response = await client.post(
                    f"{self.BASE_URL}/v2/generate",
                    headers={
                        **self._headers(),
                        "Content-Type": "application/json",
                        "Idempotency-Key": idempotency_key,
                    },
                    json={
                        "model": model,
                        "input": [
                            {"type": "video", "assetId": video_id},
                            {"type": "audio", "assetId": audio_id},
                        ],
                    },
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Sync Labs lip-sync request timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Sync Labs generation API.") from exc
        if not response.is_success:
            raise RuntimeError(f"Sync Labs lip-sync creation failed (HTTP {response.status_code}).")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise RuntimeError("Sync Labs did not return a generation ID.")
        return payload

    async def get_generation(self, generation_id: str) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Sync Labs is not configured on the Aura server.")
        try:
            async with httpx.AsyncClient(timeout=settings.external_api_timeout_seconds) as client:
                response = await client.get(
                    f"{self.BASE_URL}/v2/generate/{generation_id}",
                    headers=self._headers(),
                    params={"wait": "true", "timeout": "10"},
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not retrieve Sync Labs lip-sync status.") from exc
        if not response.is_success:
            raise RuntimeError(f"Sync Labs status returned HTTP {response.status_code}.")
        payload = response.json()
        return payload if isinstance(payload, dict) else {}


elevenlabs = ElevenLabsService()
sync_labs = SyncLabsService()
