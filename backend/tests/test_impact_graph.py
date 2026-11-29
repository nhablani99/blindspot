"""The impact node: accepting an update reassesses its shipment's stockout risk, by graph or direct (Claude stubbed)."""

from datetime import date

import pytest
from sqlmodel import select

from app.config import settings
from app.impact.explain import ClaudeImpactExplainer, PlainImpactExplainer
from app.models import ImpactAssessment, POItem, Product, PurchaseOrder, RiskLevel, Shipment
from app.updates.routes import get_impact_explainer
from tests.test_notifications import seed_update
from tests.test_review_graph import agent, intake_one, thread_state  # noqa: F401  (agent is a fixture)


# A product on the shipment's PO: 30 units at 10/day, out Nov 23 when today is Nov 20.
def add_product(db, shipment: Shipment, sku="OVEN") -> Product:
    product = Product(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, sku=sku, name="Dutch oven 5qt red", stock_on_hand=30, daily_sales_rate=10)
    db.add(product)
    db.flush()
    db.add(POItem(po_id=shipment.po_id, product_id=product.id, quantity=400))
    db.flush()
    db.commit()
    return product


# The shipment's stored assessments.
def assessments(db, shipment: Shipment) -> list[ImpactAssessment]:
    return db.exec(select(ImpactAssessment).where(ImpactAssessment.shipment_id == shipment.id)).all()


# Accepting through the graph runs the impact node on the shipment's new ETA (Nov 24, available Nov 28).
def test_accept_through_the_graph_assesses_the_shipment(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    product = add_product(db, shipment)

    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200

    [row] = assessments(db, shipment)
    assert (row.product_id, row.risk_level, row.stockout_date, row.available_date, row.gap_days, row.units_short) == (
        product.id, RiskLevel.medium, date(2026, 11, 23), date(2026, 11, 28), 5, 50,
    )
    assert row.explanation == f"explained {product.id}"
    assert len(agent.explainer.calls) == 1
    state = thread_state(db, agent.saver, update)
    # Medium risk goes on to the communications step, which waits for the drafts' review.
    assert state.next == ("comms_review",)
    assert state.values["impact"] == {"risk_level": "medium", "products": 1}


# Rejecting changes nothing on the shipment, so no forecast is made.
def test_reject_through_the_graph_does_not_assess(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    add_product(db, shipment)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "reject"}).status_code == 200
    assert assessments(db, shipment) == []
    assert agent.explainer.calls == []
    assert "impact" not in thread_state(db, agent.saver, update).values


# An update with no paused thread is decided directly, and accepting it still assesses the shipment.
@pytest.mark.parametrize(("decision", "rows"), [("accept", 1), ("reject", 0)])
def test_direct_decision_assesses_only_on_accept(agent, db, decision, rows):
    update, shipment = seed_update(db)
    add_product(db, shipment)
    assert agent.sign_in().post(f"/api/updates/{update.id}/decision", json={"decision": decision}).status_code == 200
    assert len(assessments(db, shipment)) == rows
    assert len(agent.explainer.calls) == rows


# A shipment with no products yet is accepted as before and stores no forecast.
def test_accept_without_products_stores_nothing(agent, db):
    client = agent.sign_in()
    update, shipment = intake_one(db, client)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    assert assessments(db, shipment) == []
    assert thread_state(db, agent.saver, update).values["impact"] == {"risk_level": "none", "products": 0}


# With an API key the explainer is Claude; without one, accepting still works with plain-code text.
def test_explainer_dependency_follows_the_api_key(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    assert isinstance(get_impact_explainer(), ClaudeImpactExplainer)
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    assert isinstance(get_impact_explainer(), PlainImpactExplainer)
