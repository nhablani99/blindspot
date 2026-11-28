"""The intake agent as the first nodes of a LangGraph graph: intake -> link_ids -> save_update.

intake       reads the email and its PDFs, asks Claude for an ExtractedUpdate, drops invented IDs
link_ids     matches the IDs to one of the inbox owner's shipments with plain code
save_update  on a match, stores a pending update for review

Nodes stage changes on the session; the runner commits once per email, so a failure rolls back
only that email and leaves it unprocessed for the next run.
"""

import logging
from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlmodel import Session, select

from app.intake.extract import UpdateExtractor, drop_unsupported_ids
from app.intake.linking import Link, ShipmentRef, link_shipment
from app.intake.pdf import IntakeError, PdfReader, extract_pdf_text
from app.intake.schemas import ExtractedUpdate, IntakeRunResult
from app.models import Attachment, Email, EventType, PurchaseOrder, Shipment, Update

logger = logging.getLogger(__name__)


class IntakeState(TypedDict, total=False):
    email_id: int
    update: ExtractedUpdate
    link: Optional[Link]


# The email's subject, body and every attachment's text, as one document for extraction.
def _email_text(email: Email, attachments: list[Attachment]) -> str:
    parts = [f"Subject: {email.subject}", f"From: {email.from_address}", "", email.body]
    for a in attachments:
        if a.extracted_text:
            parts += ["", f"--- Attachment: {a.filename} ---", a.extracted_text]
    return "\n".join(parts)


# The inbox owner's shipments with the IDs the linker compares against.
def _owner_shipments(session: Session, user_id: Optional[str]) -> list[ShipmentRef]:
    if not user_id:
        return []
    rows = session.exec(
        select(Shipment, PurchaseOrder.po_number)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(PurchaseOrder.user_id == user_id)
    ).all()
    return [ShipmentRef(s.id, po_number, s.container_no, s.booking_no, s.bl_no) for s, po_number in rows]


# Build the graph around one session and the injected Claude-backed readers.
def build_intake_graph(session: Session, extractor: UpdateExtractor, pdf_reader: PdfReader):
    # Read the email and its PDFs, extract an update, and drop IDs the text does not contain.
    def intake(state: IntakeState) -> IntakeState:
        email = session.get(Email, state["email_id"])
        attachments = list(session.exec(select(Attachment).where(Attachment.email_id == email.id).order_by(Attachment.id)))
        for a in attachments:
            if a.content and a.extracted_text is None and a.filename.lower().endswith(".pdf"):
                result = extract_pdf_text(a.content, pdf_reader)
                a.extracted_text, a.extraction_method = result.text, result.method
                session.add(a)
        text = _email_text(email, attachments)
        # Dates in an email ("ETA Nov 24") mean relative to when it was sent, not when it is processed.
        return {"update": drop_unsupported_ids(extractor(text, email.received_at.date()), text)}

    # Match the update's IDs to one of the owner's shipments; record the link, or mark it looked at.
    def link_ids(state: IntakeState) -> IntakeState:
        email = session.get(Email, state["email_id"])
        update = state["update"]
        link = link_shipment(
            _owner_shipments(session, email.user_id),
            container_no=update.container_no,
            booking_no=update.booking_no,
            bl_no=update.bl_no,
            po_reference=update.po_reference,
        )
        if link:
            email.shipment_id, email.link_method, email.link_confidence = link.shipment_id, link.method, link.confidence
        else:
            # Looked at and matched nothing: not re-sent to Claude on the next run.
            email.processed = True
        session.add(email)
        return {"link": link}

    # Store a pending update for the matched shipment and mark the email processed.
    def save_update(state: IntakeState) -> IntakeState:
        email = session.get(Email, state["email_id"])
        update, link = state["update"], state["link"]
        session.add(
            Update(
                email_id=email.id,
                shipment_id=link.shipment_id,
                event_type=update.event_type or EventType.other,
                summary=(update.summary or email.subject)[:280],
                extracted=update.model_dump(mode="json"),
                confidence=min(max(update.confidence or 0.0, 0.0), 1.0),
            )
        )
        email.processed = True
        session.add(email)
        return {}

    graph = StateGraph(IntakeState)
    graph.add_node("intake", intake)
    graph.add_node("link_ids", link_ids)
    graph.add_node("save_update", save_update)
    graph.add_edge(START, "intake")
    graph.add_edge("intake", "link_ids")
    graph.add_conditional_edges("link_ids", lambda s: "save_update" if s.get("link") else END, ["save_update", END])
    graph.add_edge("save_update", END)
    return graph.compile()


# Process every unprocessed email in one user's inbox, one transaction per email.
def run_intake(session: Session, user_id: str, *, extractor: UpdateExtractor, pdf_reader: PdfReader) -> IntakeRunResult:
    graph = build_intake_graph(session, extractor, pdf_reader)
    attempted: list[int] = []
    linked = unlinked = failed = 0
    while True:
        # Lock one email at a time so two runs at once never process the same email.
        email = session.exec(
            select(Email)
            .where(Email.user_id == user_id, Email.processed == False, Email.id.notin_(attempted))  # noqa: E712
            .order_by(Email.received_at, Email.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if email is None:
            break
        attempted.append(email.id)
        try:
            final = graph.invoke({"email_id": email.id})
            session.commit()
        except IntakeError as e:
            session.rollback()
            failed += 1
            logger.warning("intake_email_failed user_id=%s email_id=%s error=%s", user_id, attempted[-1], e)
            continue
        if final.get("link"):
            linked += 1
        else:
            unlinked += 1
        logger.info("intake_email_done user_id=%s email_id=%s linked=%s", user_id, attempted[-1], bool(final.get("link")))
    return IntakeRunResult(processed=linked + unlinked, linked=linked, unlinked=unlinked, failed=failed)
