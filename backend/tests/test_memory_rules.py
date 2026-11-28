"""The reminder rules (app/agents/memory.py evaluate_reminder): pure, one rule at a time."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.agents.memory import (
    AUTO_FOLLOWUP_OFF,
    NO_PARTY,
    NO_TEMPLATE,
    PARTY_NOT_ON_SHIPMENT,
    UNANSWERED,
    Escalate,
    ReminderFacts,
    Send,
    Wait,
    evaluate_reminder,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

# Every rule holds: never reminded, a linked contact, an approved template, automation on.
OK = ReminderFacts(
    auto_followup=True,
    party_id=7,
    party_on_shipment=True,
    has_template=True,
    reminder_count=0,
    last_contacted_at=None,
)


# All rules holding sends the reminder.
def test_all_rules_hold_sends():
    assert evaluate_reminder(OK, NOW) == Send()


# Each eligibility rule failing on its own escalates, naming that rule.
@pytest.mark.parametrize(
    "change, reason",
    [
        ({"auto_followup": False}, AUTO_FOLLOWUP_OFF),
        ({"party_id": None, "party_on_shipment": False}, NO_PARTY),
        ({"party_on_shipment": False}, PARTY_NOT_ON_SHIPMENT),
        ({"has_template": False}, NO_TEMPLATE),
    ],
)
def test_each_failing_rule_escalates(change, reason):
    assert evaluate_reminder(replace(OK, **change), NOW) == Escalate((reason,))


# A reminder less than 24 hours ago waits (it does not escalate), until the day is up.
def test_reminded_within_24h_waits():
    last = NOW - timedelta(hours=23, minutes=59)
    assert evaluate_reminder(replace(OK, reminder_count=1, last_contacted_at=last), NOW) == Wait(last + timedelta(hours=24))


# Exactly 24 hours after the last reminder, the next one may go.
def test_exactly_24h_later_sends():
    facts = replace(OK, reminder_count=1, last_contacted_at=NOW - timedelta(hours=24))
    assert evaluate_reminder(facts, NOW) == Send()


# Two reminders sent and a day passed: the third still goes.
def test_third_reminder_still_sends():
    facts = replace(OK, reminder_count=2, last_contacted_at=NOW - timedelta(days=1))
    assert evaluate_reminder(facts, NOW) == Send()


# Three reminders unanswered for a full day after the last: escalate instead of a 4th.
def test_three_unanswered_escalates():
    facts = replace(OK, reminder_count=3, last_contacted_at=NOW - timedelta(hours=25))
    assert evaluate_reminder(facts, NOW) == Escalate((UNANSWERED,))


# Right after the 3rd reminder, the contact still gets their day to answer.
def test_third_reminder_gets_a_day_to_answer():
    last = NOW - timedelta(hours=2)
    facts = replace(OK, reminder_count=3, last_contacted_at=last)
    assert evaluate_reminder(facts, NOW) == Wait(last + timedelta(hours=24))


# A rule only the user can fix escalates even inside the 24-hour window.
def test_failing_rule_escalates_even_when_recently_reminded():
    facts = replace(OK, has_template=False, reminder_count=1, last_contacted_at=NOW - timedelta(hours=1))
    assert evaluate_reminder(facts, NOW) == Escalate((NO_TEMPLATE,))


# Several failing rules are all named, so the alert can say everything that is wrong.
def test_every_failing_rule_is_named():
    facts = replace(OK, auto_followup=False, party_id=None, party_on_shipment=False, has_template=False)
    assert evaluate_reminder(facts, NOW) == Escalate((AUTO_FOLLOWUP_OFF, NO_PARTY, NO_TEMPLATE))
