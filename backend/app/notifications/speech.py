"""Read aloud: turn a notification's summary into MP3 audio with ElevenLabs text-to-speech."""

import logging
from typing import Optional, Protocol

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://api.elevenlabs.io"
OUTPUT_FORMAT = "mp3_44100_128"  # the documented default; plain MP3 every browser plays
TIMEOUT_SECONDS = 20


class SpeechError(Exception):
    """ElevenLabs could not produce audio (bad key, quota, timeout, outage)."""


class Speaker(Protocol):
    # Return MP3 audio of the text; raises SpeechError on failure.
    def __call__(self, text: str) -> bytes: ...


class ElevenLabsSpeaker:
    """Speaker backed by ElevenLabs' text-to-speech endpoint (one plain HTTP call, no SDK)."""

    # The transport is injectable so tests can answer without the network.
    def __init__(self, api_key: str, *, voice_id: str, model_id: str, transport: Optional[httpx.BaseTransport] = None):
        self._voice_id, self._model_id = voice_id, model_id
        self._client = httpx.Client(
            base_url=BASE_URL, headers={"xi-api-key": api_key}, timeout=TIMEOUT_SECONDS, transport=transport
        )

    # POST the text and return the audio bytes.
    def __call__(self, text: str) -> bytes:
        try:
            response = self._client.post(
                f"/v1/text-to-speech/{self._voice_id}",
                params={"output_format": OUTPUT_FORMAT},
                json={"text": text, "model_id": self._model_id},
            )
        except httpx.TimeoutException as e:
            logger.warning("speech_timeout chars=%d", len(text))
            raise SpeechError("ElevenLabs took too long to answer") from e
        except httpx.HTTPError as e:
            logger.warning("speech_transport_error error=%s", e)
            raise SpeechError("Could not reach ElevenLabs") from e
        if response.status_code != 200:
            logger.warning("speech_api_error status=%s body=%s", response.status_code, response.text[:200])
            raise SpeechError(f"ElevenLabs returned {response.status_code}")
        return response.content
