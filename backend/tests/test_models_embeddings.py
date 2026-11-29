"""Embeddings on emails and attachments (pgvector): stored, optional, and comparable by cosine distance."""

from sqlmodel import select

from app.models import EMBEDDING_DIMENSIONS, Attachment, Email
from tests.test_intake_graph import seed_email


# A unit vector pointing along one axis.
def axis(i: int) -> list[float]:
    v = [0.0] * EMBEDDING_DIMENSIONS
    v[i] = 1.0
    return v


# An email's embedding is stored and read back as the same vector; it is optional.
def test_email_embedding_round_trips(db):
    with_vector = seed_email(db, "Terminal congestion at Long Beach")
    with_vector.embedding = axis(0)
    without = seed_email(db, "No vector yet")
    db.add(with_vector)
    db.flush()
    db.expire_all()
    assert list(db.get(Email, with_vector.id).embedding) == axis(0)
    assert db.get(Email, without.id).embedding is None


# Attachments carry their own embedding.
def test_attachment_embedding_round_trips(db):
    email = seed_email(db, "See attached")
    attachment = Attachment(email_id=email.id, filename="notice.pdf", extracted_text="Port congestion notice", embedding=axis(1))
    db.add(attachment)
    db.flush()
    db.expire_all()
    assert list(db.get(Attachment, attachment.id).embedding) == axis(1)


# The database orders by cosine distance: the nearest vector comes first.
def test_cosine_distance_orders_nearest_first(db):
    near = seed_email(db, "near")
    far = seed_email(db, "far")
    near.embedding = [0.9, 0.1] + [0.0] * (EMBEDDING_DIMENSIONS - 2)
    far.embedding = axis(1)
    db.add_all([near, far])
    db.flush()
    rows = db.exec(
        select(Email.id).where(Email.id.in_([near.id, far.id])).order_by(Email.embedding.cosine_distance(axis(0)))
    ).all()
    assert rows == [near.id, far.id]
