"""The assistant's read-only tools: what each returns, and that nothing of another user's ever comes back."""

from contextlib import nullcontext
from datetime import UTC, date, datetime

import pytest

from app.assistant import tools as t
from app.assistant.tools import TOOLS, AssistantContext
from app.models import (
    Attachment,
    EventType,
    POItem,
    Product,
    PurchaseOrder,
    ReviewStatus,
    RiskLevel,
    ShipmentStatus,
    Task,
    TaskStatus,
)
from app.notifications.decisions import accept_update
from tests.test_comms_service import add_assessment
from tests.test_intake_graph import seed_email, seed_shipment
from tests.test_notifications import seed_update


# A user's shipment with an ID set, a status and an ETA.
def shipment_for(db, user_id="user_a", po_number="PO-1042", **fields):
    shipment = seed_shipment(db, po_number=po_number, user_id=user_id)
    for name, value in {"container_no": "MSKU7731026", "status": ShipmentStatus.in_transit, "current_eta": date(2026, 12, 10), **fields}.items():
        setattr(shipment, name, value)
    db.add(shipment)
    db.flush()
    return shipment


# ---------- list_shipments ----------


# Only the user's shipments come back, each with its worst stored risk.
def test_list_shipments_is_scoped_and_shows_worst_risk(db):
    mine = shipment_for(db)
    add_assessment(db, mine, "OVEN", risk=RiskLevel.high)
    add_assessment(db, mine, "PAN", risk=RiskLevel.low)
    shipment_for(db, user_id="user_b", po_number="PO-B", container_no="OTHR0000001")
    result = t.list_shipments(db, "user_a")
    assert result["total"] == 1
    [row] = result["shipments"]
    assert (row["po_number"], row["supplier"], row["status"], row["eta"], row["container_no"], row["risk"]) == (
        "PO-1042", "Yantian Cookware", "in_transit", "2026-12-10", "MSKU7731026", "high",
    )


# "at_risk" means high or medium; a single level matches exactly; unassessed shipments have no risk.
def test_list_shipments_risk_filters(db):
    high = shipment_for(db, po_number="PO-H", container_no="H1")
    medium = shipment_for(db, po_number="PO-M", container_no="M1")
    low = shipment_for(db, po_number="PO-L", container_no="L1")
    shipment_for(db, po_number="PO-U", container_no="U1")
    add_assessment(db, high, "A", risk=RiskLevel.high)
    add_assessment(db, medium, "B", risk=RiskLevel.medium)
    add_assessment(db, low, "C", risk=RiskLevel.low)
    po = lambda r: [s["po_number"] for s in r["shipments"]]  # noqa: E731
    assert po(t.list_shipments(db, "user_a", risk="at_risk")) == ["PO-H", "PO-M"]
    assert po(t.list_shipments(db, "user_a", risk="low")) == ["PO-L"]
    assert t.list_shipments(db, "user_a")["shipments"][3]["risk"] is None


# Status filters exactly; an unknown status or risk is an error the model can act on.
def test_list_shipments_status_filter_and_bad_arguments(db):
    shipment_for(db, po_number="PO-1", container_no="A1")
    shipment_for(db, po_number="PO-2", container_no="A2", status=ShipmentStatus.customs_hold)
    assert [s["po_number"] for s in t.list_shipments(db, "user_a", status="customs_hold")["shipments"]] == ["PO-2"]
    assert "Unknown status 'lost'" in t.list_shipments(db, "user_a", status="lost")["error"]
    assert "Unknown risk 'scary'" in t.list_shipments(db, "user_a", risk="scary")["error"]


# ---------- get_shipment ----------


