from app.api.v1.endpoints import auth as auth_endpoint
from app.api.v1.endpoints import speech as speech_endpoint
from app.api.v1.endpoints import voices as voices_endpoint


def register(client, email="voice-creator@example.com"):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "display_name": "Voice Creator",
            "password": "strong-password-123",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


class FakeCartesiaProvider:
    name = "cartesia"
    is_ready = True

    async def clone_voice(self, **kwargs):
        return {
            "id": "cartesia-private-voice-001",
            "access": {"type": "private", "visibility": "owner"},
        }

    async def delete_voice(self, voice_id):
        self.deleted_voice = voice_id

    async def list_voices(self, **kwargs):
        return [
            {
                "id": "cartesia-public-voice-001",
                "name": "Public sample",
                "is_public": True,
                "access": {"type": "public"},
            },
            {
                "id": "cartesia-private-voice-001",
                "name": "My private clone",
                "is_public": False,
                "access": {"type": "private", "visibility": "owner"},
            },
            {
                "id": "someone-elses-private-voice",
                "name": "Another user's clone",
                "is_public": False,
                "access": {"type": "private", "visibility": "owner"},
            },
        ]

    async def create_pronunciation_dictionary(self, **kwargs):
        return {"id": "cartesia-private-dict-001"}

    async def update_pronunciation_dictionary(self, dictionary_id, **kwargs):
        self.updated_dictionary = dictionary_id
        return {"id": dictionary_id}

    async def delete_pronunciation_dictionary(self, dictionary_id):
        self.deleted_dictionary = dictionary_id

    async def synthesize(self, **kwargs):
        self.speech_args = kwargs
        return b"mock-audio"

    async def voice_changer(self, **kwargs):
        return b"converted-audio"

    async def detect_watermark(self, **kwargs):
        return {
            "detected": True,
            "provider": "cartesia",
            "limitation": "Cartesia watermark result only.",
        }


