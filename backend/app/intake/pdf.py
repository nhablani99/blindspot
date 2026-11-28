"""Text out of PDF attachments: pdfplumber first, Claude when little or no text comes out (scans)."""

import base64
import io
import logging
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import anthropic
import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException

logger = logging.getLogger(__name__)

MIN_TEXT_CHARS = 100  # below this the PDF is treated as a scan
MAX_PDF_BYTES = 10 * 1024 * 1024
MODEL = "claude-opus-5-5"


class IntakeError(Exception):
    """An email or attachment the intake agent could not read."""


class PdfReader(Protocol):
    # Return all the text in a PDF; raises IntakeError when it cannot.
    def __call__(self, pdf: bytes) -> str: ...


@dataclass(frozen=True)
class PdfText:
    text: str
    method: Literal["pdfplumber", "claude"]


# Every page's text layer joined; "" when the bytes are not a PDF pdfplumber can parse.
def _pdfplumber_text(pdf: bytes) -> str:
    try:
        with pdfplumber.open(io.BytesIO(pdf)) as doc:
            return "\n".join(page.extract_text() or "" for page in doc.pages).strip()
    except PdfminerException as e:
        logger.info("pdfplumber_unreadable bytes=%d error=%s", len(pdf), e)
        return ""


# Read a PDF with pdfplumber, handing it to the fallback reader when it yields little or no text.
def extract_pdf_text(pdf: bytes, fallback: PdfReader) -> PdfText:
    if len(pdf) > MAX_PDF_BYTES:
        raise IntakeError(f"PDF is {len(pdf)} bytes; the limit is {MAX_PDF_BYTES}")
    text = _pdfplumber_text(pdf)
    if len(text) >= MIN_TEXT_CHARS:
        return PdfText(text, "pdfplumber")
    return PdfText(fallback(pdf).strip(), "claude")


class ClaudePdfReader:
    """PdfReader that asks Claude to transcribe a PDF it can see (works on scans)."""

    # Keep the client injectable so tests never touch the network.
    def __init__(self, client: Any):
        self._client = client

    # Send the PDF as a document block and return Claude's transcription.
    def __call__(self, pdf: bytes) -> str:
        try:
            response = self._client.messages.create(
                model=MODEL,
                max_tokens=16000,
                output_config={"effort": "low"},
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "document",
                                "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(pdf).decode()},
                            },
                            {"type": "text", "text": "Transcribe all the text in this document. Reply with the text only."},
                        ],
                    }
                ],
            )
        except anthropic.APIStatusError as e:
            logger.warning("pdf_fallback_api_error status=%s request_id=%s", e.status_code, e.request_id)
            raise IntakeError("The AI service could not read the PDF") from e
        except anthropic.APIConnectionError as e:
            logger.warning("pdf_fallback_connection_error error=%s", e)
            raise IntakeError("Could not reach the AI service to read the PDF") from e
        if response.stop_reason != "end_turn":
            logger.warning("pdf_fallback_unusable stop_reason=%s", response.stop_reason)
            raise IntakeError(f"PDF reading stopped early ({response.stop_reason})")
        return "".join(block.text for block in response.content if block.type == "text")
