"""GET /api/search/debug: every stage of the email search pipeline, for showing it on screen."""

import pytest
from fastapi.testclient import TestClient

from app.assistant.debug import get_debug_enabled
from app.assistant.embeddings import EmbeddingError
from app.assistant.routes import get_query_embedder, get_reranker
from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from tests.test_assistant_indexing import FakeEmbedder
from tests.test_assistant_search import FakeReranker, embedded_email


@pytest.fixture
def debug(db):
    """The debug route on the rolled-back session, enabled, with fake Voyage; returns a client factory."""
    state = {"embedder": FakeEmbedder(), "reranker": None}
    app.dependency_overrides.update(
        {
            get_session: lambda: db,
            get_debug_enabled: lambda: True,
            get_query_embedder: lambda: state["embedder"],
            get_reranker: lambda: state["reranker"],
        }
    )

    # Requests as the given user.
    def client(user_id: str = "user_a") -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    client.state = state
    yield client
    app.dependency_overrides.clear()


# Every stage for one query, as JSON.
def stages(client, q: str) -> dict:
    response = client.get("/api/search/debug", params={"q": q})
    assert response.status_code == 200, response.text
    return response.json()


# Without a session token the pipeline is not shown.
def test_requires_sign_in(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/search/debug", params={"q": "port"}).status_code == 401


# With the flag off (the default, and on Railway) the route does not exist.
def test_disabled_is_404(db, monkeypatch):
    from app.config import Settings

    assert Settings.model_fields["search_debug_enabled"].default is False
    monkeypatch.setattr(settings, "search_debug_enabled", False)  # whatever backend/.env says
    app.dependency_overrides.update({get_session: lambda: db, require_user: lambda: "user_a"})
    try:
        assert TestClient(app).get("/api/search/debug", params={"q": "port"}).status_code == 404
    finally:
        app.dependency_overrides.clear()


# Each stage lists its hits with rank, score and the email's subject and sender.
def test_shows_each_stage(debug, db):
    both = embedded_email(db, "Port congestion is getting worse at the terminal.", subject="Port congestion")
    semantic_only = embedded_email(db, "Berths are full and the quay is backed up.", subject="Delay")
    body = stages(debug(), "port congestion")

    assert (body["query"], body["semantic_status"], body["rerank_status"]) == ("port congestion", "used", "off")
    assert [h["email_id"] for h in body["keyword"]] == [both.id]
    assert {h["email_id"] for h in body["semantic"]} == {both.id, semantic_only.id}
    assert body["semantic"][0]["rank"] == 1 and 0 <= body["semantic"][0]["distance"] <= body["semantic_threshold"]
    first = body["merged"][0]
    assert (first["email_id"], first["match"], first["keyword_rank"]) == (both.id, "both", 1)
    assert first["rrf"] == pytest.approx(1 / 61 + 1 / (60 + first["semantic_rank"]))
    assert body["reranked"] is None
    assert [r["email_id"] for r in body["results"]] == [m["email_id"] for m in body["merged"]][:5]
    assert body["keyword"][0]["subject"] == "Port congestion" and body["keyword"][0]["from"] == "ops@harbor-forwarding.example"
    assert (body["semantic_margin"], body["semantic_ceiling"], body["rrf_k"]) == (0.08, 0.72, 60)
    assert body["semantic_threshold"] == pytest.approx(min(body["semantic"][0]["distance"] + 0.08, 0.72))


# With reranking on, the reranked stage and its scores appear, and results follow it.
def test_shows_the_rerank_stage(debug, db):
    embedded_email(db, "Terminal congestion at the port.", subject="Port congestion")
    urgent = embedded_email(db, "Urgent urgent: congestion at the terminal.", subject="Delay")
    debug.state["reranker"] = FakeReranker()
    body = stages(debug(), "port congestion")
    assert body["rerank_status"] == "used"
    assert body["reranked"][0]["email_id"] == urgent.id and body["reranked"][0]["rerank_score"] == pytest.approx(0.2)
    assert body["results"][0]["email_id"] == urgent.id


# Voyage refusing (the free tier's rate limit) is shown, not hidden: keyword results still come back.
def test_shows_when_voyage_is_unavailable(debug, db):
    email = embedded_email(db, "Customs hold on the container", subject="Hold")
    debug.state["embedder"] = FakeEmbedder(error=EmbeddingError("Voyage returned 429"))
    body = stages(debug(), "customs hold")
    assert body["semantic_status"] == "unavailable" and body["semantic"] == []
    assert [r["email_id"] for r in body["results"]] == [email.id]


# Another user's mail appears in no stage.
def test_other_users_mail_appears_nowhere(debug, db):
    embedded_email(db, "Terminal congestion; container MSKU7734512 delayed.", user_id="user_b")
    body = stages(debug(), "terminal congestion MSKU7734512")
    assert body["keyword"] == body["semantic"] == body["merged"] == body["results"] == []


# A query that is too short or long is refused.
@pytest.mark.parametrize("q", ["x", "y" * 101])
def test_query_length_is_checked(debug, q):
    assert debug().get("/api/search/debug", params={"q": q}).status_code == 422
