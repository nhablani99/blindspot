"""Linking an email's IDs to a shipment with plain code (no database, no AI)."""

from app.intake.linking import Link, ShipmentRef, link_shipment


# A shipment as the linker sees it.
def ref(shipment_id, po_number, container_no=None, booking_no=None, bl_no=None):
    return ShipmentRef(shipment_id, po_number, container_no, booking_no, bl_no)


SHIPMENTS = [
    ref(1, "PO-1042", container_no="MSKU7731026", booking_no="BKG-88231", bl_no="MAEU123456789"),
    ref(2, "PO-1043"),
    ref(3, "po-1110"),
]


# ---------- Exact IDs ----------


# A container number matches exactly, ignoring case and spaces.
def test_container_number_links_exactly():
    assert link_shipment(SHIPMENTS, container_no="msku 773 1026") == Link(1, "exact", 1.0)


# Booking and BL numbers also link exactly.
def test_booking_and_bl_numbers_link_exactly():
    assert link_shipment(SHIPMENTS, booking_no="BKG 88231") == Link(1, "exact", 1.0)
    assert link_shipment(SHIPMENTS, bl_no="maeu123456789") == Link(1, "exact", 1.0)


# An exact ID wins over a PO reference pointing elsewhere.
def test_exact_id_beats_po_reference():
    assert link_shipment(SHIPMENTS, container_no="MSKU7731026", po_reference="PO-1043").shipment_id == 1


# Two shipments sharing an ID is ambiguous, so nothing is linked.
def test_ambiguous_exact_id_links_nothing():
    twins = [ref(1, "PO-1", container_no="MSKU7731026"), ref(2, "PO-2", container_no="MSKU7731026")]
    assert link_shipment(twins, container_no="MSKU7731026") is None


# ---------- PO reference (fuzzy) ----------


# Formatting noise around the same PO number still links, as a fuzzy match below full confidence.
def test_po_reference_with_formatting_noise_links_fuzzily():
    for written in ["PO#1042", "P.O. 1042", "po 1042", "Purchase order 1042", "1042"]:
        link = link_shipment(SHIPMENTS, po_reference=written)
        assert link is not None and link.shipment_id == 1, written
        assert link.method == "fuzzy"
        assert 0.8 <= link.confidence <= 0.95


# A PO number one digit off is a different order and must not link.
def test_one_digit_off_po_does_not_link():
    assert link_shipment([ref(1, "PO-1042")], po_reference="PO-1043") is None
    assert link_shipment([ref(1, "PO-1042")], po_reference="PO 10420") is None


# Lower-case PO numbers on file still match.
def test_lowercase_po_on_file_matches():
    assert link_shipment(SHIPMENTS, po_reference="PO-1110").shipment_id == 3


# Two shipments with the same PO digits tie, so nothing is linked.
def test_tied_po_reference_links_nothing():
    twins = [ref(1, "PO-1042"), ref(2, "PO 1042")]
    assert link_shipment(twins, po_reference="PO-1042") is None


# ---------- Nothing to go on ----------


# No IDs, or a reference with no digits, links nothing.
def test_no_usable_ids_links_nothing():
    assert link_shipment(SHIPMENTS) is None
    assert link_shipment(SHIPMENTS, po_reference="PO-ABC") is None
    assert link_shipment([], container_no="MSKU7731026") is None
