"""Approved reminder email templates, and the one line Claude may write in them.

A reminder only ever asks for something already agreed: a confirmation, a missing document or a
status update. The ask sentence is fixed text filled in by code, so Claude can never change what is
asked for. Claude writes only the opening greeting, and that line is rejected (and replaced with the
plain greeting) if it carries a number, a currency, a question, a link or more than one line: a
greeting must not commit to money, dates, quantities or terms.
"""

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Protocol

import anthropic
from pydantic import BaseModel, Field

from app.intake.pdf import MODEL
from app.models import EventType

logger = logging.getLogger(__name__)


class TemplateKind(str, Enum):
    confirmation = "confirmation"
    document = "document"
    status_update = "status_update"


# The template for a task, by the event that fulfils it. Events missing here (a customs hold, "other")
# are not routine asks, so tasks waiting on them are never chased automatically.
TEMPLATE_FOR_EVENT: dict[EventType, TemplateKind] = {
    EventType.pickup_confirmed: TemplateKind.confirmation,
    EventType.customs_cleared: TemplateKind.confirmation,
    EventType.delivered: TemplateKind.confirmation,
    EventType.document_received: TemplateKind.document,
    EventType.eta_change: TemplateKind.status_update,
    EventType.vessel_change: TemplateKind.status_update,
}

_ASKS: dict[TemplateKind, str] = {
    TemplateKind.confirmation: "We are still waiting on the {task} for {reference}. Could you please confirm it?",
    TemplateKind.document: "We are still missing the {task} for {reference}. Could you please send it?",
    TemplateKind.status_update: "Could you please send us a status update on the {task} for {reference}?",
}

MAX_OPENING_CHARS = 200


@dataclass(frozen=True)
class ReminderEmail:
    subject: str
    body: str
    ask: str  # the fixed ask sentence, as it appears in the body


# The approved template for a task, or None when it may not be chased automatically.
def template_for(completes_on: Optional[EventType]) -> Optional[TemplateKind]:
    return TEMPLATE_FOR_EVENT.get(completes_on) if completes_on else None


# The greeting used when Claude is unavailable or its line is rejected.
def plain_opening(contact_name: str) -> str:
    return f"Hi {contact_name}, I hope you are well."


# The full reminder: subject, the opening line, the fixed ask, and a fixed sign-off.
def render_reminder(
    kind: TemplateKind,
    *,
    contact_name: str,
    task_description: str,
    po_number: str,
    container_no: Optional[str],
    opening: str,
) -> ReminderEmail:
    reference = f"{po_number} (container {container_no})" if container_no else po_number
    task = task_description[:1].lower() + task_description[1:]
    ask = _ASKS[kind].format(task=task, reference=reference)
    body = "\n\n".join([opening, ask, "Thank you.", f"(Sent automatically by Blindspot for {po_number}.)"])
    return ReminderEmail(subject=f"Reminder: {task_description} for {po_number}", body=body, ask=ask)


class OpeningPolisher(Protocol):
    # The opening greeting for a reminder to this contact; never raises.
    def __call__(self, contact_name: str, kind: TemplateKind) -> str: ...


class PlainOpeningPolisher:
    """OpeningPolisher without Claude: always the plain greeting."""

    # The plain greeting.
    def __call__(self, contact_name: str, kind: TemplateKind) -> str:
        return plain_opening(contact_name)


_REJECT = re.compile(r"\d|[$€£¥₹]|\?|https?://|www\.|\n", re.IGNORECASE)

_SYSTEM = """You write the first line of a short, polite reminder email from an importer to a supplier or logistics partner.
Write ONE friendly greeting sentence addressed to the contact by the name given. Nothing else.
Do not ask for anything, do not mention numbers, dates, prices, quantities, deadlines or terms, and do not apologise.
The rest of the email, including the actual request, is written separately."""


class Opening(BaseModel):
    opening: str = Field(description="One greeting sentence addressed to the contact")


# Why Claude's line cannot be used, or None when it can.
def opening_rejection(line: str) -> Optional[str]:
    if not line:
        return "blank"
    if len(line) > MAX_OPENING_CHARS:
        return "too_long"
    if _REJECT.search(line):
        return "forbidden_content"
    return None


class ClaudeOpeningPolisher:
    """OpeningPolisher backed by Claude, falling back to the plain greeting on any problem."""

    # Keep the client injectable so tests never touch the network.
    def __init__(self, client: Any):
        self._client = client

    # Claude's greeting if it passes the checks; the plain greeting otherwise.
    def __call__(self, contact_name: str, kind: TemplateKind) -> str:
        # Only the name and the kind of ask go to Claude: no PO, dates or amounts it could repeat.
        content = f"Contact name: {contact_name}\nThe reminder is about: {kind.value.replace('_', ' ')}"
        try:
            response = self._client.messages.parse(
                model=MODEL,
                max_tokens=1024,
                output_config={"effort": "low"},
                system=_SYSTEM,
                messages=[{"role": "user", "content": content}],
                output_format=Opening,
            )
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            logger.warning("reminder_opening_api_error error=%s", e)
            return plain_opening(contact_name)
        if response.stop_reason != "end_turn" or response.parsed_output is None:
            logger.warning("reminder_opening_unusable stop_reason=%s", response.stop_reason)
            return plain_opening(contact_name)
        line = response.parsed_output.opening.strip()
        reason = opening_rejection(line)
        if reason:
            logger.warning("reminder_opening_rejected reason=%s", reason)
            return plain_opening(contact_name)
        return line