# Found by PO or container number, whatever the case, with its items and open tasks only.
def test_get_shipment_by_po_or_container(db):
    shipment = shipment_for(db)
    po = db.get(PurchaseOrder, shipment.po_id)
    product = Product(sku="OVEN", name="Dutch oven", stock_on_hand=30, daily_sales_rate=10)
    db.add(product)
    db.flush()
    due = datetime(2026, 12, 5, 17, tzinfo=UTC)
    db.add_all(
        [
            POItem(po_id=po.id, product_id=product.id, quantity=2000),
            Task(shipment_id=shipment.id, description="Pickup confirmation", due_at=due),
            Task(shipment_id=shipment.id, description="Commercial invoice", due_at=due, status=TaskStatus.done),
        ]
    )
    db.flush()
    detail = t.get_shipment(db, "user_a", "po-1042")
    assert detail["shipment_id"] == shipment.id
    assert detail["items"] == [{"sku": "OVEN", "name": "Dutch oven", "quantity": 2000}]
    assert detail["open_tasks"] == [{"description": "Pickup confirmation", "due_at": "2026-12-05T17:00:00+00:00", "status": "waiting"}]
    assert t.get_shipment(db, "user_a", " msku7731026 ")["shipment_id"] == shipment.id


# Another user's PO number is simply not found.
def test_get_shipment_never_finds_another_users(db):
    shipment_for(db, user_id="user_b", po_number="PO-B")
    assert t.get_shipment(db, "user_a", "PO-B") == {"error": "No shipment found for 'PO-B'."}
    assert "error" in t.get_shipment(db, "user_a", "  ")


# ---------- get_timeline ----------


# Accepted events in order, each citing the email's sender and date.
def test_get_timeline_cites_source_emails(db):
    update, shipment = seed_update(db)
    accept_update(db, update)
    db.flush()
    [event] = t.get_timeline(db, "user_a", shipment.id)["events"]
    assert (event["event"], event["description"]) == ("vessel_change", update.summary)
    assert event["source"]["from"] == "ops@harbor-forwarding.example"
    assert event["source"]["date"] == "2026-11-27T09:30:00+00:00"


# A guessed shipment id belonging to someone else is "not found".
def test_get_timeline_rejects_other_users_shipment(db):
    _, theirs = seed_update(db, user_id="user_b", po_number="PO-B")
    assert t.get_timeline(db, "user_a", theirs.id) == {"error": f"No shipment {theirs.id}."}


# ---------- get_impact ----------


# The stored numbers, exactly as saved; nothing is recalculated.
def test_get_impact_returns_stored_numbers(db):
    shipment = shipment_for(db)
    add_assessment(db, shipment, "OVEN")
    result = t.get_impact(db, "user_a", shipment.id)
    assert result["assessed"] is True and result["assessed_at"]
    [product] = result["products"]
    assert product == {
        "product": "Product OVEN",
        "risk": "high",
        "stockout_date": "2026-12-07",
        "available_date": "2026-12-14",
        "gap_days": 7,
        "units_short": 210,
        "explanation": "x",
        "suggested_actions": ["pause_promotion", "enable_preorders"],
    }


# No forecast yet says so; someone else's shipment is not found.
def test_get_impact_unassessed_and_scoped(db):
    mine = shipment_for(db)
    theirs = shipment_for(db, user_id="user_b", po_number="PO-B", container_no="B1")
    add_assessment(db, theirs, "SECRET")
    assert t.get_impact(db, "user_a", mine.id) == {"shipment_id": mine.id, "assessed": False, "products": []}
    assert "error" in t.get_impact(db, "user_a", theirs.id)


# ---------- list_tasks ----------


# The user's tasks, soonest first, with who they wait on; filtered by status; others' never shown.
def test_list_tasks(db):
    mine = shipment_for(db)
    po = db.get(PurchaseOrder, mine.po_id)
    theirs = shipment_for(db, user_id="user_b", po_number="PO-B", container_no="B1")
    db.add_all(
        [
            Task(shipment_id=mine.id, party_id=po.supplier_id, description="Commercial invoice",
                 due_at=datetime(2026, 12, 2, tzinfo=UTC), status=TaskStatus.overdue, reminder_count=1),
            Task(shipment_id=mine.id, description="Booking confirmation", due_at=datetime(2026, 12, 9, tzinfo=UTC)),
            Task(shipment_id=theirs.id, description="Their task", due_at=datetime(2026, 12, 1, tzinfo=UTC)),
        ]
    )
    db.flush()
    result = t.list_tasks(db, "user_a")
    assert [(r["description"], r["waiting_on"], r["reminders_sent"]) for r in result["tasks"]] == [
        ("Commercial invoice", "Yantian Cookware", 1),
        ("Booking confirmation", None, 0),
    ]
    assert [r["description"] for r in t.list_tasks(db, "user_a", status="overdue")["tasks"]] == ["Commercial invoice"]
    assert "Unknown status" in t.list_tasks(db, "user_a", status="late")["error"]


