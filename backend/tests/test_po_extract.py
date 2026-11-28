"""Extracting a PO from chat text: the Claude call (stubbed) and the guard against invented IDs."""

from datetime import date
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.po.extract import ClaudePOExtractor, ExtractionError, drop_unsupported_ids
from app.po.schemas import ParsedItem, ParsedPO

TEXT = "PO-1042 from Yantian Cookware: 2,000 x DO-5QT-RED Dutch oven, ready Nov 1"


# ---------- Guard: IDs must appear in what the user wrote ----------


# IDs that appear in the text are kept.
def test_guard_keeps_ids_found_in_text():
    parsed = ParsedPO(po_number="PO-1042", items=[ParsedItem(sku="DO-5QT-RED", name="Dutch oven", quantity=2000)])
    assert drop_unsupported_ids(parsed, TEXT) == parsed


# A PO number the user never wrote is dropped to None.
def test_guard_drops_invented_po_number():
    parsed = ParsedPO(po_number="PO-9999")
    assert drop_unsupported_ids(parsed, TEXT).po_number is None


# An invented SKU is dropped, the rest of the item is kept.
def test_guard_drops_invented_sku_but_keeps_item():
    parsed = ParsedPO(items=[ParsedItem(sku="DO-5QT-BLU", name="Dutch oven", quantity=2000)])
    item = drop_unsupported_ids(parsed, TEXT).items[0]
    assert (item.sku, item.name, item.quantity) == (None, "Dutch oven", 2000)


# Case and separators may differ between the text and the extracted ID.
def test_guard_tolerates_case_and_separators():
    parsed = ParsedPO(po_number="PO1042", items=[ParsedItem(sku="do 5qt red")])
    result = drop_unsupported_ids(parsed, TEXT)
    assert (result.po_number, result.items[0].sku) == ("PO1042", "do 5qt red")


# ---------- Claude call (client stubbed; no network) ----------


class StubMessages:
    """Stands in for client.messages; returns a canned response or raises."""

    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    # Record the call and return the canned response.
    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


# A client whose messages.parse behaves as given.
def stub_client(**kwargs):
    return SimpleNamespace(messages=StubMessages(**kwargs))


# A successful parse returns Claude's structured output.
def test_extractor_returns_parsed_output():
    parsed = ParsedPO(po_number="PO-1042", supplier_name="Yantian Cookware")
    client = stub_client(response=SimpleNamespace(stop_reason="end_turn", parsed_output=parsed))
    assert ClaudePOExtractor(client)(TEXT, today=date(2026, 11, 27)) == parsed


# The prompt carries today's date so "ready in two weeks" resolves to a real date.
def test_extractor_tells_claude_todays_date():
    client = stub_client(response=SimpleNamespace(stop_reason="end_turn", parsed_output=ParsedPO()))
    ClaudePOExtractor(client)(TEXT, today=date(2026, 11, 27))
    call = client.messages.calls[0]
    assert "2026-11-27" in call["system"]
    assert call["output_format"] is ParsedPO


# A refusal is an extraction failure, not an empty PO.
def test_extractor_raises_on_refusal():
    client = stub_client(response=SimpleNamespace(stop_reason="refusal", parsed_output=None))
    with pytest.raises(ExtractionError):
        ClaudePOExtractor(client)(TEXT, today=date(2026, 11, 27))


# A truncated response is an extraction failure.
def test_extractor_raises_when_output_truncated():
    client = stub_client(response=SimpleNamespace(stop_reason="max_tokens", parsed_output=None))
    with pytest.raises(ExtractionError):
        ClaudePOExtractor(client)(TEXT, today=date(2026, 11, 27))


# Network or API errors surface as extraction failures.
def test_extractor_raises_on_api_error():
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    client = stub_client(error=anthropic.APIConnectionError(request=request))
    with pytest.raises(ExtractionError):
        ClaudePOExtractor(client)(TEXT, today=date(2026, 11, 27))
