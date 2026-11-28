"""Match an email's IDs to one shipment with plain code: exact IDs first, then the PO reference.

Why the PO digits must match exactly: "PO-1043" scores 91 and "PO 10420" scores 100 against
"PO-1042" in RapidFuzz's partial ratio, yet they are different orders. The fuzzy score only has
to absorb prefixes and punctuation ("P.O.", "#", "Purchase order"); the number itself is not fuzzy.

Anything ambiguous (two shipments matching equally well) links nothing: a person is better than a guess.
"""

import re
from dataclasses import dataclass
from typing import Literal, Optional

from rapidfuzz import fuzz

PO_THRESHOLD = 80
MAX_FUZZY_CONFIDENCE = 0.95  # a fuzzy match never claims the certainty of an exact ID


@dataclass(frozen=True)
class ShipmentRef:
    shipment_id: int
    po_number: str
    container_no: Optional[str] = None
    booking_no: Optional[str] = None
    bl_no: Optional[str] = None


@dataclass(frozen=True)
class Link:
    shipment_id: int
    method: Literal["exact", "fuzzy"]
    confidence: float


# Uppercase letters and digits only, so "msku 773-1026" equals "MSKU7731026".
def normalize_id(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


# The digits of an ID, in order.
def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


# The single shipment whose container, booking or BL number equals one of the email's, or None.
def _exact(shipments: list[ShipmentRef], ids: dict[str, Optional[str]]) -> Optional[int]:
    hits = {
        s.shipment_id
        for field, value in ids.items()
        if value
        for s in shipments
        if getattr(s, field) and normalize_id(getattr(s, field)) == normalize_id(value)
    }
    return hits.pop() if len(hits) == 1 else None


# The single best shipment for a PO reference with identical digits, as (id, score), or None.
def _fuzzy_po(shipments: list[ShipmentRef], po_reference: str) -> Optional[tuple[int, float]]:
    digits = _digits(po_reference)
    if not digits:
        return None
    wanted = normalize_id(po_reference)
    scored = [
        (s.shipment_id, fuzz.partial_ratio(wanted, normalize_id(s.po_number)))
        for s in shipments
        if _digits(s.po_number) == digits
    ]
    scored = [x for x in scored if x[1] >= PO_THRESHOLD]
    if not scored:
        return None
    best = max(score for _, score in scored)
    winners = [x for x in scored if x[1] == best]
    return winners[0] if len(winners) == 1 else None


# Link an email to a shipment: exact container/booking/BL match first, then the PO reference.
def link_shipment(
    shipments: list[ShipmentRef],
    *,
    container_no: Optional[str] = None,
    booking_no: Optional[str] = None,
    bl_no: Optional[str] = None,
    po_reference: Optional[str] = None,
) -> Optional[Link]:
    exact = _exact(shipments, {"container_no": container_no, "booking_no": booking_no, "bl_no": bl_no})
    if exact is not None:
        return Link(exact, "exact", 1.0)
    if po_reference:
        fuzzy = _fuzzy_po(shipments, po_reference)
        if fuzzy:
            return Link(fuzzy[0], "fuzzy", min(fuzzy[1] / 100, MAX_FUZZY_CONFIDENCE))
    return None
