"""Storing the vectors semantic email search compares against: one per email, one per attachment with text.

Intake embeds each email as it reads it (the intake graph's embed node). Anything missed, because
Voyage was down or no key was set yet, is picked up by the backfill:

    cd backend && ./venv/bin/python -m app.assistant.indexing
"""

import logging
from functools import lru_cache
from typing import Optional

from sqlmodel import Session, select

from app.assistant.embeddings import Embedder, EmbeddingError, VoyageEmbedder
from app.config import settings
from app.models import Attachment, Email

logger = logging.getLogger(__name__)

# Backfill sends many emails per request: keys without a payment method get only a few requests a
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


# Groups of emails' documents, each within the batch limits (an email's documents stay together).
def _batches(per_email: list[list[tuple[Email | Attachment, str]]]) -> list[list[tuple[Email | Attachment, str]]]:
    batches: list[list[tuple[Email | Attachment, str]]] = []
    current: list[tuple[Email | Attachment, str]] = []
    for documents in per_email:
        chars = sum(len(t) for _, t in current) + sum(len(t) for _, t in documents)
        if current and (len(current) + len(documents) > BACKFILL_BATCH_TEXTS or chars > BACKFILL_BATCH_CHARS):
            batches.append(current)
            current = []
        current = current + documents
    if current:
        batches.append(current)
    return batches


# Embed every email that has no vector yet, many per request and one transaction per request; a
# failed request is rolled back and skipped. Returns how many emails were embedded.
def backfill_embeddings(session: Session, embedder: Embedder) -> int:
    emails = session.exec(select(Email).where(Email.embedding.is_(None)).order_by(Email.id)).all()
    embedded = 0
    for batch in _batches([_documents(session, e) for e in emails]):
        emails_in_batch = sum(isinstance(row, Email) for row, _ in batch)
        if _embed(session, batch, embedder):
            session.commit()
            embedded += emails_in_batch
        else:
            session.rollback()
    logger.info("email_embedding_backfill embedded=%d of=%d", embedded, len(emails))
    return embedded


# One Voyage client per key and model.
@lru_cache
def _voyage(api_key: str, model: str) -> VoyageEmbedder:
    return VoyageEmbedder(api_key, model=model)


# The configured Voyage embedder, or None without a key (vectors then stay empty; search is keyword-only).
def configured_embedder() -> Optional[Embedder]:
    if not settings.voyage_api_key:
        return None
    return _voyage(settings.voyage_api_key, settings.voyage_model)


# Backfill from the command line.
def main() -> None:
    from app.db import engine

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    embedder = configured_embedder()
    if embedder is None:
        raise SystemExit("Set VOYAGE_API_KEY in backend/.env first")
    with Session(engine) as session:
        print(f"Embedded {backfill_embeddings(session, embedder)} email(s)")


if __name__ == "__main__":
    main()
