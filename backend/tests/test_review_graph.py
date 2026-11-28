"""Review as a paused graph: intake ends at notify_user, and a decision resumes it (Claude stubbed).

Accept and reject go through POST /api/updates/{id}/decision, which resumes the update's thread with
Command(resume=...). These tests use an in-memory checkpointer with the production serializer; the
Postgres checkpointer itself is covered by test_postgres_checkpointer_survives_a_restart.
"""

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy.engine import make_url
from sqlmodel import select

from app.auth import require_user
from app.checkpoint import checkpoint_serde, get_checkpointer, open_postgres_saver
from app.db import get_session
from app.intake.graph import build_intake_graph, run_intake, thread_config
from app.intake.routes import get_pdf_reader, get_update_extractor
from app.intake.schemas import ExtractedUpdate
from app.main import app
from app.models import EventType, ReviewStatus, Shipment, ShipmentStatus, TimelineEvent, Update
from app.updates.routes import get_comms_drafter, get_impact_explainer, get_today
from tests.conftest import TEST_DATABASE_URL
from tests.test_comms_service import StubDrafter
from tests.test_impact_service import StubExplainer
from tests.test_intake_graph import ROLLED_BODY, ROLLED_UPDATE, FakePdfReader, StubExtractor, seed_email, seed_shipment
from tests.test_notifications import seed_update

CLEARED_BODY = "Customs released the entry for PO-1042 this morning."
CLEARED_UPDATE = ExtractedUpdate(
    event_type=EventType.customs_cleared,
    po_reference="PO-1042",
    summary="PO-1042 cleared customs",
    confidence=0.95,
)


@pytest.fixture
def agent(db):
    """The API on the rolled-back session, with Claude stubbed and an in-memory checkpointer."""
    saver = InMemorySaver(serde=checkpoint_serde())
    extractor = StubExtractor({"rolled": ROLLED_UPDATE, "Customs released": CLEARED_UPDATE})
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_checkpointer] = lambda: saver
    app.dependency_overrides[get_update_extractor] = lambda: extractor
    app.dependency_overrides[get_pdf_reader] = lambda: FakePdfReader()
    explainer = StubExplainer()
    app.dependency_overrides[get_impact_explainer] = lambda: explainer
    app.dependency_overrides[get_today] = lambda: date(2026, 11, 20)  # before the stubbed ETA of Nov 24
    drafter = StubDrafter()  # never the real Claude, even when .env holds a key
    app.dependency_overrides[get_comms_drafter] = lambda: drafter

    # Switch the signed-in user for subsequent requests.
    def sign_in(user_id: str = "user_a") -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    yield SimpleNamespace(saver=saver, extractor=extractor, explainer=explainer, drafter=drafter, sign_in=sign_in)
    app.dependency_overrides.clear()


# Seed a shipment and an email, run intake through the API, and return the pending update it left.
def intake_one(db, client, body=ROLLED_BODY, user_id="user_a") -> tuple[Update, Shipment]:
    shipment = seed_shipment(db, user_id=user_id)
    seed_email(db, body, user_id=user_id)
    db.commit()
    assert client.post("/api/intake/run").json()["linked"] == 1
    update = db.exec(select(Update).where(Update.shipment_id == shipment.id)).one()
    return update, shipment


# The graph's view of the update's thread.
def thread_state(db, saver, update: Update):
    return build_intake_graph(db, saver).get_state(thread_config(update.email_id))


# ---------- Pausing ----------


# Intake stops at notify_user and hands the reviewer the update's summary and confidence.
def test_intake_pauses_at_notify_user_with_the_summary(agent, db):
    update, shipment = intake_one(db, agent.sign_in())
    state = thread_state(db, agent.saver, update)
    assert state.next == ("notify_user",)
    [pause] = state.interrupts
    assert pause.value == {
        "update_id": update.id,
        "shipment_id": shipment.id,
        "summary": "Container rolled to MSC Aurora; new ETA Nov 24",
        "confidence": 0.92,
    }
    assert update.status == ReviewStatus.pending


# An email that matches no shipment ends without a pause.
def test_unlinked_email_does_not_pause(agent, db):
    seed_email(db, "Exclusive offer on shipping labels", folder="spam")
    db.commit()
    assert agent.sign_in().post("/api/intake/run").json()["unlinked"] == 1
    states = _all_states(db, agent.saver)
    assert len(states) == 1 and states[0].interrupts == () and states[0].next == ()


# Every thread the checkpointer holds, as graph states.
def _all_states(db, saver):
    graph = build_intake_graph(db, saver)
    thread_ids = {c.config["configurable"]["thread_id"] for c in saver.list(None)}
    return [graph.get_state({"configurable": {"thread_id": t}}) for t in thread_ids]


# ---------- Accept ----------


