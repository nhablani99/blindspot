"""Accepting an update closes the task it fulfils: through accept_update, the direct decision path and the graph."""

from datetime import UTC, datetime

import pytest
from sqlmodel import select

from app.intake.schemas import ExtractedUpdate
from app.models import Alert, AlertKind, EventType, PurchaseOrder, Task, TaskStatus
from app.notifications.decisions import decide
from tests.test_notifications import as_user, seed_update  # noqa: F401  (as_user is a fixture)
from tests.test_review_graph import agent, intake_one  # noqa: F401  (agent is a fixture)

PICKUP_BODY = "Truck booked: pickup confirmed for PO-1042 container MSKU7731026."
PICKUP_UPDATE = ExtractedUpdate(event_type=EventType.pickup_confirmed, po_reference="PO-1042", summary="Pickup confirmed for PO-1042", confidence=0.95)


# A task on the shipment that the given event fulfils.
def add_task(db, shipment, description="Pickup confirmation", completes_on=EventType.pickup_confirmed, status=TaskStatus.overdue) -> Task:
    po = db.get(PurchaseOrder, shipment.po_id)
    task = Task(
        shipment_id=shipment.id,
        party_id=po.supplier_id,
        description=description,
        due_at=datetime(2026, 11, 25, 17, tzinfo=UTC),
        completes_on=completes_on,
        status=status,
    )
    db.add(task)
    db.flush()
    return task


# Accepting a pickup confirmation closes the open pickup task, even an escalated one.
@pytest.mark.parametrize("status", [TaskStatus.waiting, TaskStatus.overdue, TaskStatus.escalated])
def test_accept_closes_the_matching_task(db, status):
    update, shipment = seed_update(db, event_type=EventType.pickup_confirmed, extracted={})
    task = add_task(db, shipment, status=status)
    decide(db, update, "accept")
    db.flush()
    db.refresh(task)
    assert task.status == TaskStatus.done


# An update of another kind, or a rejected one, leaves the task open.
def test_other_events_and_rejections_leave_the_task(db):
    update, shipment = seed_update(db, event_type=EventType.eta_change, extracted={})
    task = add_task(db, shipment)
    decide(db, update, "accept")
    rejected, _ = seed_update(db, event_type=EventType.pickup_confirmed, extracted={}, shipment=shipment)
    decide(db, rejected, "reject")
    db.flush()
    db.refresh(task)
    assert task.status == TaskStatus.overdue


# A task on another shipment is never touched.
def test_tasks_on_other_shipments_stay_open(db):
    update, _ = seed_update(db, event_type=EventType.pickup_confirmed, extracted={})
    _, other = seed_update(db, po_number="PO-2", event_type=EventType.eta_change, extracted={})
    task = add_task(db, other)
    decide(db, update, "accept")
    db.flush()
    db.refresh(task)
    assert task.status == TaskStatus.overdue


# Two open document tasks and one "document received": it cannot say which, so neither closes and the user is told.
def test_ambiguous_update_closes_nothing_and_alerts(db):
    update, shipment = seed_update(db, event_type=EventType.document_received, extracted={})
    invoice = add_task(db, shipment, "Commercial invoice", EventType.document_received)
    packing = add_task(db, shipment, "Packing list", EventType.document_received)
    decide(db, update, "accept")
    db.flush()
    db.refresh(invoice)
    db.refresh(packing)
    assert (invoice.status, packing.status) == (TaskStatus.overdue, TaskStatus.overdue)
    [alert] = db.exec(select(Alert).where(Alert.shipment_id == shipment.id)).all()
    assert (alert.kind, alert.user_id) == (AlertKind.task_ambiguous, "user_a")
    assert "Commercial invoice, Packing list" in alert.text


# The decision route without a paused thread (the direct path) closes the task.
def test_decision_route_direct_path_closes_the_task(as_user, db):  # noqa: F811
    update, shipment = seed_update(db, event_type=EventType.pickup_confirmed, extracted={})
    task = add_task(db, shipment)
    assert as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    db.refresh(task)
    assert task.status == TaskStatus.done


# Accepting through the paused intake graph closes the task too.
def test_decision_through_the_graph_closes_the_task(agent, db):  # noqa: F811
    agent.extractor.by_phrase["pickup confirmed"] = PICKUP_UPDATE
    client = agent.sign_in()
    update, shipment = intake_one(db, client, body=PICKUP_BODY)
    task = add_task(db, shipment)
    db.commit()
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    db.refresh(task)
    assert task.status == TaskStatus.done
