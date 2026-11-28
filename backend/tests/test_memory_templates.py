"""Approved reminder templates, and the greeting Claude may write in them (Claude stubbed)."""

from types import SimpleNamespace

import anthropic
import httpx
import pytest

from app.agents.templates import (
    ClaudeOpeningPolisher,
    Opening,
    TemplateKind,
    opening_rejection,
    plain_opening,
    render_reminder,
    template_for,
)
from app.models import EventType


# Render a pickup reminder with the given opening.
def pickup(opening: str):
    return render_reminder(
        TemplateKind.confirmation,
        contact_name="Sam Ortiz",
        task_description="Pickup confirmation",
        po_number="PO-1042",
        container_no="MSKU7731026",
        opening=opening,
    )


# Routine asks have a template; a customs hold, "other" or no event never get chased automatically.
def test_template_for_event():
    assert template_for(EventType.pickup_confirmed) == TemplateKind.confirmation
    assert template_for(EventType.document_received) == TemplateKind.document
    assert template_for(EventType.eta_change) == TemplateKind.status_update
    assert template_for(EventType.customs_hold) is None
    assert template_for(EventType.other) is None
    assert template_for(None) is None


# The ask is fixed text naming the task, PO and container; the body is opening, ask, sign-off.
def test_render_reminder():
    email = pickup("Hi Sam, hope your week is going well.")
    assert email.subject == "Reminder: Pickup confirmation for PO-1042"
    assert email.ask == "We are still waiting on the pickup confirmation for PO-1042 (container MSKU7731026). Could you please confirm it?"
    assert email.body.split("\n\n") == [
        "Hi Sam, hope your week is going well.",
        email.ask,
        "Thank you.",
        "(Sent automatically by Blindspot for PO-1042.)",
    ]


# Whatever the opening says, the ask is the same sentence, word for word.
def test_opening_never_changes_the_ask():
    assert pickup("Hello!").ask == pickup(plain_opening("Sam Ortiz")).ask
    assert pickup("Hello!").ask in pickup("Hello!").body


# Without a container the reference is just the PO.
def test_render_without_container():
    email = render_reminder(
        TemplateKind.document, contact_name="Li Wei", task_description="Commercial invoice", po_number="PO-7", container_no=None, opening="Hi"
    )
    assert email.ask == "We are still missing the commercial invoice for PO-7. Could you please send it?"


# A greeting carrying a number, money, a question, a link or a second line is rejected.
@pytest.mark.parametrize(
    "line, reason",
    [
        ("Hi Sam, hope you are well.", None),
        ("", "blank"),
        ("Hi Sam, we can pay $200 extra.", "forbidden_content"),
        ("Hi Sam, pickup moved to the 25th.", "forbidden_content"),
        ("Hi Sam, could you move the date?", "forbidden_content"),
        ("Hi Sam, see https://example.com", "forbidden_content"),
        ("Hi Sam,\nAlso, send the invoice", "forbidden_content"),
        ("Hi Sam " + "very " * 60, "too_long"),
    ],
)
def test_opening_rejection(line, reason):
    assert opening_rejection(line) == reason


class FakeMessages:
    """Answers messages.parse with a canned greeting, or raises; records what it was sent."""

    def __init__(self, opening=None, error=None, stop_reason="end_turn"):
        self.opening, self.error, self.stop_reason, self.calls = opening, error, stop_reason, []

    # The canned response.
    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=Opening(opening=self.opening) if self.opening else None)


# A polisher over a fake client.
def polisher(**kwargs) -> tuple[ClaudeOpeningPolisher, FakeMessages]:
    messages = FakeMessages(**kwargs)
    return ClaudeOpeningPolisher(SimpleNamespace(messages=messages)), messages


# A clean greeting from Claude is used; Claude is given only the name and the kind of ask.
def test_claude_greeting_is_used():
    p, messages = polisher(opening="Hi Sam, hope your week is off to a good start.")
    assert p("Sam Ortiz", TemplateKind.confirmation) == "Hi Sam, hope your week is off to a good start."
    [call] = messages.calls
    assert call["messages"][0]["content"] == "Contact name: Sam Ortiz\nThe reminder is about: confirmation"


# A greeting that tries to commit to something falls back to the plain greeting.
def test_claude_greeting_with_a_number_falls_back():
    p, _ = polisher(opening="Hi Sam, we will pay 10% more.")
    assert p("Sam Ortiz", TemplateKind.confirmation) == plain_opening("Sam Ortiz")


# Claude being down, cut off or refusing never blocks a reminder.
@pytest.mark.parametrize(
    "kwargs",
    [
        {"error": anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))},
        {"opening": "Hi Sam", "stop_reason": "max_tokens"},
        {"opening": None},
    ],
)
def test_claude_problems_fall_back(kwargs):
    p, _ = polisher(**kwargs)
    assert p("Sam Ortiz", TemplateKind.confirmation) == plain_opening("Sam Ortiz")
