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
