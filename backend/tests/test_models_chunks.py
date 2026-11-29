"""email_chunks: the searchable pieces of each email and attachment, with a vector and a full-text column."""

from sqlalchemy import func, text
from sqlmodel import select

from app.models import EMBEDDING_DIMENSIONS, Attachment, Email, EmailChunk
from tests.test_intake_graph import seed_email


# A chunk of an email (or of one of its attachments).
def chunk(db, email, words, *, attachment=None, index=0, embedding=None) -> EmailChunk:
    row = EmailChunk(
        email_id=email.id,
        attachment_id=attachment.id if attachment else None,
        user_id=email.user_id,
        chunk_index=index,
        text=words,
        embedding=embedding,
    )
    db.add(row)
    db.flush()
    return row


# A chunk keeps its text and an optional vector; the vector can be filled in later.
def test_chunk_stores_text_and_optional_embedding(db):
    email = seed_email(db, "body")
    without = chunk(db, email, "Terminal congestion at Long Beach")
    with_vector = chunk(db, email, "Second chunk", index=1, embedding=[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1))
    db.expire_all()
    assert db.get(EmailChunk, without.id).embedding is None
    assert db.get(EmailChunk, with_vector.id).embedding[0] == 1.0
    assert db.get(EmailChunk, without.id).user_id == "user_a"


# The full-text column is generated from the text by Postgres: stemmed words and whole identifiers match.
def test_search_vector_is_generated_for_full_text_search(db):
    email = seed_email(db, "body")
    row = chunk(db, email, "Heavy congestion delayed container MSKU7734512 at the terminal")
    matches = lambda q: db.exec(  # noqa: E731
        select(EmailChunk.id).where(EmailChunk.search_vector.op("@@")(func.websearch_to_tsquery("english", q)))
    ).all()
    assert matches("congested terminals") == [row.id]  # stemming: congested ~ congestion, terminals ~ terminal
    assert matches("MSKU7734512") == [row.id]
    assert matches("customs") == []


# Deleting an email (or an attachment) deletes its chunks.
def test_chunks_go_with_their_email_and_attachment(db):
    email = seed_email(db, "body")
    attachment = Attachment(email_id=email.id, filename="notice.pdf", extracted_text="notice")
    db.add(attachment)
    db.flush()
    body_id = chunk(db, email, "body text").id
    attachment_chunk_id = chunk(db, email, "notice text", attachment=attachment).id
    email_id = email.id
    db.delete(attachment)
    db.flush()
    db.expire_all()  # the cascade runs in Postgres; read past the session's cached copies
    assert db.get(EmailChunk, attachment_chunk_id) is None
    db.delete(db.get(Email, email_id))
    db.flush()
    db.expire_all()
    assert db.get(EmailChunk, body_id) is None


# The vector column has an HNSW index (cosine) and the full-text column a GIN index.
def test_chunk_indexes_exist(db):
    indexes = dict(
        db.exec(text("select indexname, indexdef from pg_indexes where tablename = 'email_chunks'")).all()
    )
    assert any("USING hnsw" in d and "vector_cosine_ops" in d for d in indexes.values())
    assert any("USING gin" in d and "search_vector" in d for d in indexes.values())


# Vectors live only on chunks: the old per-email and per-attachment columns are gone.
def test_emails_and_attachments_have_no_vector_column(db):
    columns = dict(
        db.exec(
            text(
                "select table_name, string_agg(column_name, ',') from information_schema.columns "
                "where table_name in ('emails', 'attachments') group by table_name"
            )
        ).all()
    )
    assert "embedding" not in columns["emails"].split(",")
    assert "embedding" not in columns["attachments"].split(",")