def test_voice_clone_requires_explicit_permission(authenticated_client, monkeypatch):
    register(authenticated_client)
    monkeypatch.setattr(voices_endpoint, "get_speech_provider", lambda: FakeCartesiaProvider())
    response = authenticated_client.post(
        "/api/v1/voices/clone",
        data={"name": "My Voice", "language": "en", "consent_confirmed": "false"},
        files={"file": ("sample.wav", b"sample-audio", "audio/wav")},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "voice_consent_required"


def test_voice_clone_is_private_and_source_is_not_retained(authenticated_client, monkeypatch):
    register(authenticated_client)
    provider = FakeCartesiaProvider()
    monkeypatch.setattr(voices_endpoint, "get_speech_provider", lambda: provider)
    monkeypatch.setattr(speech_endpoint, "get_speech_provider", lambda: provider)
    response = authenticated_client.post(
        "/api/v1/voices/clone",
        data={"name": "My Voice", "language": "en", "consent_confirmed": "true"},
        files={"file": ("sample.wav", b"sample-audio", "audio/wav")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["access"] == "private"
    assert response.json()["source_audio_retained"] is False
    assert response.json()["voice_id"] == "cartesia-private-voice-001"
    speech_catalogue = authenticated_client.get("/api/v1/speech/voices?language=en")
    assert speech_catalogue.status_code == 200
    speech_ids = {item["id"] for item in speech_catalogue.json()["voices"]}
    assert "cartesia-public-voice-001" in speech_ids
    assert "cartesia-private-voice-001" in speech_ids
    assert "someone-elses-private-voice" not in speech_ids
    listed = authenticated_client.get("/api/v1/voices/clones")
    assert len(listed.json()["voices"]) == 1
    profile_id = listed.json()["voices"][0]["id"]
    assert authenticated_client.delete(f"/api/v1/voices/clones/{profile_id}").status_code == 200
    assert provider.deleted_voice == "cartesia-private-voice-001"
    assert authenticated_client.get("/api/v1/voices/clones").json()["voices"] == []


def test_pronunciation_dictionary_create_update_delete(authenticated_client, monkeypatch):
    register(authenticated_client)
    provider = FakeCartesiaProvider()
    monkeypatch.setattr(voices_endpoint, "get_speech_provider", lambda: provider)
    payload = {
        "name": "Bangla names",
        "description": "Pronunciation fixes",
        "items": [{"text": "Aura", "pronunciation": "ˈɔːrə", "case_sensitive": False}],
    }
    created = authenticated_client.post(
        "/api/v1/voices/pronunciation-dictionaries", json=payload
    )
    assert created.status_code == 201, created.text
    dictionary_id = created.json()["id"]
    assert len(authenticated_client.get("/api/v1/voices/pronunciation-dictionaries").json()["dictionaries"]) == 1
    updated = dict(payload, name="Updated Bangla names")
    assert authenticated_client.patch(
        f"/api/v1/voices/pronunciation-dictionaries/{dictionary_id}", json=updated
    ).status_code == 200
    assert authenticated_client.delete(
        f"/api/v1/voices/pronunciation-dictionaries/{dictionary_id}"
    ).status_code == 200
    assert provider.deleted_dictionary == "cartesia-private-dict-001"


def test_tts_cannot_use_another_users_dictionary(authenticated_client, monkeypatch):
    register(authenticated_client)
    monkeypatch.setattr(speech_endpoint, "get_speech_provider", lambda: FakeCartesiaProvider())
    response = authenticated_client.post(
        "/api/v1/speech/generate",
        json={
            "text": "Hello there",
            "language": "en",
            "pronunciation_dict_id": "someone-elses-dictionary",
        },
    )
    assert response.status_code == 404


def test_voice_changer_and_watermark_require_permission(authenticated_client, monkeypatch):
    register(authenticated_client)
    provider = FakeCartesiaProvider()
    monkeypatch.setattr(speech_endpoint, "get_speech_provider", lambda: provider)

    denied = authenticated_client.post(
        "/api/v1/speech/voice-changer",
        data={
            "target_voice_id": "cartesia-public-voice-001",
            "language": "en",
            "consent_confirmed": "false",
        },
        files={"file": ("source.wav", b"source-audio", "audio/wav")},
    )
    assert denied.status_code == 400

    converted = authenticated_client.post(
        "/api/v1/speech/voice-changer",
        data={
            "target_voice_id": "cartesia-public-voice-001",
            "language": "en",
            "consent_confirmed": "true",
        },
        files={"file": ("source.wav", b"source-audio", "audio/wav")},
    )
    assert converted.status_code == 200
    assert converted.headers["content-type"].startswith("audio/mpeg")
    assert converted.content == b"converted-audio"

    denied_check = authenticated_client.post(
        "/api/v1/speech/watermark/detect",
        data={"consent_confirmed": "false"},
        files={"file": ("audio.wav", b"audio", "audio/wav")},
    )
    assert denied_check.status_code == 400

    checked = authenticated_client.post(
        "/api/v1/speech/watermark/detect",
        data={"consent_confirmed": "true"},
        files={"file": ("audio.wav", b"audio", "audio/wav")},
    )
    assert checked.status_code == 200
    assert checked.json()["detected"] is True



def test_private_clone_cannot_be_used_by_another_account(authenticated_client, monkeypatch):
    provider = FakeCartesiaProvider()
    monkeypatch.setattr(voices_endpoint, "get_speech_provider", lambda: provider)
    monkeypatch.setattr(speech_endpoint, "get_speech_provider", lambda: provider)

    register(authenticated_client, "owner@example.com")
    created = authenticated_client.post(
        "/api/v1/voices/clone",
        data={"name": "Private voice", "language": "en", "consent_confirmed": "true"},
        files={"file": ("sample.wav", b"owner-audio", "audio/wav")},
    )
    assert created.status_code == 201, created.text

    authenticated_client.post("/api/v1/auth/logout")
    register(authenticated_client, "other@example.com")

    denied = authenticated_client.post(
        "/api/v1/speech/generate",
        json={
            "text": "Do not use a private clone from another account.",
            "language": "en",
            "voice_profile_id": "cartesia-private-voice-001",
        },
    )
    assert denied.status_code == 404



def test_account_delete_removes_provider_voice_and_dictionary(authenticated_client, monkeypatch):
    register(authenticated_client)
    provider = FakeCartesiaProvider()
    monkeypatch.setattr(voices_endpoint, "get_speech_provider", lambda: provider)
    monkeypatch.setattr(auth_endpoint, "get_speech_provider", lambda: provider)

    clone = authenticated_client.post(
        "/api/v1/voices/clone",
        data={"name": "My Voice", "language": "en", "consent_confirmed": "true"},
        files={"file": ("sample.wav", b"sample-audio", "audio/wav")},
    )
    assert clone.status_code == 201, clone.text

    dictionary = authenticated_client.post(
        "/api/v1/voices/pronunciation-dictionaries",
        json={
            "name": "My words",
            "description": "",
            "items": [{"text": "Aura", "pronunciation": "ˈɔːrə"}],
        },
    )
    assert dictionary.status_code == 201, dictionary.text

    deleted = authenticated_client.request(
        "DELETE",
        "/api/v1/auth/account",
        json={"password": "strong-password-123"},
    )
    assert deleted.status_code == 200, deleted.text
    assert provider.deleted_voice == "cartesia-private-voice-001"
    assert provider.deleted_dictionary == "cartesia-private-dict-001"



def test_cartesia_emphasis_markup_is_escaped_and_applied_to_selected_phrase():
    result = speech_endpoint._cartesia_emphasis_text(
        "Hello <script> & welcome to Aura Voice",
        ["welcome to Aura Voice"],
    )
    assert "&lt;script&gt;" in result
    assert "&amp;" in result
    assert '<volume ratio="1.25"/>welcome to Aura Voice<volume ratio="1"/>' in result


def test_professional_clone_requires_explicit_permission(authenticated_client):
    register(authenticated_client)
    response = authenticated_client.post(
        "/api/v1/production/voices/pro-clones",
        data={"name": "My professional voice", "language": "en", "consent_confirmed": "false"},
        files={"files": ("sample.wav", b"not-a-wave", "audio/wav")},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "pro_clone_consent_required"


def test_professional_clone_enforces_minimum_duration(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    class FakeProfessionalCartesia:
        is_ready = True
        async def create_dataset(self, **kwargs):
            return "dataset-under-duration-test"

    register(authenticated_client)
    monkeypatch.setattr(production_endpoint, "get_speech_provider", lambda: FakeProfessionalCartesia())
    monkeypatch.setattr(production_endpoint.settings, "cartesia_api_key", "test-cartesia")
    monkeypatch.setattr(production_endpoint, "wav_duration_seconds", lambda _: 1799.0)
    response = authenticated_client.post(
        "/api/v1/production/voices/pro-clones",
        data={"name": "My professional voice", "language": "en", "consent_confirmed": "true"},
        files={"files": ("sample.wav", b"validates-through-duration-mock", "audio/wav")},
    )
    assert response.status_code == 422
    assert "at least 30 minutes" in response.json()["detail"]


def test_professional_clone_training_and_status_are_owner_scoped(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    class FakeProfessionalCartesia:
        is_ready = True

        async def create_dataset(self, **kwargs):
            self.dataset_kwargs = kwargs
            return "cartesia-dataset-001"

        async def upload_dataset_file(self, dataset_id, **kwargs):
            self.uploaded = (dataset_id, kwargs["filename"], kwargs["audio"])

        async def create_fine_tune(self, **kwargs):
            self.fine_tune_kwargs = kwargs
            return {"id": "cartesia-finetune-001", "status": "created"}

        async def get_fine_tune(self, fine_tune_id):
            assert fine_tune_id == "cartesia-finetune-001"
            return {"id": fine_tune_id, "status": "completed"}

        async def list_fine_tune_voices(self, fine_tune_id):
            return [{"id": "cartesia-professional-voice-001"}]

        async def delete_fine_tune(self, fine_tune_id):
            self.deleted_fine_tune = fine_tune_id

        async def delete_dataset(self, dataset_id):
            self.deleted_dataset = dataset_id

        async def delete_voice(self, voice_id):
            self.deleted_voice = voice_id

    provider = FakeProfessionalCartesia()
    register(authenticated_client, "pvc-owner@example.com")
    monkeypatch.setattr(production_endpoint, "get_speech_provider", lambda: provider)
    monkeypatch.setattr(production_endpoint.settings, "cartesia_api_key", "test-cartesia")
    monkeypatch.setattr(production_endpoint, "wav_duration_seconds", lambda _: 1800.0)

    created = authenticated_client.post(
        "/api/v1/production/voices/pro-clones",
        data={"name": "My professional voice", "language": "en", "consent_confirmed": "true"},
        files={"files": ("long-sample.wav", b"raw-wav-test-bytes", "audio/wav")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "created"
    assert body["duration_seconds"] == 1800
    assert body["source_audio_retained_by_aura"] is False
    assert provider.uploaded[0] == "cartesia-dataset-001"

    refreshed = authenticated_client.get(
        f"/api/v1/production/voices/pro-clones/{body['id']}"
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["status"] == "completed"
    assert refreshed.json()["voice_id"] == "cartesia-professional-voice-001"

    listed = authenticated_client.get("/api/v1/voices/clones")
    assert listed.status_code == 200
    assert any(
        item["voice_id"] == "cartesia-professional-voice-001"
        for item in listed.json()["voices"]
    )

    authenticated_client.post("/api/v1/auth/logout")
    register(authenticated_client, "other-pvc-user@example.com")
    denied = authenticated_client.get(
        f"/api/v1/production/voices/pro-clones/{body['id']}"
    )
    assert denied.status_code == 404


def test_elevenlabs_advanced_speech_and_pitch_processing(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    register(authenticated_client)
    monkeypatch.setattr(production_endpoint.settings, "elevenlabs_api_key", "test-elevenlabs-key")

    async def fake_synthesize(**kwargs):
        assert kwargs["stability"] == 0.8
        assert kwargs["clarity"] == 0.9
        return b"elevenlabs-mp3"

    monkeypatch.setattr(production_endpoint.elevenlabs, "synthesize", fake_synthesize)
    monkeypatch.setattr(production_endpoint, "process_audio", lambda audio, **kwargs: audio + b"-pitched")
    response = authenticated_client.post(
        "/api/v1/production/elevenlabs/tts",
        json={
            "text": "Hello Aura",
            "voice_id": "test-voice",
            "stability": 0.8,
            "clarity": 0.9,
            "style": 0.2,
            "speed": 1.0,
            "pitch_semitones": 2,
        },
    )
    assert response.status_code == 200
    assert response.content == b"elevenlabs-mp3-pitched"


def test_prompt_to_sfx_uses_paid_provider_only_when_configured(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    register(authenticated_client)
    monkeypatch.setattr(production_endpoint.settings, "elevenlabs_api_key", "test-elevenlabs-key")

    async def fake_sfx(**kwargs):
        assert kwargs["prompt"] == "Soft rain on a window"
        assert kwargs["duration_seconds"] == 7
        assert kwargs["loop"] is True
        return b"generated-sfx"

    monkeypatch.setattr(production_endpoint.elevenlabs, "generate_sound_effect", fake_sfx)
    response = authenticated_client.post(
        "/api/v1/production/sound-effects",
        json={"prompt": "Soft rain on a window", "duration_seconds": 7, "loop": True},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.content == b"generated-sfx"


def test_noise_removal_requires_permission_and_uses_audio_isolation(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    register(authenticated_client)
    monkeypatch.setattr(production_endpoint.settings, "elevenlabs_api_key", "test-elevenlabs-key")

    async def fake_isolation(**kwargs):
        assert kwargs["audio"] == b"noisy-audio"
        return b"isolated-audio"

    monkeypatch.setattr(production_endpoint.elevenlabs, "isolate_audio", fake_isolation)
    denied = authenticated_client.post(
        "/api/v1/production/audio/noise-removal",
        data={"consent_confirmed": "false"},
        files={"file": ("voice.wav", b"noisy-audio", "audio/wav")},
    )
    assert denied.status_code == 400
    result = authenticated_client.post(
        "/api/v1/production/audio/noise-removal",
        data={"consent_confirmed": "true"},
        files={"file": ("voice.wav", b"noisy-audio", "audio/wav")},
    )
    assert result.status_code == 200
    assert result.content == b"isolated-audio"


def test_lipsync_requires_video_subject_consent(authenticated_client, monkeypatch):
    from app.api.v1.endpoints import production as production_endpoint

    register(authenticated_client)
    monkeypatch.setattr(production_endpoint.settings, "sync_api_key", "test-sync-key")
    response = authenticated_client.post(
        "/api/v1/production/lipsync",
        data={"consent_confirmed": "false"},
        files={
            "video": ("source.mp4", b"video-bytes", "video/mp4"),
            "audio": ("voice.wav", b"audio-bytes", "audio/wav"),
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "lipsync_consent_required"
