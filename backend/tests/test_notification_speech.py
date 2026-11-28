"""Read aloud: ElevenLabs speaks a notification's stored summary (HTTP mocked, no network)."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from app.notifications.routes import SpeechCache, get_speaker, get_speech_cache
from app.notifications.speech import ElevenLabsSpeaker, SpeechError
from tests.test_notifications import seed_update

MP3 = b"ID3\x04\x00fake-mp3-bytes"


# ---------- ElevenLabs client (mock transport) ----------


# The request matches the documented text-to-speech call: path with voice, key header, text and model.
def test_elevenlabs_request_shape():
    seen = {}

    # Record the request and answer with audio.
    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(url=str(request.url), key=request.headers["xi-api-key"], body=json.loads(request.content))
        return httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})

    speaker = ElevenLabsSpeaker("el-key", voice_id="VOICE1", model_id="eleven_multilingual_v2", transport=httpx.MockTransport(handler))
    assert speaker("PO-1042 is late") == MP3
    assert seen["url"] == "https://api.elevenlabs.io/v1/text-to-speech/VOICE1?output_format=mp3_44100_128"
    assert seen["key"] == "el-key"
    assert seen["body"] == {"text": "PO-1042 is late", "model_id": "eleven_multilingual_v2"}


# An error status or a timeout from ElevenLabs becomes a SpeechError.
@pytest.mark.parametrize("failure", ["status", "timeout"])
def test_elevenlabs_failures_raise_speech_error(failure):
    # Fail the way the parameter says.
    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(401, json={"detail": {"status": "invalid_api_key"}})

    with pytest.raises(SpeechError):
        ElevenLabsSpeaker("bad", voice_id="V", model_id="m", transport=httpx.MockTransport(handler))("hi")


# ---------- Route ----------


class StubSpeaker:
    """Records what it was asked to say and returns MP3 bytes, or fails."""

    def __init__(self, error: Exception | None = None):
        self.texts, self.error = [], error

    # Record the text and return audio.
    def __call__(self, text: str) -> bytes:
        self.texts.append(text)
        if self.error:
            raise self.error
        return MP3


@pytest.fixture
def speak(db):
    """A signed-in client for user_a with ElevenLabs stubbed and a fresh audio cache."""
    speaker = StubSpeaker()
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_a"
    app.dependency_overrides[get_speaker] = lambda: speaker
    cache = SpeechCache()
    app.dependency_overrides[get_speech_cache] = lambda: cache
    yield TestClient(app), speaker
    app.dependency_overrides.clear()


# The route speaks the summary stored on the update and returns MP3 audio.
def test_speech_reads_the_stored_summary(speak, db):
    client, speaker = speak
    update, _ = seed_update(db)
    response = client.post(f"/api/notifications/{update.id}/speech")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == MP3
    assert speaker.texts == [update.summary]


# Playing the same notification twice calls ElevenLabs once.
def test_speech_is_cached(speak, db):
    client, speaker = speak
    update, _ = seed_update(db)
    client.post(f"/api/notifications/{update.id}/speech")
    client.post(f"/api/notifications/{update.id}/speech")
    assert len(speaker.texts) == 1


# An ElevenLabs failure is a 502 the page can show.
def test_speech_upstream_failure_returns_502(speak, db):
    client, _ = speak
    update, _ = seed_update(db)
    app.dependency_overrides[get_speaker] = lambda: StubSpeaker(SpeechError("ElevenLabs returned 401"))
    assert client.post(f"/api/notifications/{update.id}/speech").status_code == 502


# Another user's notification cannot be read aloud.
def test_speech_for_someone_elses_update_returns_404(speak, db):
    client, speaker = speak
    update, _ = seed_update(db, user_id="user_b")
    assert client.post(f"/api/notifications/{update.id}/speech").status_code == 404
    assert speaker.texts == []


# Without an ElevenLabs key the route says so.
def test_speech_without_key_returns_503(db, monkeypatch):
    monkeypatch.setattr(settings, "elevenlabs_api_key", None)
    update, _ = seed_update(db)
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_a"
    try:
        response = TestClient(app).post(f"/api/notifications/{update.id}/speech")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
