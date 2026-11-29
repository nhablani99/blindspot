"""The intake graph end to end on the test database: intake -> link_ids -> save_update (Claude stubbed)."""

from datetime import UTC, date, datetime

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlmodel import select

from app.checkpoint import checkpoint_serde
from app.intake.graph import run_intake
from app.intake.pdf import IntakeError
from app.intake.sample_pdf import make_pdf
from app.intake.schemas import ExtractedUpdate
from app.models import (
    Attachment,
    Contact,
    ContactRole,
    Email,
    EventType,
    PurchaseOrder,
    ReviewStatus,
    Shipment,
    Update,
)

ROLLED_BODY = (
    "Hi team, container MSKU7731026 for PO-1042 was rolled from MSC Lena to the next vessel, "
    "MSC Aurora. New ETA Long Beach: Nov 24. Regards, Harbor Forwarding"
)

ROLLED_UPDATE = ExtractedUpdate(
    event_type=EventType.vessel_change,
    container_no="MSKU7731026",
    po_reference="PO-1042",
    vessel="MSC Aurora",
    new_eta=date(2026, 11, 24),
    summary="Container rolled to MSC Aurora; new ETA Nov 24",
    confidence=0.92,
)


class StubExtractor:
    """Returns the update registered for the first matching phrase; records what it read."""

    def __init__(self, by_phrase: dict[str, ExtractedUpdate | Exception]):
        self.by_phrase, self.texts, self.sent_on = by_phrase, [], []

    # Look up the canned update for this email text.
    def __call__(self, email_text: str, sent_on: date) -> ExtractedUpdate:
        self.texts.append(email_text)
        self.sent_on.append(sent_on)
        for phrase, result in self.by_phrase.items():
            if phrase in email_text:
                if isinstance(result, Exception):
                    raise result
                return result
        return ExtractedUpdate()


class FakePdfReader:
    """The Claude PDF fallback, stubbed."""

    def __init__(self):
        self.calls = 0

    # Return a fixed transcription of a scanned page.
    def __call__(self, pdf: bytes) -> str:
        self.calls += 1
        return "CUSTOMS HOLD NOTICE: entry for PO-1042 held for exam"


# A PO with its shipment, owned by the given user.
def seed_shipment(db, po_number="PO-1042", user_id="user_a", container_no=None):
    supplier = Contact(user_id=user_id, name="Li Wei", email=f"{po_number}@yantian.example", company="Yantian Cookware", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number=po_number, user_id=user_id, supplier_id=supplier.id)
    db.add(po)
    db.flush()
    shipment = Shipment(po_id=po.id, container_no=container_no)
    db.add(shipment)
    db.flush()
    return shipment


# An unprocessed email in the given user's inbox.
def seed_email(db, body, subject="Shipment update", user_id="user_a", message_id=None, folder="inbox"):
    email = Email(
        message_id=message_id or f"<{abs(hash(body + subject + user_id))}@forwarder.example>",
        user_id=user_id,
        from_address="ops@harbor-forwarding.example",
        subject=subject,
        body=body,
        folder=folder,
        received_at=datetime(2026, 11, 27, 9, 30, tzinfo=UTC),
    )
    db.add(email)
    db.flush()
    return email


# Run the graph over a user's inbox with the given stubs. Seeds are committed first, as real
# emails are long before a run; the test's outer transaction still discards everything.
def run(db, extractor, pdf_reader=None, user_id="user_a"):
    db.commit()
    return run_intake(
        db, user_id, extractor=extractor, pdf_reader=pdf_reader or FakePdfReader(), checkpointer=InMemorySaver(serde=checkpoint_serde())
    )


# The "container rolled to next vessel" email links to PO-1042's shipment by its PO reference
# (that shipment has no container number yet) and leaves a pending update for review.
def test_rolled_container_email_links_to_po_1042_by_po_reference(db):
    shipment = seed_shipment(db)
    email = seed_email(db, ROLLED_BODY, subject="MSKU7731026 rolled to next vessel")
    result = run(db, StubExtractor({"rolled": ROLLED_UPDATE}))

    db.refresh(email)
    assert (email.shipment_id, email.link_method, email.processed) == (shipment.id, "fuzzy", True)
    assert 0.8 <= email.link_confidence <= 0.95
    update = db.exec(select(Update).where(Update.email_id == email.id)).one()
    assert (update.shipment_id, update.event_type, update.status) == (shipment.id, EventType.vessel_change, ReviewStatus.pending)
    assert update.summary == "Container rolled to MSC Aurora; new ETA Nov 24"
    assert update.confidence == 0.92
    assert update.extracted["new_eta"] == "2026-11-24" and update.extracted["vessel"] == "MSC Aurora"
    assert (result.processed, result.linked, result.unlinked, result.failed) == (1, 1, 0, 0)


# When the shipment already knows its container, the same email links exactly.
def test_rolled_container_email_links_exactly_by_container(db):
    shipment = seed_shipment(db, container_no="MSKU7731026")
    email = seed_email(db, ROLLED_BODY, subject="MSKU7731026 rolled to next vessel")
    run(db, StubExtractor({"rolled": ROLLED_UPDATE}))
    db.refresh(email)
    assert (email.shipment_id, email.link_method, email.link_confidence) == (shipment.id, "exact", 1.0)


