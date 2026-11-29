"""Embedding emails and their attachments for semantic search: at intake, and by backfill (Voyage faked)."""

import math
import zlib

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app.assistant import indexing
from app.assistant.embeddings import EmbeddingError
from app.assistant.indexing import backfill, embed_email, email_text, index_email
from app.auth import require_user
from app.checkpoint import checkpoint_serde, get_checkpointer
from app.db import get_session
from app.intake.graph import run_intake
from app.intake.routes import get_embedder, get_pdf_reader, get_update_extractor
from app.main import app
from sqlmodel import select

from app.models import EMBEDDING_DIMENSIONS, Attachment, Email, EmailChunk
from tests.test_intake_graph import ROLLED_BODY, ROLLED_UPDATE, FakePdfReader, StubExtractor, seed_email, seed_shipment

# Words that mean the same thing to the fake embedder share an axis, so related texts point the same way.
CONCEPTS = {
    "port": ("port", "terminal", "congestion", "berth", "dock", "harbor", "quay"),
    "customs": ("customs", "clearance", "inspection", "duty"),
    "invoice": ("invoice", "payment", "price"),
    "vessel": ("vessel", "ship", "rolled", "sailing"),
}
# Texts about none of the concepts get an axis of their own, chosen by hashing their words, so two
# unrelated texts are far apart (a single shared "misc" axis would make them look identical).
MISC_AXES = range(len(CONCEPTS), 512)


