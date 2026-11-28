"""Reading PDF attachments: pdfplumber first (real, on tiny PDFs), Claude when little text comes out."""

import base64
from types import SimpleNamespace

import pytest

from app.intake.pdf import MIN_TEXT_CHARS, ClaudePdfReader, IntakeError, extract_pdf_text
from app.intake.sample_pdf import make_pdf

INVOICE_LINES = [
    "COMMERCIAL INVOICE  No. CI-55120",
    "Seller: Yantian Cookware Co., Ltd.   Buyer PO: PO-1042",
    "2,000 x DO-5QT-RED Dutch oven 5qt red   USD 18.10   USD 36,200.00",
    "Container MSKU7731026   B/L MAEU123456789",
]


class FakeReader:
    """Stands in for the Claude fallback and records whether it was asked."""

    def __init__(self, text="Scanned text read by the fallback"):
        self.text, self.calls = text, 0

    # Return the canned transcription.
    def __call__(self, pdf: bytes) -> str:
        self.calls += 1
        return self.text


# A PDF with a real text layer is read by pdfplumber; Claude is not asked.
def test_text_pdf_is_read_by_pdfplumber():
    reader = FakeReader()
    result = extract_pdf_text(make_pdf(INVOICE_LINES), reader)
    assert result.method == "pdfplumber"
    assert "MSKU7731026" in result.text and "PO-1042" in result.text
    assert reader.calls == 0


# A page with no text layer (a scan) goes to the Claude fallback.
def test_scanned_pdf_falls_back_to_claude():
    reader = FakeReader()
    result = extract_pdf_text(make_pdf([]), reader)
    assert (result.method, result.text, reader.calls) == ("claude", "Scanned text read by the fallback", 1)


# A PDF with only a little text counts as "little or no text" and also falls back.
def test_short_text_falls_back_to_claude():
    assert len("Page 1") < MIN_TEXT_CHARS
    assert extract_pdf_text(make_pdf(["Page 1"]), FakeReader()).method == "claude"


# Bytes pdfplumber cannot parse are handed to the fallback instead of crashing.
def test_unparseable_pdf_falls_back_to_claude():
    assert extract_pdf_text(b"not a pdf at all", FakeReader()).method == "claude"


# Oversized files are refused before either reader runs.
def test_oversized_pdf_is_refused():
    reader = FakeReader()
    with pytest.raises(IntakeError):
        extract_pdf_text(b"%PDF" + b"0" * (10 * 1024 * 1024 + 1), reader)
    assert reader.calls == 0


# ---------- Claude fallback (client stubbed) ----------


class StubMessages:
    """Records the request and returns a canned response."""

    def __init__(self, response):
        self.response, self.calls = response, []

    # Record the call and return the canned response.
    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


# The fallback sends the PDF as a base64 document block and returns Claude's text.
def test_claude_reader_sends_pdf_document_and_returns_text():
    pdf = make_pdf([])
    response = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="CUSTOMS HOLD notice")])
    client = SimpleNamespace(messages=StubMessages(response))
    assert ClaudePdfReader(client)(pdf) == "CUSTOMS HOLD notice"
    document = client.messages.calls[0]["messages"][0]["content"][0]
    assert document["type"] == "document"
    assert document["source"] == {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(pdf).decode()}


# A refusal from the fallback is an intake error, not empty text.
def test_claude_reader_raises_on_refusal():
    response = SimpleNamespace(stop_reason="refusal", content=[])
    with pytest.raises(IntakeError):
        ClaudePdfReader(SimpleNamespace(messages=StubMessages(response)))(make_pdf([]))
