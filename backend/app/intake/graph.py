"""The intake agent as a LangGraph graph that pauses for the user's review.

intake          reads the email and its PDFs, asks Claude for an ExtractedUpdate, drops invented IDs
embed           stores the email's and attachments' vectors for the assistant's semantic search; a
                Voyage failure (or no key) leaves them empty for a later backfill, never failing intake
link_ids        matches the IDs to one of the inbox owner's shipments with plain code
save_update     on a match, stores a pending update for review
notify_user     pauses the thread with interrupt() until the user accepts or rejects
apply_decision  on resume, applies the decision (app/notifications/decisions.py)
impact          after an accept, reforecasts the shipment's stockout risk (app/impact/) and discards
                pending department drafts from earlier updates, which the new forecast makes stale
comms_draft     at medium or high risk, drafts one message per department that must act (app/comms/)
comms_review    pauses the thread with interrupt() until every draft is approved or discarded

comms_draft and comms_review are separate nodes because LangGraph re-runs a whole node on resume:
drafting before interrupt() in the same node would call Claude again and save duplicate drafts.

One thread per email (thread_config), which is one thread per update: an email yields at most one.
Nodes stage changes on the session; the caller commits once per email on intake and once per
decision on resume, so a failure rolls back only that email or that decision.
"""

import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from typing import Any, Optional, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlmodel import Session, select

from app.assistant.embeddings import Embedder
from app.assistant.indexing import embed_email
from app.comms.draft import CommsDrafter, PlainCommsDrafter
from app.comms.routing import should_notify
from app.comms.service import discard_pending_drafts, draft_department_messages
from app.impact.engine import worst_risk
from app.impact.explain import ImpactExplainer, PlainImpactExplainer
from app.impact.service import assess_shipment, utc_today
from app.intake.extract import UpdateExtractor, drop_unsupported_ids
from app.intake.linking import Link, ShipmentRef, link_shipment
from app.intake.pdf import IntakeError, PdfReader, extract_pdf_text
from app.intake.schemas import ExtractedUpdate, IntakeRunResult
from app.models import Attachment, Email, EventType, PurchaseOrder, RiskLevel, Shipment, Update
from app.notifications.decisions import Decision, decide

logger = logging.getLogger(__name__)


class IntakeState(TypedDict, total=False):
    email_id: int
    update: ExtractedUpdate
    link: Optional[Link]
    update_id: int
    decision: Decision
    review: dict[str, Any]  # what the decision did, as plain data: status, applied, conflicts
    impact: dict[str, Any]  # the shipment's new forecast in brief: worst risk_level, products
    superseded: list[int]  # updates whose pending drafts this accept discarded; their reviews get closed
    message_ids: list[int]  # the department drafts waiting for review
    comms: dict[str, Any]  # how the review ended, as given on resume


# The checkpointer thread for an email's run, and so for the update it produced.
def thread_config(email_id: int) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"email:{email_id}"}}


# Whether the email's thread is paused at comms_review.
def awaiting_comms_review(graph, email_id: int) -> bool:
    state = graph.get_state(thread_config(email_id))
    return any(isinstance(i.value, dict) and "comms_review" in i.value for i in state.interrupts)


# Resume each update's paused comms review with `value`, ending its thread; others are skipped.
def close_comms_reviews(graph, session: Session, update_ids: list[int], value: dict[str, Any]) -> None:
    for update_id in update_ids:
        email_id = session.get(Update, update_id).email_id
        if awaiting_comms_review(graph, email_id):
            graph.invoke(Command(resume=value), thread_config(email_id))
            logger.info("comms_review_closed update_id=%s value=%s", update_id, value)


# Stands in for Claude when the graph is only resumed: resuming must never re-read an email.
def _not_reading(*_: Any) -> Any:
    raise RuntimeError("the intake graph was resumed into a node that reads email")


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