# ---------- list_pending_updates ----------


# Only updates still waiting for review, each with its source email; others' never shown.
def test_list_pending_updates(db):
    pending, shipment = seed_update(db)
    reviewed, _ = seed_update(db, event_type=EventType.eta_change, shipment=shipment)
    reviewed.status = ReviewStatus.accepted
    db.add(reviewed)
    seed_update(db, user_id="user_b", po_number="PO-B")
    db.flush()
    result = t.list_pending_updates(db, "user_a")
    assert result["total"] == 1
    [row] = result["pending_updates"]
    assert (row["update_id"], row["po_number"], row["event"], row["confidence"]) == (pending.id, "PO-1042", "vessel_change", 0.92)
    assert row["source"]["from"] == "ops@harbor-forwarding.example"


# ---------- search_emails ----------


# Matches in subject, body or attachment text, newest first, with sender, date and a snippet.
def test_search_emails_matches_subject_body_and_attachments(db):
    by_subject = seed_email(db, "Nothing here", subject="Customs hold on PO-1042")
    by_body = seed_email(db, "The terminal reports a customs hold on your box.", subject="Update")
    by_pdf = seed_email(db, "See attached.", subject="Docs")
    db.add(Attachment(email_id=by_pdf.id, filename="notice.pdf", extracted_text="CUSTOMS HOLD NOTICE"))
    seed_email(db, "Unrelated", subject="Invoice")
    db.flush()
    found = t.search_emails(db, "user_a", "customs hold")["emails"]
    assert {e["email_id"] for e in found} == {by_subject.id, by_body.id, by_pdf.id}
    body_hit = next(e for e in found if e["email_id"] == by_body.id)
    assert body_hit["from"] == "ops@harbor-forwarding.example" and "customs hold" in body_hit["snippet"]


# Another user's mail is never searched.
def test_search_emails_is_scoped(db):
    seed_email(db, "customs hold for you", user_id="user_b")
    assert t.search_emails(db, "user_a", "customs hold") == {"emails": []}


# "%" and "_" are literal text, not wildcards; queries that are too short or long are refused.
def test_search_emails_escapes_wildcards_and_checks_length(db):
    seed_email(db, "Freight up 50 dollars", subject="a")
    exact = seed_email(db, "Freight up 50% this week", subject="b")
    assert [e["email_id"] for e in t.search_emails(db, "user_a", "50%")["emails"]] == [exact.id]
    assert t.search_emails(db, "user_a", "_") == {"error": "Search for 2 to 100 characters."}
    assert "error" in t.search_emails(db, "user_a", "x" * 101)


# A long body is cut to a snippet around the match.
def test_snippet_is_bounded_around_the_match():
    text = "word " * 200 + "terminal congestion" + " word" * 200
    snippet = t._snippet(text, "terminal congestion")
    assert "terminal congestion" in snippet and snippet.startswith("…") and snippet.endswith("…")
    assert len(snippet) <= t.SNIPPET_CHARS + 2


# ---------- The LangChain tools ----------


# The model never sees a user id: it is not an argument of any tool.
def test_no_tool_takes_a_user_id():
    for tool in TOOLS:
        assert "user_id" not in tool.tool_call_schema.model_json_schema().get("properties", {}), tool.name
        assert "runtime" not in tool.tool_call_schema.model_json_schema().get("properties", {}), tool.name


# A wrapped tool reads the user from the runtime context and uses the context's session.
@pytest.mark.parametrize("user_id, expected", [("user_a", ["PO-1042"]), ("user_b", [])])
def test_tool_uses_the_context_user(db, user_id, expected):
    shipment_for(db)
    context = AssistantContext(user_id=user_id, session_factory=lambda: nullcontext(db))
    tool = next(x for x in TOOLS if x.name == "list_shipments")
    result = tool.func(runtime=type("R", (), {"context": context})(), status=None, risk=None)
    assert [s["po_number"] for s in result["shipments"]] == expected
