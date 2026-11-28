"""What accepting an update does to its shipment. Only facts the email stated are applied."""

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


# Apply an accepted update's facts to the shipment; existing different IDs are kept and reported.
def apply_update(shipment: Shipment, event_type: EventType, extracted: dict[str, Any]) -> Applied:
    applied = Applied()

    eta = _date(extracted.get("new_eta"))
    if eta and eta != shipment.current_eta:
        shipment.current_eta = eta
        applied.changes["current_eta"] = eta.isoformat()

    vessel = extracted.get("vessel")
    if vessel and vessel != shipment.vessel:
        shipment.vessel = vessel
        applied.changes["vessel"] = vessel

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
    if status and status != shipment.status:
        shipment.status = status
        applied.changes["status"] = status.value

    return applied