# An email that matches nothing is marked processed, stays unlinked, and creates no update.
def test_unmatched_email_is_processed_without_an_update(db):
    seed_shipment(db)
    email = seed_email(db, "Exclusive offer on shipping labels", folder="spam")
    result = run(db, StubExtractor({}))
    db.refresh(email)
    assert (email.shipment_id, email.link_method, email.processed) == (None, None, True)
    assert db.exec(select(Update)).all() == []
    assert (result.linked, result.unlinked) == (0, 1)


# Spam that names a known shipment is surfaced like any other email.
def test_spam_that_matches_a_shipment_is_linked(db):
    shipment = seed_shipment(db)
    email = seed_email(db, ROLLED_BODY, subject="rolled", folder="spam")
    run(db, StubExtractor({"rolled": ROLLED_UPDATE}))
    db.refresh(email)
    assert email.shipment_id == shipment.id


# An email is only matched against its owner's shipments, never another user's.
def test_email_never_links_to_another_users_shipment(db):
    seed_shipment(db, user_id="user_b")
    email = seed_email(db, ROLLED_BODY, subject="rolled", user_id="user_a")
    run(db, StubExtractor({"rolled": ROLLED_UPDATE}))
    db.refresh(email)
    assert email.shipment_id is None


# A run only processes the signed-in user's inbox.
def test_run_only_touches_the_users_own_inbox(db):
    other = seed_email(db, ROLLED_BODY, subject="rolled", user_id="user_b")
    run(db, StubExtractor({"rolled": ROLLED_UPDATE}), user_id="user_a")
    db.refresh(other)
    assert other.processed is False


# An ID Claude reports but the email never contains cannot drive an exact link.
def test_invented_container_cannot_link(db):
    seed_shipment(db, po_number="PO-2001", container_no="TGHU1234567")
    email = seed_email(db, "Your cargo is delayed, sorry", subject="delay")
    invented = ExtractedUpdate(event_type=EventType.eta_change, container_no="TGHU1234567", summary="Delayed")
    run(db, StubExtractor({"delayed": invented}))
    db.refresh(email)
    assert email.shipment_id is None


# PDF text goes into the extraction and is saved on the attachment; scans use the Claude fallback.
def test_pdf_attachments_are_read_and_saved(db):
    shipment = seed_shipment(db)
    email = seed_email(db, "Please see attached.", subject="Documents")
    invoice = Attachment(
        email_id=email.id,
        filename="invoice.pdf",
        content=make_pdf(
            [
                "COMMERCIAL INVOICE CI-55120 for PO-1042",
                "Seller: Yantian Cookware Co., Ltd., Yantian District, Shenzhen",
                "2,000 x DO-5QT-RED Dutch oven 5qt red, USD 36,200.00",
            ]
        ),
    )
    scan = Attachment(email_id=email.id, filename="customs.pdf", content=make_pdf([]))
    db.add_all([invoice, scan])
    db.flush()
    held = ExtractedUpdate(event_type=EventType.customs_hold, po_reference="PO-1042", summary="Customs exam hold", confidence=0.8)
    extractor = StubExtractor({"CUSTOMS HOLD": held})
    reader = FakePdfReader()
    run(db, extractor, reader)

    db.refresh(invoice)
    db.refresh(scan)
    assert (invoice.extraction_method, scan.extraction_method, reader.calls) == ("pdfplumber", "claude", 1)
    assert "CI-55120" in invoice.extracted_text
    assert "CI-55120" in extractor.texts[0] and "CUSTOMS HOLD" in extractor.texts[0]
    db.refresh(email)
    assert email.shipment_id == shipment.id


# One unreadable email is left for the next run and does not stop the batch.
def test_failing_email_is_skipped_and_left_unprocessed(db):
    shipment = seed_shipment(db)
    broken = seed_email(db, "BROKEN message", subject="x")
    good = seed_email(db, ROLLED_BODY, subject="rolled")
    result = run(db, StubExtractor({"BROKEN": IntakeError("refused"), "rolled": ROLLED_UPDATE}))
    db.refresh(broken)
    db.refresh(good)
    assert (broken.processed, good.processed, good.shipment_id) == (False, True, shipment.id)
    assert db.exec(select(Update).where(Update.email_id == broken.id)).all() == []
    assert (result.processed, result.linked, result.failed) == (1, 1, 1)


# A second run finds nothing new to do and calls Claude zero times.
def test_second_run_does_nothing(db):
    seed_shipment(db)
    seed_email(db, ROLLED_BODY, subject="rolled")
    run(db, StubExtractor({"rolled": ROLLED_UPDATE}))
    extractor = StubExtractor({"rolled": ROLLED_UPDATE})
    result = run(db, extractor)
    assert (result.processed, extractor.texts) == (0, [])


# Dates without a year are read from when the email was sent, not when it is processed: an email
# sent Nov 2 saying "ETA Nov 24" means this year's Nov 24, even if the run happens on Nov 28.
def test_extractor_reads_dates_relative_to_when_the_email_was_sent(db):
    seed_shipment(db)
    email = seed_email(db, ROLLED_BODY, subject="rolled")
    email.received_at = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
    db.add(email)
    extractor = StubExtractor({"rolled": ROLLED_UPDATE})
    run(db, extractor)
    assert extractor.sent_on == [date(2026, 11, 2)]
