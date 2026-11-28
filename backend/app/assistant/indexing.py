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


# The email as one document: its subject, then its body.
def email_text(email: Email) -> str:
    return f"{email.subject}\n\n{email.body}"


# Embed the email and its attachments' text in one call and stage the vectors on the session. Returns
# False, leaving the vectors empty, when Voyage fails: search must never stop intake. The caller commits.
def embed_email(session: Session, email_id: int, embedder: Embedder) -> bool:
    email = session.get(Email, email_id)
    if email.embedding is not None:
        return True
    attachments = [
        a
        for a in session.exec(select(Attachment).where(Attachment.email_id == email.id).order_by(Attachment.id))
        if a.extracted_text and a.extracted_text.strip()
    ]
    try:
        vectors = embedder([email_text(email), *(a.extracted_text for a in attachments)], input_type="document")
    except EmbeddingError as e:
        logger.warning("email_embedding_failed email_id=%s error=%s", email.id, e)
        return False
    email.embedding = vectors[0]
    for attachment, vector in zip(attachments, vectors[1:]):
        attachment.embedding = vector
    session.add_all([email, *attachments])
    return True


# Embed every email that has no vector yet, one transaction each; returns how many were embedded.
def backfill_embeddings(session: Session, embedder: Embedder) -> int:
    email_ids = session.exec(select(Email.id).where(Email.embedding.is_(None)).order_by(Email.id)).all()
    embedded = 0
    for email_id in email_ids:
        if embed_email(session, email_id, embedder):
            session.commit()
            embedded += 1
        else:
            session.rollback()
    logger.info("email_embedding_backfill embedded=%d of=%d", embedded, len(email_ids))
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
