"""What accepting an update does to its shipment. Only facts the email stated are applied.

An update is authoritative when it announces a change (rolled vessel, new ETA, customs, delivery)
and its email is newer than the last change already accepted for the shipment. Only an
authoritative update may overwrite the ETA, vessel or status. Anything else (an invoice that
merely mentions the original vessel, or an old change accepted late) can only fill blanks, and a
clash is reported instead of applied, so accepting never moves a shipment backwards.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from app.models import EventType, Shipment, ShipmentStatus

# Status changes only when the email states one outright; a rolled vessel or new ETA says nothing
# about where the box is now, so those leave the status alone.
_STATUS_FOR_EVENT = {
    EventType.customs_hold: ShipmentStatus.customs_hold,
    EventType.customs_cleared: ShipmentStatus.cleared,
    EventType.delivered: ShipmentStatus.delivered,
}

_IDS = ("container_no", "booking_no", "bl_no")

# Events that announce a change to where the cargo is or when it arrives.
CHANGE_EVENTS = frozenset(
    {EventType.vessel_change, EventType.eta_change, EventType.customs_hold, EventType.customs_cleared, EventType.delivered}
)


@dataclass
class Applied:
    changes: dict[str, str] = field(default_factory=dict)  # field -> new value, as shown to the user
    conflicts: list[dict[str, str]] = field(default_factory=list)  # {field, kept, ignored}


# An ISO date from the extracted JSON, or None when absent or malformed.
def _date(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


# Set a field the shipment lacks, overwrite it when allowed, or record the clash.
def _set(shipment: Shipment, name: str, value: Any, shown: str, *, may_overwrite: bool, applied: Applied) -> None:
    current = getattr(shipment, name)
    if value is None or value == current:
        return
    if current is not None and not may_overwrite:
        kept = current.isoformat() if isinstance(current, date) else str(current)
        applied.conflicts.append({"field": name, "kept": kept, "ignored": shown})
        return
    setattr(shipment, name, value)
    applied.changes[name] = shown


# Apply an accepted update's facts to the shipment. Only an authoritative update (see module doc)
# may overwrite ETA, vessel or status; IDs are never overwritten.
def apply_update(shipment: Shipment, event_type: EventType, extracted: dict[str, Any], *, authoritative: bool) -> Applied:
    applied = Applied()

    eta = _date(extracted.get("new_eta"))
    _set(shipment, "current_eta", eta, eta.isoformat() if eta else "", may_overwrite=authoritative, applied=applied)

    vessel = extracted.get("vessel") or None
    _set(shipment, "vessel", vessel, vessel or "", may_overwrite=authoritative, applied=applied)

    for name in _IDS:
        value = extracted.get(name)
        current = getattr(shipment, name)
        if not value or value == current:
            continue
        if current:
            # IDs drive email linking; a second, different value is a question for a person, not an overwrite.
            applied.conflicts.append({"field": name, "kept": current, "ignored": value})
        else:
            setattr(shipment, name, value)
            applied.changes[name] = value

    status = _STATUS_FOR_EVENT.get(event_type)
    if status and authoritative and status != shipment.status:
        shipment.status = status
        applied.changes["status"] = status.value

    return applied