class FakeEmbedder:
    """A deterministic stand-in for Voyage: a unit vector over concept axes. Records every call."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[tuple[list[str], str]] = []
        self.error = error

    # One vector per text: how often each concept's words appear, normalized; no concept → a hashed axis.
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
            v[MISC_AXES[zlib.crc32(" ".join(sorted(set(words))).encode()) % len(MISC_AXES)]] = 1.0
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]


# The test suite never reaches Voyage: conftest blanks the key for the app, whatever backend/.env holds.
def test_tests_never_reach_voyage():
    from app.assistant.indexing import configured_embedder

    assert configured_embedder() is None


# ---------- embed_email (the per-email vector columns; removed once search reads chunks) ----------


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


# The email's chunks, in order (body chunks first, then each attachment's).
def chunks_of(db, email) -> list[EmailChunk]:
    return list(
        db.exec(
            select(EmailChunk)
            .where(EmailChunk.email_id == email.id)
            .order_by(EmailChunk.attachment_id.nulls_first(), EmailChunk.attachment_id, EmailChunk.chunk_index)
        )
    )


# ---------- index_email: chunks at intake ----------


# The cleaned subject and body become one chunk, each attachment its own, all embedded in one call.
def test_index_email_writes_and_embeds_chunks(db):
    email = seed_email(db, "Berth delayed by terminal congestion.\n\n> old quoted question", subject="Port update")
    db.add(Attachment(email_id=email.id, filename="notice.pdf", extracted_text="Customs inspection notice"))
    db.add(Attachment(email_id=email.id, filename="photo.jpg"))  # no text: nothing to index
    db.flush()
    embedder = FakeEmbedder()

    assert index_email(db, email.id, embedder) is True

    body, attachment = chunks_of(db, email)
    assert body.text == "Port update Berth delayed by terminal congestion."  # quoted reply stripped
    assert (body.attachment_id, body.user_id, body.chunk_index) == (None, "user_a", 0)
    assert attachment.text == "Customs inspection notice" and attachment.attachment_id is not None
    [(texts, input_type)] = embedder.calls
    assert input_type == "document" and texts == [body.text, attachment.text]
    assert list(body.embedding) == FakeEmbedder.vector(body.text)


# A long attachment is cut into ordered, overlapping chunks.
def test_long_attachment_becomes_several_chunks(db):
    email = seed_email(db, "See attached.")
    db.add(Attachment(email_id=email.id, filename="bl.pdf", extracted_text=" ".join(f"w{i}" for i in range(900))))
    db.flush()
    index_email(db, email.id, FakeEmbedder())
    attachment_chunks = [c for c in chunks_of(db, email) if c.attachment_id]
    assert [c.chunk_index for c in attachment_chunks] == [0, 1, 2]


# Voyage failing leaves the chunks in place without vectors, so keyword search still finds the email.
def test_embedding_failure_keeps_chunks_for_keyword_search(db):
    email = seed_email(db, "Terminal congestion")
    assert index_email(db, email.id, FakeEmbedder(error=EmbeddingError("Voyage returned 429"))) is False
    [chunk] = chunks_of(db, email)
    assert chunk.embedding is None and chunk.text.endswith("Terminal congestion")


# Without an embedder (no key) chunks are still written.
def test_without_embedder_chunks_are_still_written(db):
    email = seed_email(db, "Terminal congestion")
    assert index_email(db, email.id, None) is False
    assert len(chunks_of(db, email)) == 1


# Indexing again embeds only what is missing and never duplicates chunks.
def test_reindexing_fills_missing_vectors_without_duplicates(db):
    email = seed_email(db, "Terminal congestion")
    index_email(db, email.id, None)
    embedder = FakeEmbedder()
    assert index_email(db, email.id, embedder) is True
    assert index_email(db, email.id, embedder) is True
    [chunk] = chunks_of(db, email)
    assert chunk.embedding is not None
    assert len(embedder.calls) == 1  # the second run had nothing to do


# An email with no inbox owner is never searchable, so it gets no chunks.
def test_email_without_owner_gets_no_chunks(db):
    email = seed_email(db, "Orphan message")
    email.user_id = None
    db.add(email)
    db.flush()
    assert index_email(db, email.id, FakeEmbedder()) is False
    assert chunks_of(db, email) == []


# ---------- Backfill ----------


# Backfill chunks every email that has none, then embeds missing vectors in few requests.
def test_backfill_chunks_and_embeds_in_one_request(db):
    emails = [seed_email(db, f"Message number {i}", user_id="user_a" if i % 2 else "user_b") for i in range(5)]
    db.commit()
    embedder = FakeEmbedder()
    result = backfill(db, embedder)
    assert (result.emails_chunked, result.chunks_embedded, result.chunks_failed) == (5, 5, 0)
    assert len(embedder.calls) == 1
    for email in emails:
        [chunk] = chunks_of(db, email)
        assert chunk.embedding is not None and chunk.user_id == email.user_id


# Without a key, backfill still writes chunks, ready for keyword search.
def test_backfill_without_embedder_only_chunks(db):
    email = seed_email(db, "Customs hold")
    db.commit()
    result = backfill(db, None)
    assert (result.emails_chunked, result.chunks_embedded) == (1, 0)
    assert chunks_of(db, email)[0].embedding is None


# A large backlog is split into capped requests.
def test_backfill_splits_large_backlogs(db, monkeypatch):
    monkeypatch.setattr(indexing, "BACKFILL_BATCH_TEXTS", 2)
    for i in range(5):
        seed_email(db, f"Message number {i}")
    db.commit()
    embedder = FakeEmbedder()
    assert backfill(db, embedder).chunks_embedded == 5
    assert [len(texts) for texts, _ in embedder.calls] == [2, 2, 1]


# A failed request is skipped and counted; backfill carries on with the rest.
def test_backfill_continues_past_failures(db, monkeypatch):
    monkeypatch.setattr(indexing, "BACKFILL_BATCH_TEXTS", 1)
    seed_email(db, "first")
    seed_email(db, "second")
    db.commit()

    class FailsOnFirst(FakeEmbedder):
        """Fails for the chunk ending in "first"."""

        # Raise for "first", embed anything else.
        def __call__(self, texts, *, input_type):
            if any(t.endswith("first") for t in texts):
                raise EmbeddingError("Voyage returned 500")
            return super().__call__(texts, input_type=input_type)

    result = backfill(db, FailsOnFirst())
    assert (result.chunks_embedded, result.chunks_failed) == (1, 1)


# ---------- At intake ----------


# Intake indexes each email it reads, linked or not.
def test_intake_indexes_each_email(db):
    seed_shipment(db)
    linked = seed_email(db, ROLLED_BODY)
    unlinked = seed_email(db, "Exclusive offer on shipping labels", folder="spam")
    db.commit()
    run_intake(
        db,
        "user_a",
        extractor=StubExtractor({"rolled": ROLLED_UPDATE}),
        pdf_reader=FakePdfReader(),
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
        embedder=FakeEmbedder(),
    )
    assert all(c.embedding is not None for c in chunks_of(db, linked) + chunks_of(db, unlinked))
    assert chunks_of(db, linked) and chunks_of(db, unlinked)


# Intake without an embedder still reads email and writes chunks without vectors.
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
    assert result.linked == 1
    assert [c.embedding for c in chunks_of(db, email)] == [None]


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
    assert chunks_of(db, email)[0].embedding is not None and embedder.calls


# ---------- Reranker flag ----------


# The reranker exists only with RERANK_ENABLED on and a Voyage key; off by default.
def test_reranker_needs_the_flag_and_a_key(monkeypatch):
    from app.assistant.embeddings import VoyageReranker
    from app.assistant.indexing import configured_reranker
    from app.config import settings

    assert settings.rerank_enabled is False
    monkeypatch.setattr(settings, "voyage_api_key", "pa-test")
    assert configured_reranker() is None  # flag off
    monkeypatch.setattr(settings, "rerank_enabled", True)
    assert isinstance(configured_reranker(), VoyageReranker)
    monkeypatch.setattr(settings, "voyage_api_key", "")
    assert configured_reranker() is None  # no key
