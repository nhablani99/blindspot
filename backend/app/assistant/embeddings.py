"""Text embeddings for the assistant's semantic email search, from Voyage AI (one HTTP call, no SDK).

Documents (email and attachment text) and queries are embedded with Voyage's matching input types.
Search compares them by cosine distance in Postgres (pgvector), so vector length does not matter.
"""

import logging
from typing import Literal, Optional, Protocol

import httpx

from app.models import EMBEDDING_DIMENSIONS

logger = logging.getLogger(__name__)

BASE_URL = "https://api.voyageai.com"
TIMEOUT_SECONDS = 20

InputType = Literal["document", "query"]


class EmbeddingError(Exception):
    """Voyage could not embed the text (bad key, rate limit, timeout, outage, unexpected answer)."""


class Embedder(Protocol):
    # One vector per text, in order; raises EmbeddingError on failure.
    def __call__(self, texts: list[str], *, input_type: InputType) -> list[list[float]]: ...


class VoyageEmbedder:
    """Embedder backed by Voyage AI's embeddings endpoint."""

    # The transport is injectable so tests can answer without the network.
    def __init__(self, api_key: str, *, model: str, transport: Optional[httpx.BaseTransport] = None):
        self._model = model
        self._client = httpx.Client(
            base_url=BASE_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=TIMEOUT_SECONDS, transport=transport
        )

    # POST the texts and return their vectors in input order.
    def __call__(self, texts: list[str], *, input_type: InputType) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = self._client.post(
                "/v1/embeddings",
                json={"input": texts, "model": self._model, "input_type": input_type, "output_dimension": EMBEDDING_DIMENSIONS},
            )
        except httpx.TimeoutException as e:
            logger.warning("embed_timeout texts=%d", len(texts))
            raise EmbeddingError("Voyage took too long to answer") from e
        except httpx.HTTPError as e:
            logger.warning("embed_transport_error error=%s", e)
            raise EmbeddingError("Could not reach Voyage") from e
        if response.status_code != 200:
            logger.warning("embed_api_error status=%s body=%s", response.status_code, response.text[:200])
            raise EmbeddingError(f"Voyage returned {response.status_code}")
        try:
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            vectors = [list(map(float, d["embedding"])) for d in data]
        except (ValueError, KeyError, TypeError) as e:
            raise EmbeddingError("Voyage answered without embeddings") from e
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            raise EmbeddingError("Voyage's embeddings do not match the request")
        return vectors
