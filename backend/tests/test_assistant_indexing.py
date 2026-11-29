"""Embedding emails and their attachments for semantic search: at intake, and by backfill (Voyage faked)."""

import math

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app.assistant import indexing
from app.assistant.embeddings import EmbeddingError
from app.assistant.indexing import backfill_embeddings, embed_email, email_text
from app.auth import require_user
from app.checkpoint import checkpoint_serde, get_checkpointer
from app.db import get_session
from app.intake.graph import run_intake
from app.intake.routes import get_embedder, get_pdf_reader, get_update_extractor
from app.main import app
from app.models import EMBEDDING_DIMENSIONS, Attachment, Email
from tests.test_intake_graph import ROLLED_BODY, ROLLED_UPDATE, FakePdfReader, StubExtractor, seed_email, seed_shipment

# Words that mean the same thing to the fake embedder share an axis, so related texts point the same way.
CONCEPTS = {
    "port": ("port", "terminal", "congestion", "berth", "dock", "harbor", "quay"),
    "customs": ("customs", "clearance", "inspection", "duty"),
    "invoice": ("invoice", "payment", "price"),
    "vessel": ("vessel", "ship", "rolled", "sailing"),
}
MISC_AXIS = len(CONCEPTS)  # texts about none of the concepts


class FakeEmbedder:
    """A deterministic stand-in for Voyage: a unit vector over concept axes. Records every call."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[tuple[list[str], str]] = []
        self.error = error

    # One vector per text: how often each concept's words appear, normalized; no concept → the misc axis.
    def __call__(self, texts: list[str], *, input_type: str) -> list[list[float]]:
        self.calls.append((list(texts), input_type))
        if self.error:
            raise self.error
        return [self.vector(t) for t in texts]

    # The vector for one text.
    @staticmethod
    def vector(text: str) -> list[float]:
        words = [w.strip(".,:;!?()").lower() for w in text.split()]
        v = [0.0] * EMBEDDING_DIMENSIONS
        for axis, synonyms in enumerate(CONCEPTS.values()):
            v[axis] = float(sum(w in synonyms for w in words))
        if not any(v):
            v[MISC_AXIS] = 1.0
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]


# The test suite never reaches Voyage: conftest blanks the key for the app, whatever backend/.env holds.
def test_tests_never_reach_voyage():
    from app.assistant.indexing import configured_embedder

    assert configured_embedder() is None


# ---------- embed_email ----------


# The email (subject and body) and each attachment with text get a document vector, in one call.
def test_embeds_email_and_attachments_in_one_call(db):
    email = seed_email(db, "Berth delayed by terminal congestion.", subject="Port update")
    with_text = Attachment(email_id=email.id, filename="notice.pdf", extracted_text="Customs inspection notice")
    no_text = Attachment(email_id=email.id, filename="photo.jpg")
    db.add_all([with_text, no_text])
    db.flush()
    embedder = FakeEmbedder()

    assert embed_email(db, email.id, embedder) is True

    [(texts, input_type)] = embedder.calls
    assert input_type == "document"
    assert texts == [email_text(email), "Customs inspection notice"]
    assert list(email.embedding) == FakeEmbedder.vector(email_text(email))
    assert list(with_text.embedding) == FakeEmbedder.vector("Customs inspection notice")
    assert no_text.embedding is None


# The email's text for embedding carries its subject and body.
def test_email_text_has_subject_and_body(db):
    email = seed_email(db, "Body words", subject="Subject words")
    assert email_text(email) == "Subject words\n\nBody words"


# Voyage failing leaves the vectors empty and never raises: intake must not stop over search.
def test_embedding_failure_leaves_vectors_empty(db):
    email = seed_email(db, "Terminal congestion")
    assert embed_email(db, email.id, FakeEmbedder(error=EmbeddingError("Voyage returned 500"))) is False
    assert email.embedding is None


# An email that already has a vector is not sent to Voyage again.
def test_already_embedded_email_is_skipped(db):
    email = seed_email(db, "Terminal congestion")
    embedder = FakeEmbedder()
    embed_email(db, email.id, embedder)
    assert embed_email(db, email.id, embedder) is True
    assert len(embedder.calls) == 1


# ---------- Backfill ----------


# Backfill embeds only emails without a vector, across users, and reports how many it did.
def test_backfill_embeds_only_missing(db):
    done = seed_email(db, "Already embedded")
    done.embedding = FakeEmbedder.vector("Already embedded")
    missing_a = seed_email(db, "Port congestion", user_id="user_a")
    missing_b = seed_email(db, "Customs hold", user_id="user_b")
    db.add(done)
    db.commit()
    embedder = FakeEmbedder()

    assert backfill_embeddings(db, embedder) == 2

    db.refresh(missing_a)
    db.refresh(missing_b)
    assert missing_a.embedding is not None and missing_b.embedding is not None
    assert all(email_text(done) not in texts for texts, _ in embedder.calls)


# Backfill sends many emails (and their attachments) in one request: keys without a payment method
# get only a few requests a minute, so one request per email would mostly come back 429.
def test_backfill_batches_emails_into_few_requests(db):
    emails = [seed_email(db, f"Message number {i}") for i in range(5)]
    db.add(Attachment(email_id=emails[0].id, filename="a.pdf", extracted_text="Port congestion notice"))
    db.commit()
    embedder = FakeEmbedder()
    assert backfill_embeddings(db, embedder) == 5
    assert len(embedder.calls) == 1
    assert len(embedder.calls[0][0]) == 6  # five emails and one attachment
    for email in emails:
        db.refresh(email)
        assert list(email.embedding) == FakeEmbedder.vector(email_text(email))


# A batch is capped, so a large backlog becomes several requests rather than one too large for Voyage.
def test_backfill_splits_large_backlogs(db, monkeypatch):
    monkeypatch.setattr(indexing, "BACKFILL_BATCH_TEXTS", 2)
    for i in range(5):
        seed_email(db, f"Message number {i}")
    db.commit()
    embedder = FakeEmbedder()
    assert backfill_embeddings(db, embedder) == 5
    assert [len(texts) for texts, _ in embedder.calls] == [2, 2, 1]


# A failing batch is skipped and counted out; backfill carries on with the rest.
def test_backfill_continues_past_failures(db, monkeypatch):
    monkeypatch.setattr(indexing, "BACKFILL_BATCH_TEXTS", 1)
    seed_email(db, "first")
    seed_email(db, "second")
    db.commit()

    class FailsOnFirst(FakeEmbedder):
        """Fails for the email whose body is "first"."""

        # Raise for "first", embed anything else.
        def __call__(self, texts, *, input_type):
            if any(t.endswith("first") for t in texts):
                raise EmbeddingError("Voyage returned 500")
            return super().__call__(texts, input_type=input_type)

    assert backfill_embeddings(db, FailsOnFirst()) == 1


# ---------- At intake ----------


# Intake embeds each email it reads, linked or not.
def test_intake_embeds_each_email(db):
    seed_shipment(db)
    linked = seed_email(db, ROLLED_BODY)
    unlinked = seed_email(db, "Exclusive offer on shipping labels", folder="spam")
    db.commit()
    embedder = FakeEmbedder()
    run_intake(
        db,
        "user_a",
        extractor=StubExtractor({"rolled": ROLLED_UPDATE}),
        pdf_reader=FakePdfReader(),
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
        embedder=embedder,
    )
    db.refresh(linked)
    db.refresh(unlinked)
    assert linked.embedding is not None and unlinked.embedding is not None


# Intake without an embedder (no Voyage key) still reads email; the vectors stay empty for a backfill.
def test_intake_without_embedder_still_works(db):
    seed_shipment(db)
    email = seed_email(db, ROLLED_BODY)
    db.commit()
    result = run_intake(
        db,
        "user_a",
        extractor=StubExtractor({"rolled": ROLLED_UPDATE}),
        pdf_reader=FakePdfReader(),
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
    )
    db.refresh(email)
    assert result.linked == 1 and email.embedding is None


# A Voyage failure during intake does not fail the email.
def test_intake_survives_embedding_failure(db):
    seed_shipment(db)
    seed_email(db, ROLLED_BODY)
    db.commit()
    result = run_intake(
        db,
        "user_a",
        extractor=StubExtractor({"rolled": ROLLED_UPDATE}),
        pdf_reader=FakePdfReader(),
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
        embedder=FakeEmbedder(error=EmbeddingError("Voyage returned 429")),
    )
    assert (result.linked, result.failed) == (1, 0)


# The intake route passes its embedder to the run.
def test_intake_route_uses_the_embedder(db):
    seed_shipment(db)
    email = seed_email(db, ROLLED_BODY)
    db.commit()
    embedder = FakeEmbedder()
    app.dependency_overrides.update(
        {
            get_session: lambda: db,
            get_checkpointer: lambda: InMemorySaver(serde=checkpoint_serde()),
            get_update_extractor: lambda: StubExtractor({"rolled": ROLLED_UPDATE}),
            get_pdf_reader: lambda: FakePdfReader(),
            get_embedder: lambda: embedder,
            require_user: lambda: "user_a",
        }
    )
    try:
        assert TestClient(app).post("/api/intake/run").json()["linked"] == 1
    finally:
        app.dependency_overrides.clear()
    db.refresh(email)
    assert email.embedding is not None and embedder.calls