# Accept resumes the thread: the shipment takes the new ETA and vessel, one timeline event is added,
# the update is closed, the thread finishes, and Claude is not asked again.
def test_accept_resumes_the_graph_and_applies_the_update(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    response = client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted"
    assert body["applied"] == {"current_eta": "2026-11-24", "vessel": "MSC Aurora", "container_no": "MSKU7731026"}

    db.refresh(shipment)
    assert (shipment.current_eta, shipment.vessel) == (date(2026, 11, 24), "MSC Aurora")
    events = db.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == shipment.id)).all()
    assert [(e.update_id, e.event_type, e.description) for e in events] == [
        (update.id, EventType.vessel_change, update.summary)
    ]
    db.refresh(update)
    assert update.status == ReviewStatus.accepted and update.reviewed_at is not None

    state = thread_state(db, agent.saver, update)
    assert state.next == () and state.interrupts == ()
    assert len(agent.extractor.texts) == 1  # resuming never re-reads the email


# Accepting an explicit status change moves the shipment's status.
def test_accept_updates_the_status_for_a_customs_clearance(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client, body=CLEARED_BODY)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    db.refresh(shipment)
    assert shipment.status == ShipmentStatus.cleared


# ---------- Reject ----------


# Reject resumes the thread and closes the update; the shipment and timeline stay as they were.
def test_reject_resumes_the_graph_and_leaves_the_shipment_alone(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    response = client.post(f"/api/updates/{update.id}/decision", json={"decision": "reject"})

    assert response.status_code == 200
    assert response.json() == {"id": update.id, "status": "rejected", "applied": {}, "conflicts": []}
    db.refresh(shipment)
    assert (shipment.current_eta, shipment.vessel, shipment.container_no, shipment.status) == (
        None, None, None, ShipmentStatus.booked,
    )
    assert db.exec(select(TimelineEvent)).all() == []
    db.refresh(update)
    assert update.status == ReviewStatus.rejected and update.reviewed_at is not None
    assert thread_state(db, agent.saver, update).next == ()


# ---------- Guards ----------


# A second decision on the same update is a 409 and changes nothing.
@pytest.mark.parametrize("second", ["accept", "reject"])
def test_second_decision_returns_409(agent, db, second):
    client = agent.sign_in()
    update, _ = intake_one(db, client)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "reject"}).status_code == 200
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": second}).status_code == 409
    db.refresh(update)
    assert update.status == ReviewStatus.rejected


# Another user cannot decide someone else's update; their thread stays paused.
def test_deciding_someone_elses_update_returns_404(agent, db):
    update, _ = intake_one(db, agent.sign_in("user_b"), user_id="user_b")
    response = agent.sign_in("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"})
    assert response.status_code == 404
    assert agent.sign_in("user_a").post("/api/updates/999999/decision", json={"decision": "accept"}).status_code == 404
    assert thread_state(db, agent.saver, update).next == ("notify_user",)


# Only "accept" and "reject" are decisions.
def test_unknown_decision_is_rejected_with_422(agent, db):
    client = agent.sign_in()
    update, _ = intake_one(db, client)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "maybe"}).status_code == 422


# An update with no paused thread (made before review moved into the graph, or whose thread
# finished while its database commit failed) is still decided, with the same rules.
@pytest.mark.parametrize(("decision", "status"), [("accept", ReviewStatus.accepted), ("reject", ReviewStatus.rejected)])
def test_update_without_a_paused_thread_is_still_decided(agent, db, decision, status):
    update, shipment = seed_update(db)
    response = agent.sign_in().post(f"/api/updates/{update.id}/decision", json={"decision": decision})
    assert response.status_code == 200 and response.json()["status"] == decision + "ed"
    db.refresh(update)
    assert update.status == status
    events = db.exec(select(TimelineEvent).where(TimelineEvent.update_id == update.id)).all()
    assert len(events) == (1 if decision == "accept" else 0)


# ---------- Postgres checkpointer ----------


CONNINFO = make_url(TEST_DATABASE_URL).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture
def checkpoint_tables(engine):
    """The checkpointer's tables in the test database, created before the test's transaction opens:
    setup() builds indexes CONCURRENTLY, which would wait on that transaction forever."""
    open_postgres_saver(CONNINFO).close()


# A pause written by one PostgresSaver is resumed by a fresh one, as after a deploy restarts the API.
def test_postgres_checkpointer_survives_a_restart(checkpoint_tables, db):
    conninfo = CONNINFO
    seed_shipment(db)
    email = seed_email(db, ROLLED_BODY)
    db.commit()
    thread = thread_config(email.id)

    first = open_postgres_saver(conninfo)
    try:
        first.saver.delete_thread(thread["configurable"]["thread_id"])  # left over from an earlier run
        run_intake(db, "user_a", extractor=StubExtractor({"rolled": ROLLED_UPDATE}), pdf_reader=FakePdfReader(), checkpointer=first.saver)
        db.commit()
    finally:
        first.close()

    second = open_postgres_saver(conninfo)
    try:
        graph = build_intake_graph(db, second.saver)
        [pause] = graph.get_state(thread).interrupts
        update = db.get(Update, pause.value["update_id"])
        final = graph.invoke(Command(resume="accept"), thread)
        assert final["review"]["status"] == "accepted"
        db.commit()  # as the decision route does after resuming
        db.refresh(update)
        assert update.status == ReviewStatus.accepted
        assert graph.get_state(thread).next == ()
        second.saver.delete_thread(thread["configurable"]["thread_id"])
    finally:
        second.close()
