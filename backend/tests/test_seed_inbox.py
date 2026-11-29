"""The mock inbox seed: realistic emails for one user, safe to run twice."""

from sqlmodel import select

from app.models import Attachment, Email
from app.seed_inbox import SEED_EMAILS, seed_inbox


# Seeding adds every mock email to the given user's inbox, unprocessed.
def test_seed_adds_unprocessed_emails_for_the_user(db):
    added = seed_inbox(db, "user_a")
    emails = db.exec(select(Email)).all()
    assert added == len(SEED_EMAILS) == len(emails)
    assert {e.user_id for e in emails} == {"user_a"}
    assert not any(e.processed for e in emails)
    assert {e.folder for e in emails} == {"inbox", "spam"}


# The story email is there: the container rolled to the next vessel, for PO-1042.
def test_seed_includes_the_rolled_container_email(db):
    seed_inbox(db, "user_a")
    rolled = [e for e in db.exec(select(Email)).all() if "rolled" in e.subject.lower()]
    assert len(rolled) == 1 and "PO-1042" in rolled[0].body


# Attachments carry real PDF bytes, including one scan with no text layer.
def test_seed_attachments_are_pdfs(db):
    seed_inbox(db, "user_a")
    attachments = db.exec(select(Attachment)).all()
    assert len(attachments) >= 2
    assert all(a.content.startswith(b"%PDF") for a in attachments)


# Running the seed twice adds nothing the second time.
def test_seed_is_idempotent(db):
    seed_inbox(db, "user_a")
    assert seed_inbox(db, "user_a") == 0
    assert len(db.exec(select(Email)).all()) == len(SEED_EMAILS)


# The search demo email: terminal congestion delays the rolled container's berth. It never says "port",
# so "problem at the port" can only find it by meaning.
def test_seed_includes_the_terminal_congestion_email(db):
    seed_inbox(db, "user_a")
    [congestion] = [e for e in db.exec(select(Email)).all() if "congestion" in e.subject.lower()]
    assert "MSKU7731026" in congestion.body and "PO-1042" in congestion.body
    words = {w.strip(".,:;()").lower() for w in f"{congestion.subject} {congestion.body}".split()}
    assert "port" not in words
