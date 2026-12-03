import httpx

from app.core.config import settings


class CartesiaSpeechProvider:
    """Cartesia Sonic text-to-speech adapter.

    The API key is only read by the backend and is never returned to clients.
    """

    BASE_URL = "https://api.cartesia.ai"

    @property
    def name(self) -> str:
        return "cartesia"

    @property
    def is_ready(self) -> bool:
        return bool(settings.cartesia_api_key.strip())

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {settings.cartesia_api_key}",
            "Cartesia-Version": settings.cartesia_version,
            "Content-Type": "application/json",
        }

    async def synthesize(
        self,
        *,
        text: str,
        language: str,
        audio_format: str,
        voice_profile_id: str | None = None,
        speed: float = 1.0,
        volume: float = 1.0,
        emotion: str | None = None,
        pronunciation_dict_id: str | None = None,
    ) -> bytes:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured. Add AURA_CARTESIA_API_KEY to the backend environment.")
        if audio_format not in {"wav", "mp3"}:
            raise ValueError("Cartesia output must be WAV or MP3.")

        voice_id = (voice_profile_id or settings.cartesia_voice_id).strip()
        if not voice_id:
            raise RuntimeError("No Cartesia voice is configured. Set AURA_CARTESIA_VOICE_ID.")

        payload = {
            "model_id": settings.cartesia_model_id,
            "transcript": text,
            "voice": {"mode": "id", "id": voice_id},
            "language": language,
            "output_format": (
                {
                    "container": "mp3",
                    "sample_rate": 44100,
                    "bit_rate": 128000,
                }
                if audio_format == "mp3"
                else {
                    "container": "wav",
                    "encoding": "pcm_s16le",
                    "sample_rate": 44100,
                }
            ),
            "normalization": "auto",
            **(
                {"pronunciation_dict_id": pronunciation_dict_id}
                if pronunciation_dict_id
                else {}
            ),
            "generation_config": {
                "speed": speed,
                "volume": volume,
                **(
                    {"emotion": emotion}
                    if emotion and language.strip().split("-", 1)[0].lower() == "en"
                    else {}
                ),
            },
        }

        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.post(
                    f"{self.BASE_URL}/tts/bytes",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia timed out while generating speech. Please try again.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia. Check the backend network connection.") from exc

        if not response.is_success:
            try:
                error_data = response.json()
                message = error_data.get("message") or error_data.get("error") or "Request rejected"
            except ValueError:
                message = "Request rejected"
            raise RuntimeError(f"Cartesia returned HTTP {response.status_code}: {str(message)[:240]}")

        if not response.content:
            raise RuntimeError("Cartesia returned an empty audio response.")
        return response.content

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        media_type: str,
        language: str,
    ) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured. Add AURA_CARTESIA_API_KEY.")
        if len(audio) > 25 * 1024 * 1024:
            raise ValueError("Audio uploads are limited to 25 MB.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 4) as client:
                response = await client.post(
                    f"{self.BASE_URL}/stt",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    data={"model": settings.cartesia_stt_model_id, "language": language},
                    files={"file": (filename, audio, media_type)},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia transcription timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia STT.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia STT returned HTTP {response.status_code}.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid transcription response.") from exc
        return {
            "text": payload.get("text", ""),
            "language": payload.get("language", language),
            "duration": payload.get("duration"),
            "words": payload.get("words", []),
        }

    async def list_voices(
        self,
        *,
        language: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, object]]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured. Add AURA_CARTESIA_API_KEY to the backend environment.")

        params: dict[str, str | int] = {"limit": max(1, min(limit, 100))}
        if language:
            params["language"] = language

        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.get(
                    f"{self.BASE_URL}/voices",
                    headers=self._headers(),
                    params=params,
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia voice catalogue request timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to the Cartesia voice catalogue.") from exc

        if not response.is_success:
            raise RuntimeError(f"Cartesia voice catalogue returned HTTP {response.status_code}.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid voice catalogue response.") from exc

        voices = payload.get("data", []) if isinstance(payload, dict) else []
        return [
            {
                "id": voice.get("id"),
                "name": voice.get("name") or "Unnamed voice",
                "language": voice.get("language"),
                "tagline": voice.get("tagline") or "",
                "gender": voice.get("gender"),
                "is_public": voice.get("is_public"),
                "is_owner": voice.get("is_owner"),
                "access": voice.get("access"),
            }
            for voice in voices
            if isinstance(voice, dict) and voice.get("id")
        ]


    async def clone_voice(
        self,
        *,
        audio: bytes,
        filename: str,
        media_type: str,
        name: str,
        language: str,
    ) -> dict[str, object]:
        """Create a private Cartesia instant clone from an authorized sample."""
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        if not audio or len(audio) > 16 * 1024 * 1024:
            raise ValueError("Voice clone samples are limited to 16 MB.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 3) as client:
                response = await client.post(
                    f"{self.BASE_URL}/voices/clone",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    data={
                        "name": name.strip(),
                        "language": language.strip().lower(),
                        "access[type]": "private",
                    },
                    files={"clip": (filename, audio, media_type)},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia voice cloning timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia voice cloning.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia voice cloning failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid voice profile.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise RuntimeError("Cartesia did not return a voice profile ID.")
        access = payload.get("access") or {}
        if isinstance(access, dict) and access.get("type") not in {None, "private"}:
            raise RuntimeError("Cartesia did not create the voice as a private profile.")
        return payload

    async def delete_voice(self, voice_id: str) -> None:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.delete(
                    f"{self.BASE_URL}/voices/{voice_id}",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia voice management.") from exc
        if response.status_code not in {200, 202, 204, 404}:
            raise RuntimeError(f"Cartesia voice deletion failed (HTTP {response.status_code}).")

    async def voice_changer(
        self,
        *,
        audio: bytes,
        filename: str,
        media_type: str,
        target_voice_id: str,
        audio_format: str = "mp3",
    ) -> bytes:
        """Convert a recording to a target voice while preserving vocal delivery."""
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        if audio_format not in {"mp3", "wav"}:
            raise ValueError("Voice conversion output must be MP3 or WAV.")
        output_fields: dict[str, str] = {
            "output_format[container]": audio_format,
            "output_format[sample_rate]": "44100",
        }
        if audio_format == "mp3":
            output_fields["output_format[bit_rate]"] = "128000"
        else:
            output_fields["output_format[encoding]"] = "pcm_s16le"
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 3) as client:
                response = await client.post(
                    f"{self.BASE_URL}/voice-changer/bytes",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    data={"voice[id]": target_voice_id, **output_fields},
                    files={"clip": (filename, audio, media_type)},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia voice conversion timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia voice conversion.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia voice conversion failed (HTTP {response.status_code}).")
        if not response.content:
            raise RuntimeError("Cartesia returned an empty converted audio file.")
        return response.content

    async def create_pronunciation_dictionary(
        self,
        *,
        name: str,
        description: str,
        items: list[dict[str, object]],
    ) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.post(
                    f"{self.BASE_URL}/pronunciation-dicts/",
                    headers=self._headers(),
                    json={
                        "name": name.strip(),
                        "description": description.strip(),
                        "items": items,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia pronunciation dictionaries.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia dictionary creation failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid dictionary response.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise RuntimeError("Cartesia did not return a dictionary ID.")
        return payload

    async def update_pronunciation_dictionary(
        self,
        dictionary_id: str,
        *,
        name: str,
        description: str,
        items: list[dict[str, object]],
    ) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.patch(
                    f"{self.BASE_URL}/pronunciation-dicts/{dictionary_id}",
                    headers=self._headers(),
                    json={
                        "name": name.strip(),
                        "description": description.strip(),
                        "items": items,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia pronunciation dictionaries.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia dictionary update failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid dictionary response.") from exc
        return payload if isinstance(payload, dict) else {}

    async def delete_pronunciation_dictionary(self, dictionary_id: str) -> None:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.delete(
                    f"{self.BASE_URL}/pronunciation-dicts/{dictionary_id}",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia pronunciation dictionaries.") from exc
        if response.status_code not in {200, 202, 204, 404}:
            raise RuntimeError(f"Cartesia dictionary deletion failed (HTTP {response.status_code}).")

    async def detect_watermark(
        self,
        *,
        audio: bytes,
        filename: str,
        media_type: str,
    ) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        if not audio or len(audio) > 32 * 1024 * 1024:
            raise ValueError("Watermark checks accept audio files up to 32 MB.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 3) as client:
                response = await client.post(
                    f"{self.BASE_URL}/v1/watermark/detect",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    files={"file": (filename, audio, media_type)},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError("Cartesia watermark detection timed out.") from exc
        except httpx.RequestError as exc:
            raise RuntimeError("Could not connect to Cartesia watermark detection.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia watermark detection failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("Cartesia returned an invalid watermark response.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("detected"), bool):
            raise RuntimeError("Cartesia returned an incomplete watermark result.")
        return {
            "detected": payload["detected"],
            "provider": "cartesia",
            "limitation": (
                "A negative result only means no supported Cartesia watermark was detected; "
                "it does not rule out audio generated by another provider or heavily edited audio."
            ),
        }


    async def create_dataset(self, *, name: str, description: str) -> str:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.post(
                    f"{self.BASE_URL}/datasets/",
                    headers=self._headers(),
                    json={"name": name, "description": description},
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not create the Cartesia training dataset.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia dataset creation failed (HTTP {response.status_code}).")
        payload = response.json()
        dataset_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(dataset_id, str):
            raise RuntimeError("Cartesia returned an invalid dataset response.")
        return dataset_id

    async def upload_dataset_file(
        self, dataset_id: str, *, audio: bytes, filename: str
    ) -> None:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 4) as client:
                response = await client.post(
                    f"{self.BASE_URL}/datasets/{dataset_id}/files",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    data={"purpose": "fine_tune"},
                    files={"file": (filename, audio, "audio/wav")},
                )
        except httpx.RequestError as exc:
            raise RuntimeError(f"Could not upload Cartesia training sample {filename}.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia training file upload failed (HTTP {response.status_code}).")

    async def create_fine_tune(
        self, *, dataset_id: str, name: str, language: str, description: str
    ) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds * 2) as client:
                response = await client.post(
                    f"{self.BASE_URL}/fine-tunes/",
                    headers=self._headers(),
                    json={
                        "name": name,
                        "description": description,
                        "language": language,
                        "dataset": dataset_id,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not start Cartesia professional voice training.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia fine-tune creation failed (HTTP {response.status_code}).")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise RuntimeError("Cartesia returned an invalid professional clone job.")
        return payload

    async def get_fine_tune(self, fine_tune_id: str) -> dict[str, object]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.get(
                    f"{self.BASE_URL}/fine-tunes/{fine_tune_id}",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not retrieve Cartesia training status.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia training status returned HTTP {response.status_code}.")
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    async def list_fine_tune_voices(self, fine_tune_id: str) -> list[dict[str, object]]:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.get(
                    f"{self.BASE_URL}/fine-tunes/{fine_tune_id}/voices",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                    params={"limit": 100},
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not retrieve the completed Cartesia clone voice.") from exc
        if not response.is_success:
            raise RuntimeError(f"Cartesia fine-tune voices returned HTTP {response.status_code}.")
        payload = response.json()
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        return [item for item in rows if isinstance(item, dict) and item.get("id")]

    async def delete_dataset(self, dataset_id: str) -> None:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.delete(
                    f"{self.BASE_URL}/datasets/{dataset_id}",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not delete the Cartesia training dataset.") from exc
        if response.status_code not in {200, 202, 204, 404}:
            raise RuntimeError(f"Cartesia dataset deletion failed (HTTP {response.status_code}).")

    async def delete_fine_tune(self, fine_tune_id: str) -> None:
        if not self.is_ready:
            raise RuntimeError("Cartesia is not configured.")
        try:
            async with httpx.AsyncClient(timeout=settings.cartesia_timeout_seconds) as client:
                response = await client.delete(
                    f"{self.BASE_URL}/fine-tunes/{fine_tune_id}",
                    headers={
                        "Authorization": f"Bearer {settings.cartesia_api_key}",
                        "Cartesia-Version": settings.cartesia_version,
                    },
                )
        except httpx.RequestError as exc:
            raise RuntimeError("Could not delete the Cartesia fine-tune.") from exc
        if response.status_code not in {200, 202, 204, 404}:
            raise RuntimeError(f"Cartesia fine-tune deletion failed (HTTP {response.status_code}).")
