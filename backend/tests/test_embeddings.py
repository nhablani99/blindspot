"""VoyageEmbedder against a mocked Voyage API (httpx.MockTransport): never the network."""

import json

import httpx
import pytest

from app.assistant.embeddings import EmbeddingError, VoyageEmbedder
from app.models import EMBEDDING_DIMENSIONS


# A vector of the right size whose first value marks which input it belongs to.
def vec(marker: float) -> list[float]:
    return [marker] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


# An embedder whose requests are answered by `handler`; returns it and the requests it saw.
def embedder_with(handler) -> tuple[VoyageEmbedder, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    # Record the request, then answer it.
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return VoyageEmbedder("pa-test", model="voyage-4", transport=httpx.MockTransport(record)), seen


# The request names the model, the input type and the column's dimensions, with the key as a bearer token.
def test_request_shape():
    embedder, seen = embedder_with(lambda r: httpx.Response(200, json={"data": [{"embedding": vec(1), "index": 0}]}))
    embedder(["Terminal congestion at Long Beach"], input_type="document")
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://api.voyageai.com/v1/embeddings")
    assert request.headers["Authorization"] == "Bearer pa-test"
    assert json.loads(request.content) == {
        "input": ["Terminal congestion at Long Beach"],
        "model": "voyage-4",
        "input_type": "document",
        "output_dimension": EMBEDDING_DIMENSIONS,
    }


# Vectors come back in input order, whatever order Voyage lists them in.
def test_vectors_follow_input_order():
    answer = {"data": [{"embedding": vec(2), "index": 1}, {"embedding": vec(1), "index": 0}]}
    embedder, _ = embedder_with(lambda r: httpx.Response(200, json=answer))
    first, second = embedder(["a", "b"], input_type="query")
    assert (first[0], second[0]) == (1, 2)


# Nothing to embed makes no request.
def test_empty_input_makes_no_request():
    embedder, seen = embedder_with(lambda r: httpx.Response(500))
    assert embedder([], input_type="document") == []
    assert seen == []


# Errors, timeouts and answers that do not fit the column all raise EmbeddingError.
@pytest.mark.parametrize(
    "respond",
    [
        lambda r: httpx.Response(401, json={"detail": "bad key"}),
        lambda r: httpx.Response(429, json={"detail": "slow down"}),
        lambda r: httpx.Response(500, text="oops"),
        lambda r: httpx.Response(200, json={"data": []}),  # fewer vectors than inputs
        lambda r: httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2], "index": 0}]}),  # wrong size
        lambda r: httpx.Response(200, text="not json"),
    ],
)
def test_failures_raise_embedding_error(respond):
    embedder, _ = embedder_with(respond)
    with pytest.raises(EmbeddingError):
        embedder(["a"], input_type="document")


# A timeout is an EmbeddingError too.
def test_timeout_raises_embedding_error():
    # Simulate Voyage not answering in time.
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    embedder, _ = embedder_with(slow)
    with pytest.raises(EmbeddingError):
        embedder(["a"], input_type="query")


# ---------- Reranker ----------

from app.assistant.embeddings import RerankError, VoyageReranker  # noqa: E402


# A reranker whose requests are answered by `handler`; returns it and the requests it saw.
def reranker_with(handler) -> tuple[VoyageReranker, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    # Record the request, then answer it.
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return VoyageReranker("pa-test", model="rerank-3", transport=httpx.MockTransport(record)), seen


# The request names the query, the documents and the model; scores come back in document order.
def test_rerank_request_and_scores_in_document_order():
    answer = {"data": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]}
    reranker, seen = reranker_with(lambda r: httpx.Response(200, json=answer))
    assert reranker("problem at the port", ["invoice text", "congestion text"]) == [0.2, 0.9]
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://api.voyageai.com/v1/rerank")
    assert request.headers["Authorization"] == "Bearer pa-test"
    assert json.loads(request.content) == {"query": "problem at the port", "documents": ["invoice text", "congestion text"], "model": "rerank-3"}


# Nothing to rerank makes no request.
def test_rerank_nothing_makes_no_request():
    reranker, seen = reranker_with(lambda r: httpx.Response(500))
    assert reranker("q", []) == []
    assert seen == []


# Errors, timeouts and answers missing a document all raise RerankError.
@pytest.mark.parametrize(
    "respond",
    [
        lambda r: httpx.Response(429, json={"detail": "slow down"}),
        lambda r: httpx.Response(500, text="oops"),
        lambda r: httpx.Response(200, json={"data": [{"index": 0, "relevance_score": 0.5}]}),  # one score for two documents
        lambda r: httpx.Response(200, text="not json"),
    ],
)
def test_rerank_failures_raise(respond):
    reranker, _ = reranker_with(respond)
    with pytest.raises(RerankError):
        reranker("q", ["a", "b"])