# Build the graph around one session, a checkpointer, and the injected Claude-backed readers
# (omitted when the graph is only resumed), impact explainer and comms drafter (plain-code text
# when omitted).
def build_intake_graph(
    session: Session,
    checkpointer: BaseCheckpointSaver,
    extractor: UpdateExtractor = _not_reading,
    pdf_reader: PdfReader = _not_reading,
    explainer: ImpactExplainer = PlainImpactExplainer(),
    today: Callable[[], date] = utc_today,
    drafter: CommsDrafter = PlainCommsDrafter(),
    embedder: Optional[Embedder] = None,
):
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

    # Store the email's vectors for semantic search, when an embedder is configured. Nothing here can
    # fail the email: embed_email swallows Voyage errors and leaves the vectors empty.
    def embed(state: IntakeState) -> IntakeState:
        if embedder is not None:
            embed_email(session, state["email_id"], embedder)
        return {}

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
        row = Update(
            email_id=email.id,
            shipment_id=link.shipment_id,
            event_type=update.event_type or EventType.other,
            summary=(update.summary or email.subject)[:280],
            extracted=update.model_dump(mode="json"),
            confidence=min(max(update.confidence or 0.0, 0.0), 1.0),
        )
        session.add(row)
        email.processed = True
        session.add(email)
        session.flush()  # the id names the update in the pause
        return {"update_id": row.id}

    # Pause until the user decides. LangGraph re-runs this whole node on resume, so nothing before
    # interrupt() may have side effects; the payload is built from state alone.
    def notify_user(state: IntakeState) -> IntakeState:
        update, link = state["update"], state["link"]
        decision = interrupt(
            {
                "update_id": state["update_id"],
                "shipment_id": link.shipment_id,
                "summary": update.summary,
                "confidence": update.confidence,
            }
        )
        return {"decision": decision}

    # Apply the user's decision to the update and its shipment.
    def apply_decision(state: IntakeState) -> IntakeState:
        update = session.get(Update, state["update_id"])
        review = decide(session, update, state["decision"])
        logger.info(
            "update_decided update_id=%s decision=%s applied=%s conflicts=%d",
            update.id, state["decision"], sorted(review.applied), len(review.conflicts),
        )
        return {"review": asdict(review)}

    # Reforecast the shipment's stockout risk from the facts the accept just applied, and discard
    # drafts written from the old forecast.
    def impact(state: IntakeState) -> IntakeState:
        update = session.get(Update, state["update_id"])
        rows = assess_shipment(session, update.shipment_id, explainer=explainer, today=today())
        superseded = discard_pending_drafts(session, update.shipment_id, keep_update_id=update.id)
        return {
            "impact": {"risk_level": worst_risk(r.risk_level for r in rows).value, "products": len(rows)},
            "superseded": superseded,
        }

    # Draft one message per department that must act on the new forecast.
    def comms_draft(state: IntakeState) -> IntakeState:
        rows = draft_department_messages(session, state["update_id"], drafter=drafter)
        return {"message_ids": [r.id for r in rows]}

    # Pause until the drafts are reviewed. No side effects: LangGraph re-runs this node on resume.
    # The payload has no update_id, so it is never mistaken for notify_user's decision pause.
    def comms_review(state: IntakeState) -> IntakeState:
        outcome = interrupt({"comms_review": {"shipment_id": state["link"].shipment_id, "message_ids": state["message_ids"]}})
        return {"comms": outcome}

    graph = StateGraph(IntakeState)
    graph.add_node("intake", intake)
    graph.add_node("embed", embed)
    graph.add_node("link_ids", link_ids)
    graph.add_node("save_update", save_update)
    graph.add_node("notify_user", notify_user)
    graph.add_node("apply_decision", apply_decision)
    graph.add_node("impact", impact)
    graph.add_node("comms_draft", comms_draft)
    graph.add_node("comms_review", comms_review)
    graph.add_edge(START, "intake")
    graph.add_edge("intake", "embed")
    graph.add_edge("embed", "link_ids")
    graph.add_conditional_edges("link_ids", lambda s: "save_update" if s.get("link") else END, ["save_update", END])
    graph.add_edge("save_update", "notify_user")
    graph.add_edge("notify_user", "apply_decision")
    # A rejected update changed nothing on the shipment, so there is nothing to reforecast.
    graph.add_conditional_edges(
        "apply_decision", lambda s: "impact" if s["review"]["status"] == "accepted" else END, ["impact", END]
    )
    # Only medium or high risk asks anyone to act.
    graph.add_conditional_edges(
        "impact", lambda s: "comms_draft" if should_notify(RiskLevel(s["impact"]["risk_level"])) else END, ["comms_draft", END]
    )
    # At-risk products with no suggested action leave nothing to review.
    graph.add_conditional_edges("comms_draft", lambda s: "comms_review" if s["message_ids"] else END, ["comms_review", END])
    graph.add_edge("comms_review", END)
    return graph.compile(checkpointer=checkpointer)


# Process every unprocessed email in one user's inbox, one transaction per email.
def run_intake(
    session: Session,
    user_id: str,
    *,
    extractor: UpdateExtractor,
    pdf_reader: PdfReader,
    checkpointer: BaseCheckpointSaver,
    embedder: Optional[Embedder] = None,
) -> IntakeRunResult:
    graph = build_intake_graph(session, checkpointer, extractor, pdf_reader, embedder=embedder)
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
            # Fresh input restarts the thread, so a run that failed earlier leaves nothing behind.
            final = graph.invoke({"email_id": email.id}, thread_config(email.id))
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
