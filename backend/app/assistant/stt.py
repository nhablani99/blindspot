"""The assistant's mic: turn recorded audio into text with ElevenLabs speech-to-text (one HTTP call, no SDK)."""

import logging
from typing import Optional, Protocol

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://api.elevenlabs.io"
TIMEOUT_SECONDS = 30


class TranscriptionError(Exception):
    """ElevenLabs could not transcribe the audio (bad key, quota, unreadable audio, timeout, outage)."""


class Transcriber(Protocol):
    # The words spoken in the audio; raises TranscriptionError on failure.
    def __call__(self, audio: bytes, content_type: str) -> str: ...


class ElevenLabsTranscriber:
    """Transcriber backed by ElevenLabs' batch speech-to-text endpoint."""

    # The transport is injectable so tests can answer without the network.
    def __init__(self, api_key: str, *, model_id: str, transport: Optional[httpx.BaseTransport] = None):
        self._model_id = model_id
        self._client = httpx.Client(
            base_url=BASE_URL, headers={"xi-api-key": api_key}, timeout=TIMEOUT_SECONDS, transport=transport
        )

    # POST the audio and return the transcript text.
    def __call__(self, audio: bytes, content_type: str) -> str:
        try:
            response = self._client.post(
                "/v1/speech-to-text",
                data={"model_id": self._model_id},
                files={"file": ("question.webm", audio, content_type)},
            )
        except httpx.TimeoutException as e:
            logger.warning("transcribe_timeout bytes=%d", len(audio))
            raise TranscriptionError("ElevenLabs took too long to answer") from e
        except httpx.HTTPError as e:
            logger.warning("transcribe_transport_error error=%s", e)
            raise TranscriptionError("Could not reach ElevenLabs") from e
        if response.status_code != 200:
            logger.warning("transcribe_api_error status=%s body=%s", response.status_code, response.text[:200])
            raise TranscriptionError(f"ElevenLabs returned {response.status_code}")
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError) as e:
            raise TranscriptionError("ElevenLabs answered without a transcript") from e
        return str(text).strip()
