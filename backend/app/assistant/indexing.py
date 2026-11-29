"""Indexing email for search: each email's cleaned subject and body, and its attachments' text, cut into
chunks (email_chunks) with a full-text column and a Voyage vector.

Intake indexes each email as it reads it (the intake graph's embed node). Chunks are written even when
embedding fails, so keyword search never waits on Voyage; vectors missed because Voyage was down or no
key was set yet are filled in by the backfill, which also chunks emails from before chunking existed:

    cd backend && ./venv/bin/python -m app.assistant.indexing
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from sqlmodel import Session, select

from app.assistant.chunking import chunk_words, clean_email_body
from app.assistant.embeddings import Embedder, EmbeddingError, Reranker, VoyageEmbedder, VoyageReranker
from app.config import settings
from app.models import Attachment, Email, EmailChunk

logger = logging.getLogger(__name__)

# Backfill sends many chunks per request: keys without a payment method get only a few requests a
# minute. Each request stays well under Voyage's limits (1,000 inputs; 320K tokens for voyage-4, and
# ~400K characters is roughly 100K tokens), so long PDF attachments cannot make one request too large.
BACKFILL_BATCH_TEXTS = 100
BACKFILL_BATCH_CHARS = 400_000


# The email as one document: its subject, then its body.
def email_text(email: Email) -> str:
    return f"{email.subject}\n\n{email.body}"


# The rows to embed for one email, in order: the email itself, then each attachment with text.
def _documents(session: Session, email: Email) -> list[tuple[Email | Attachment, str]]:
    attachments = session.exec(select(Attachment).where(Attachment.email_id == email.id).order_by(Attachment.id))
    return [(email, email_text(email))] + [(a, a.extracted_text) for a in attachments if a.extracted_text and a.extracted_text.strip()]


# Embed the documents in one call and stage their vectors; False (vectors left empty) when Voyage fails.
def _embed(session: Session, documents: list[tuple[Email | Attachment, str]], embedder: Embedder) -> bool:
    try:
        vectors = embedder([text for _, text in documents], input_type="document")
    except EmbeddingError as e:
        logger.warning("email_embedding_failed email_ids=%s error=%s", sorted({_email_id(r) for r, _ in documents}), e)
        return False
    for (row, _), vector in zip(documents, vectors):
        row.embedding = vector
        session.add(row)
    return True


# The email a document row belongs to.
def _email_id(row: Email | Attachment) -> int:
    return row.email_id if isinstance(row, Attachment) else row.id


# Embed the email and its attachments' text in one call and stage the vectors on the session. Returns
# False, leaving the vectors empty, when Voyage fails: search must never stop intake. The caller commits.
def embed_email(session: Session, email_id: int, embedder: Embedder) -> bool:
    email = session.get(Email, email_id)
    if email.embedding is not None:
        return True
    return _embed(session, _documents(session, email), embedder)


# ---------- Chunks ----------


# The email's chunks, unsaved: its cleaned subject and body, then each attachment's text, cut to size.
def build_chunks(session: Session, email: Email) -> list[EmailChunk]:
    if not email.user_id:
        return []  # an email with no inbox owner is never searchable
    pieces: list[tuple[int | None, str]] = [(None, f"{email.subject}\n\n{clean_email_body(email.body)}")]
    for a in session.exec(select(Attachment).where(Attachment.email_id == email.id).order_by(Attachment.id)):
        if a.extracted_text and a.extracted_text.strip():
            pieces.append((a.id, a.extracted_text))
    return [
        EmailChunk(email_id=email.id, attachment_id=attachment_id, user_id=email.user_id, chunk_index=i, text=chunk)
        for attachment_id, text in pieces
        for i, chunk in enumerate(chunk_words(text))
    ]


# Embed the chunks in one call and stage their vectors; False (vectors left empty) when Voyage fails.
def _embed_chunks(session: Session, chunks: list[EmailChunk], embedder: Embedder) -> bool:
    try:
        vectors = embedder([c.text for c in chunks], input_type="document")
    except EmbeddingError as e:
        logger.warning("chunk_embedding_failed email_ids=%s chunks=%d error=%s", sorted({c.email_id for c in chunks}), len(chunks), e)
        return False
    for chunk, vector in zip(chunks, vectors):
        chunk.embedding = vector
        session.add(chunk)
    return True


# Write the email's chunks if it has none, then embed any without a vector. Returns True when every
# chunk has a vector; False (never raising) when there is no embedder or Voyage fails, leaving the
# chunks ready for keyword search. Changes are staged; the caller commits.
def index_email(session: Session, email_id: int, embedder: Embedder | None) -> bool:
    email = session.get(Email, email_id)
    chunks = list(session.exec(select(EmailChunk).where(EmailChunk.email_id == email.id).order_by(EmailChunk.id)))
    if not chunks:
        chunks = build_chunks(session, email)
        session.add_all(chunks)
        session.flush()
    if not chunks:
        return False
    missing = [c for c in chunks if c.embedding is None]
    if not missing:
        return True
    if embedder is None:
        return False
    return _embed_chunks(session, missing, embedder)


# Chunks grouped into requests within the batch limits.
def _batches(chunks: list[EmailChunk]) -> list[list[EmailChunk]]:
    batches: list[list[EmailChunk]] = []
    current: list[EmailChunk] = []
    chars = 0
    for chunk in chunks:
        if current and (len(current) + 1 > BACKFILL_BATCH_TEXTS or chars + len(chunk.text) > BACKFILL_BATCH_CHARS):
            batches.append(current)
            current, chars = [], 0
        current.append(chunk)
        chars += len(chunk.text)
    if current:
        batches.append(current)
    return batches


@dataclass
class BackfillResult:
    emails_chunked: int = 0
    chunks_embedded: int = 0
    chunks_failed: int = 0  # left without a vector this time (Voyage refused); the next backfill retries


# Chunk every email that has no chunks (no Voyage needed), then embed every chunk without a vector,
# many per request and one transaction per request. A failed request is rolled back and skipped.
def backfill(session: Session, embedder: Embedder | None) -> BackfillResult:
    result = BackfillResult()
    chunked = select(EmailChunk.email_id)
    for email in session.exec(select(Email).where(Email.id.notin_(chunked)).order_by(Email.id)).all():
        chunks = build_chunks(session, email)
        if chunks:
            session.add_all(chunks)
            result.emails_chunked += 1
    session.commit()
    if embedder is not None:
        pending = list(session.exec(select(EmailChunk).where(EmailChunk.embedding.is_(None)).order_by(EmailChunk.id)))
        for batch in _batches(pending):
            if _embed_chunks(session, batch, embedder):
                session.commit()
                result.chunks_embedded += len(batch)
            else:
                session.rollback()
                result.chunks_failed += len(batch)
    logger.info(
        "search_backfill emails_chunked=%d chunks_embedded=%d chunks_failed=%d",
        result.emails_chunked, result.chunks_embedded, result.chunks_failed,
    )
    return result


# One Voyage client per key and model.
@lru_cache
def _voyage(api_key: str, model: str) -> VoyageEmbedder:
    return VoyageEmbedder(api_key, model=model)


# The configured Voyage embedder, or None without a key (vectors then stay empty; search is keyword-only).
def configured_embedder() -> Optional[Embedder]:
    if not settings.voyage_api_key:
        return None
    return _voyage(settings.voyage_api_key, settings.voyage_model)


# One Voyage reranker per key and model.
@lru_cache
def _voyage_reranker(api_key: str, model: str) -> VoyageReranker:
    return VoyageReranker(api_key, model=model)


# The Voyage reranker when RERANK_ENABLED is on and a key is set; otherwise None (merged order is kept).
def configured_reranker() -> Optional[Reranker]:
    if not settings.rerank_enabled or not settings.voyage_api_key:
        return None
    return _voyage_reranker(settings.voyage_api_key, settings.voyage_rerank_model)


# Backfill from the command line.
def main() -> None:
    from app.db import engine

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    embedder = configured_embedder()
    if embedder is None:
        print("No VOYAGE_API_KEY: writing chunks for keyword search only")
    with Session(engine) as session:
        result = backfill(session, embedder)
    print(f"Chunked {result.emails_chunked} email(s); embedded {result.chunks_embedded} chunk(s), {result.chunks_failed} failed")


if __name__ == "__main__":
    main()
