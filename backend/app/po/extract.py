"""Turn a chat message into a ParsedPO with Claude, then strip any ID Claude could not have read."""

import logging
import re
from datetime import date
from typing import Any, Protocol

import anthropic

from app.po.schemas import ParsedPO

logger = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"

_SYSTEM = """You extract purchase order details from a message an importer typed into a chat.

Rules:
- Copy the PO number and SKUs exactly as written.
- Leave a field null when the message does not state it. Never infer, invent or fill in a
  plausible value: a missing PO number is null, not a made-up one.
- Quantities are unit counts as integers ("2,000" is 2000, "2k" is 2000).
- Dates are ISO dates. Today is {today}; resolve relative dates ("in two weeks",
  "next Friday") from today. A date with no year is the next such date after today.
- If the message describes no purchase order at all, return every field null and no items."""


class ExtractionError(Exception):
    """Claude could not produce a usable ParsedPO (refusal, truncation, API failure)."""


class POExtractor(Protocol):
    # Extract a ParsedPO from chat text; raises ExtractionError on failure.
    def __call__(self, text: str, today: date) -> ParsedPO: ...


class ClaudePOExtractor:
    """POExtractor backed by Claude structured outputs."""

    # Keep the client injectable so tests never touch the network.
    def __init__(self, client: Any):
        self._client = client

    # Ask Claude for a ParsedPO matching the schema and validate the outcome.
    def __call__(self, text: str, today: date) -> ParsedPO:
        try:
            response = self._client.messages.parse(
                model=MODEL,
                max_tokens=16000,
                # Low effort: a short extraction gains little from deeper thinking.
                output_config={"effort": "low"},
                system=_SYSTEM.format(today=today.isoformat()),
                messages=[{"role": "user", "content": text}],
                output_format=ParsedPO,
            )
        except anthropic.APIStatusError as e:
            logger.warning("po_extract_api_error status=%s request_id=%s", e.status_code, e.request_id)
            raise ExtractionError("The AI service returned an error") from e
        except anthropic.APIConnectionError as e:
            logger.warning("po_extract_connection_error error=%s", e)
            raise ExtractionError("Could not reach the AI service") from e

        if response.stop_reason != "end_turn" or response.parsed_output is None:
            logger.warning("po_extract_unusable stop_reason=%s", response.stop_reason)
            raise ExtractionError(f"Extraction stopped early ({response.stop_reason})")
        return response.parsed_output


# Uppercase and keep only letters and digits, so "po 1042" and "PO-1042" compare equal.
def _squash(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


# Null out a PO number or SKU that does not appear in the user's text.
def drop_unsupported_ids(parsed: ParsedPO, text: str) -> ParsedPO:
    """IDs drive linking emails to shipments, so a plausible-looking invented one is worse
    than none. Names and quantities are not checked: they are often paraphrased."""
    haystack = _squash(text)

    # True when the ID's letters and digits occur in the text.
    def seen(value: str | None) -> bool:
        return bool(value) and _squash(value) in haystack

    items = [i.model_copy(update={"sku": i.sku if seen(i.sku) else None}) for i in parsed.items]
    return parsed.model_copy(
        update={"po_number": parsed.po_number if seen(parsed.po_number) else None, "items": items}
    )
