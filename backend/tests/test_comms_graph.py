"""The communications step: a medium/high-risk accept drafts department messages and pauses for their review.

Claude is stubbed (agent.drafter, agent.explainer). Approving and discarding drafts are route tests;
here the review pause is resumed by hand.
"""

from datetime import date

from langgraph.types import Command
from sqlmodel import select

from app.comms.draft import ClaudeCommsDrafter, PlainCommsDrafter
from app.config import settings
from app.intake.graph import build_intake_graph, thread_config
from app.models import Department, MessageSent, Shipment, Update
from app.updates.routes import get_comms_drafter
from tests.test_impact_graph import add_product
from tests.test_intake_graph import ROLLED_BODY, seed_email
from tests.test_notifications import seed_update
from tests.test_review_graph import agent, intake_one, thread_state  # noqa: F401  (agent is a fixture)


# The shipment's department messages, oldest first.
def messages(db, shipment: Shipment) -> list[MessageSent]:
    return db.exec(select(MessageSent).where(MessageSent.shipment_id == shipment.id).order_by(MessageSent.id)).all()


# Accept the update through the API.
def accept(client, update: Update) -> None:
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200


# Medium risk with a suggested action: one draft per department, and the thread waits on their review.
def test_medium_risk_accept_drafts_and_pauses(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    add_product(db, shipment)  # out Nov 23, available Nov 28: medium; the stub suggests enable_preorders
    accept(client, update)

    [draft] = messages(db, shipment)
    assert (draft.department, draft.status, draft.update_id, draft.body) == (Department.store, "draft", update.id, "drafted store")
    assert len(agent.drafter.calls) == 1
    state = thread_state(db, agent.saver, update)
    assert state.next == ("comms_review",)
    [pause] = state.interrupts
    assert pause.value == {"comms_review": {"shipment_id": shipment.id, "message_ids": [draft.id]}}
    assert state.values["message_ids"] == [draft.id]


# The review pause carries no update_id, so the decision route never mistakes it for a pending decision.
def test_review_pause_is_not_a_decision_pause(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    add_product(db, shipment)
    accept(client, update)
    [pause] = thread_state(db, agent.saver, update).interrupts
    assert "update_id" not in pause.value
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 409


# Resuming the review ends the thread without reading, forecasting or drafting again.
def test_resuming_the_review_redoes_nothing(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    add_product(db, shipment)
    accept(client, update)
    [draft] = messages(db, shipment)

    graph = build_intake_graph(db, agent.saver, drafter=agent.drafter)
    final = graph.invoke(Command(resume={"approved": [draft.id], "discarded": []}), thread_config(update.email_id))
    assert final["comms"] == {"approved": [draft.id], "discarded": []}
    assert thread_state(db, agent.saver, update).next == ()
    assert (len(agent.drafter.calls), len(agent.explainer.calls), len(agent.extractor.texts)) == (1, 1, 1)
    assert len(messages(db, shipment)) == 1


# Stock that outlasts the arrival is low or no risk: no drafts, and the thread ends after impact.
def test_low_risk_accept_drafts_nothing(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    product = add_product(db, shipment)
    product.stock_on_hand = 1000
    db.add(product)
    db.commit()
    accept(client, update)
    assert messages(db, shipment) == []
    assert agent.drafter.calls == []
    assert thread_state(db, agent.saver, update).next == ()


# Rejecting changes nothing, so nobody is told anything.
def test_reject_drafts_nothing(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    add_product(db, shipment)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "reject"}).status_code == 200
    assert messages(db, shipment) == []


# An update decided without a paused thread still gets its drafts.
def test_direct_accept_drafts(agent, db):
    update, shipment = seed_update(db)
    add_product(db, shipment)
    shipment.current_eta = date(2026, 11, 24)  # the seeded update carries no ETA; with this one, risk is medium
    db.add(shipment)
    db.commit()
    accept(agent.sign_in(), update)
    [draft] = messages(db, shipment)
    assert (draft.department, draft.update_id, draft.status) == (Department.store, update.id, "draft")


# A newer accept on the same shipment discards the older drafts and closes the older review thread.
def test_newer_accept_supersedes_older_drafts(agent, db):
    client = agent.sign_in()
    first, shipment = intake_one(db, client)
    add_product(db, shipment)
    accept(client, first)
    [old] = messages(db, shipment)

    seed_email(db, ROLLED_BODY + " Confirming the roll.", user_id="user_a")
    db.commit()
    assert client.post("/api/intake/run").json()["linked"] == 1
    second = db.exec(select(Update).where(Update.shipment_id == shipment.id, Update.id != first.id)).one()
    accept(client, second)

    db.expire_all()
    old_now, new = messages(db, shipment)
    assert (old_now.id, old_now.status) == (old.id, "discarded")
    assert (new.update_id, new.status) == (second.id, "draft")
    assert thread_state(db, agent.saver, first).next == ()
    assert thread_state(db, agent.saver, second).next == ("comms_review",)


# With an API key the drafter is Claude; without one, drafting still works from the template.
def test_drafter_dependency_follows_the_api_key(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    assert isinstance(get_comms_drafter(), ClaudeCommsDrafter)
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    assert isinstance(get_comms_drafter(), PlainCommsDrafter)
