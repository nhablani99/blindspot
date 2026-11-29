"""POST /api/po/parse with Claude replaced by a stub extractor."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from app.models import Contact, ContactRole, Product
from app.po.extract import ClaudePOExtractor, ExtractionError
from app.po.routes import get_extractor
from app.po.schemas import ParsedItem, ParsedPO

TEXT = "PO-1042 from Yantian Cookware Co.: 2,000 x DO-5QT-RED Dutch oven, ready Nov 1 2026"


class StubExtractor:
    """Returns a fixed ParsedPO (or raises) and remembers what it was asked."""

    def __init__(self, result=None, error=None):
        self.result, self.error, self.texts = result, error, []

    # Record the text and return the canned result.
    def __call__(self, text, today):
        self.texts.append(text)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def client(db):
    """A signed-in client using the rolled-back test session."""
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_test"
    yield TestClient(app)
    app.dependency_overrides.clear()


# Swap Claude for a stub for one test.
def use_extractor(stub):
    app.dependency_overrides[get_extractor] = lambda: stub
    return stub


# Seed the supplier and product the example PO refers to, owned by `user_id`.
def seed_catalog(db, user_id="user_test"):
    supplier = Contact(
        user_id=user_id, name="Li Wei", email="sales@yantian-cookware.cn", company="Yantian Cookware", role=ContactRole.factory
    )
    product = Product(user_id=user_id, sku="DO-5QT-RED", name="Dutch oven 5qt red")
    db.add_all([supplier, product])
    db.flush()
    return supplier, product


# Without a session token the route refuses before calling Claude.
def test_parse_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    stub = use_extractor(StubExtractor(result=ParsedPO()))
    try:
        response = TestClient(app).post("/api/po/parse", json={"text": TEXT})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 401
    assert stub.texts == []


# A full PO comes back parsed, with its supplier and product matched.
def test_parse_returns_fields_and_matches(client, db):
    supplier, product = seed_catalog(db)
    use_extractor(
        StubExtractor(
            result=ParsedPO(
                po_number="PO-1042",
                supplier_name="Yantian Cookware Co.",
                items=[ParsedItem(sku="DO-5QT-RED", name="Dutch oven", quantity=2000)],
                expected_ready_date=date(2026, 11, 1),
            )
        )
    )
    response = client.post("/api/po/parse", json={"text": TEXT})
    assert response.status_code == 200
    body = response.json()
    assert body["parsed"] == {
        "po_number": "PO-1042",
        "supplier_name": "Yantian Cookware Co.",
        "items": [{"sku": "DO-5QT-RED", "name": "Dutch oven", "quantity": 2000}],
        "expected_ready_date": "2026-11-01",
    }
    assert body["supplier_match"]["contact_id"] == supplier.id
    assert body["product_matches"] == [{"product_id": product.id, "sku": "DO-5QT-RED", "name": "Dutch oven 5qt red"}]


# Fields the message did not state come back as null, never filled in.
def test_parse_keeps_unknown_fields_null(client):
    use_extractor(StubExtractor(result=ParsedPO(supplier_name="Yantian Cookware")))
    body = client.post("/api/po/parse", json={"text": "order from Yantian Cookware"}).json()
    assert body["parsed"] == {
        "po_number": None,
        "supplier_name": "Yantian Cookware",
        "items": [],
        "expected_ready_date": None,
    }


# A PO number Claude produced but the user never typed is dropped.
def test_parse_drops_po_number_not_in_message(client):
    use_extractor(StubExtractor(result=ParsedPO(po_number="PO-7777", supplier_name="Yantian Cookware")))
    body = client.post("/api/po/parse", json={"text": "order from Yantian Cookware"}).json()
    assert body["parsed"]["po_number"] is None


# An unknown supplier and product come back unmatched.
def test_parse_reports_no_match_for_unknown_supplier_and_product(client, db):
    seed_catalog(db)
    use_extractor(
        StubExtractor(
            result=ParsedPO(supplier_name="Ningbo Glassworks", items=[ParsedItem(sku="GL-12", name="Glass jar", quantity=50)])
        )
    )
    body = client.post("/api/po/parse", json={"text": "Ningbo Glassworks 50 x GL-12 glass jar"}).json()
    assert body["supplier_match"] is None
    assert body["product_matches"] == [None]


# Another user's supplier and product are never matched, so their names never reach this user's card.
def test_parse_never_matches_another_users_catalog(client, db):
    seed_catalog(db, user_id="someone_else")
    use_extractor(
        StubExtractor(
            result=ParsedPO(
                supplier_name="Yantian Cookware Co.", items=[ParsedItem(sku="DO-5QT-RED", name="Dutch oven", quantity=2000)]
            )
        )
    )
    body = client.post("/api/po/parse", json={"text": TEXT}).json()
    assert body["supplier_match"] is None
    assert body["product_matches"] == [None]


# A blank message is rejected without calling Claude.
def test_parse_blank_text_returns_422(client):
    stub = use_extractor(StubExtractor(result=ParsedPO()))
    response = client.post("/api/po/parse", json={"text": "   "})
    assert response.status_code == 422
    assert stub.texts == []


# With no Anthropic key the route says so (503) instead of crashing inside the SDK (500).
def test_parse_without_anthropic_key_returns_503(client, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    response = client.post("/api/po/parse", json={"text": TEXT})
    assert response.status_code == 503
    assert response.json()["detail"] == "Reading POs is not configured on the server"


# With a key configured the real Claude-backed extractor is used (built, not called).
def test_extractor_dependency_uses_claude_when_key_is_set(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-test-placeholder")
    assert isinstance(get_extractor(), ClaudePOExtractor)


# When Claude fails, the client gets a 502 it can show, not a 500.
def test_parse_extraction_failure_returns_502(client):
    use_extractor(StubExtractor(error=ExtractionError("Could not reach the AI service")))
    response = client.post("/api/po/parse", json={"text": TEXT})
    assert response.status_code == 502
    assert response.json()["detail"] == "Could not reach the AI service"
