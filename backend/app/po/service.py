"""Database side of PO intake: match previews and saving a confirmed PO."""

import logging
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import Contact, ContactRole, EventType, IntakeConversation, POItem, Product, PurchaseOrder, Shipment, Task
from app.po.matching import match_product, match_supplier, normalize_sku
from app.po.schemas import (
    ConfirmRequest,
    ItemOut,
    ParsedPO,
    ParseResponse,
    ProductMatch,
    ShipmentOut,
    SupplierMatch,
    TaskOut,
)

logger = logging.getLogger(__name__)


# This user's contacts that can supply a PO. Contacts and products are small per importer, so load them whole.
def load_suppliers(session: Session, user_id: str) -> list[Contact]:
    return list(session.exec(select(Contact).where(Contact.user_id == user_id, Contact.role == ContactRole.factory)))


# This user's products, for SKU and name matching.
def load_products(session: Session, user_id: str) -> list[Product]:
    return list(session.exec(select(Product).where(Product.user_id == user_id)))


# Attach supplier and per-item product matches to a parsed PO, for the confirmation card.
def preview_matches(session: Session, user_id: str, parsed: ParsedPO) -> ParseResponse:
    supplier = match_supplier(parsed.supplier_name, load_suppliers(session, user_id))
    products = load_products(session, user_id)
    matches = [match_product(i.sku, i.name, products) for i in parsed.items]
    return ParseResponse(
        parsed=parsed,
        supplier_match=SupplierMatch(contact_id=supplier.id, name=supplier.name, company=supplier.company)
        if supplier
        else None,
        product_matches=[ProductMatch(product_id=p.id, sku=p.sku, name=p.name) if p else None for p in matches],
    )


# ---------- Confirm ----------

INVOICE_LEAD = timedelta(days=2)  # commercial invoice is due two days before cargo is ready
PLACEHOLDER_LEAD = timedelta(days=14)  # used when no ready date is known
DUE_TIME = time(17, 0, tzinfo=UTC)


class ConfirmError(Exception):
    """A confirm request that cannot be saved; carries the HTTP status and the field to highlight."""

    # Keep status, field and message together for the route to return.
    def __init__(self, status_code: int, message: str, field: str | None = None):
        super().__init__(message)
        self.status_code, self.message, self.field = status_code, message, field


# Save a confirmed PO with its items, open a shipment and its starting tasks, all in one transaction.
def confirm_po(session: Session, user_id: str, req: ConfirmRequest, now: datetime | None = None) -> ShipmentOut:
    now = now or datetime.now(UTC)
    if session.exec(
        select(PurchaseOrder.id).where(PurchaseOrder.user_id == user_id, PurchaseOrder.po_number == req.po_number)
    ).first():
        raise ConfirmError(409, f"{req.po_number} is already on file", "po_number")

    # Resolve everything before writing, so a bad request leaves no partial rows.
    supplier = match_supplier(req.supplier_name, load_suppliers(session, user_id))
    if supplier is None and not req.supplier_email:
        raise ConfirmError(422, f"No contact matches {req.supplier_name}. Add their email to create one.", "supplier_email")
    products = load_products(session, user_id)
    matched = [match_product(item.sku, item.name, products) for item in req.items]
    for idx, (item, product) in enumerate(zip(req.items, matched)):
        if product is None and not item.sku:
            raise ConfirmError(422, f"{item.name} is not in your products. Add its SKU to create it.", f"items.{idx}.sku")
    conversation = None
    if req.conversation_id is not None:
        conversation = session.get(IntakeConversation, req.conversation_id)
        # Someone else's conversation looks the same as a missing one.
        if conversation is None or conversation.user_id != user_id:
            raise ConfirmError(404, "Conversation not found", "conversation_id")
        if conversation.shipment_id is not None:
            raise ConfirmError(409, "This conversation already has a shipment. Start a new order.", "conversation_id")

    try:
        supplier_created = supplier is None
        if supplier is None:
            supplier = Contact(
                user_id=user_id,
                name=req.supplier_name, company=req.supplier_name, email=req.supplier_email, role=ContactRole.factory
            )
            session.add(supplier)

        # New SKUs repeated within one PO share one new product.
        created: dict[str, Product] = {}
        line_products: list[Product] = []
        for item, product in zip(req.items, matched):
            if product is None:
                key = normalize_sku(item.sku)
                product = created.get(key) or Product(user_id=user_id, sku=item.sku, name=item.name)
                created[key] = product
                session.add(product)
            line_products.append(product)
        session.flush()

        po = PurchaseOrder(
            po_number=req.po_number, user_id=user_id, supplier_id=supplier.id, expected_ready_date=req.expected_ready_date
        )
        session.add(po)
        session.flush()
        session.add_all(
            POItem(po_id=po.id, product_id=p.id, quantity=item.quantity) for item, p in zip(req.items, line_products)
        )
        shipment = Shipment(po_id=po.id)
        session.add(shipment)
        session.flush()

        session.add_all(_starting_tasks(shipment.id, supplier.id, req.expected_ready_date, now))
        if conversation is not None:
            # Same transaction: the thread never shows a shipment that was not saved, or misses one that was.
            conversation.shipment_id = shipment.id
            conversation.draft = None
            conversation.title = req.po_number
            session.add(conversation)
        session.commit()
    except IntegrityError as e:
        # Lost a race with another request creating the same PO number or SKU.
        session.rollback()
        logger.warning("po_confirm_conflict user_id=%s po_number=%s error=%s", user_id, req.po_number, e.orig)
        raise ConfirmError(409, f"{req.po_number} conflicts with a record saved at the same time. Try again.") from e

    logger.info(
        "po_confirmed user_id=%s po_id=%s shipment_id=%s supplier_created=%s new_products=%d",
        user_id, po.id, shipment.id, supplier_created, len(created),
    )
    return build_shipment_out(session, shipment.id, supplier_created=supplier_created)


# The shipment card's data, read back from the database so a reopened conversation shows what was saved.
def build_shipment_out(session: Session, shipment_id: int, supplier_created: bool = False) -> ShipmentOut:
    shipment = session.get(Shipment, shipment_id)
    po = session.get(PurchaseOrder, shipment.po_id)
    supplier = session.get(Contact, po.supplier_id)
    supplier_label = supplier.company or supplier.name
    lines = session.exec(
        select(POItem, Product).join(Product, POItem.product_id == Product.id).where(POItem.po_id == po.id).order_by(POItem.id)
    ).all()
    tasks = session.exec(select(Task).where(Task.shipment_id == shipment.id).order_by(Task.id)).all()
    return ShipmentOut(
        shipment_id=shipment.id,
        status=shipment.status,
        po_id=po.id,
        po_number=po.po_number,
        supplier_name=supplier_label,
        supplier_created=supplier_created,
        expected_ready_date=po.expected_ready_date,
        due_dates_estimated=po.expected_ready_date is None,
        items=[ItemOut(sku=p.sku, name=p.name, quantity=i.quantity) for i, p in lines],
        tasks=[
            TaskOut(
                id=t.id,
                description=t.description,
                party_name=supplier_label if t.party_id == supplier.id else None,
                due_at=t.due_at,
                status=t.status,
            )
            for t in tasks
        ],
    )


# The two tasks every new shipment starts with, due relative to the cargo ready date.
def _starting_tasks(shipment_id: int, supplier_id: int, ready: date | None, now: datetime) -> list[Task]:
    booking_day = ready or (now + PLACEHOLDER_LEAD).date()
    invoice_day = ready - INVOICE_LEAD if ready else booking_day
    return [
        Task(
            shipment_id=shipment_id,
            party_id=supplier_id,
            description="Commercial invoice",
            due_at=datetime.combine(invoice_day, DUE_TIME),
            completes_on=EventType.document_received,
        ),
        # The forwarder is unknown at intake: wait on nobody and never auto-chase.
        Task(
            shipment_id=shipment_id,
            party_id=None,
            description="Booking confirmation",
            due_at=datetime.combine(booking_day, DUE_TIME),
            auto_followup=False,
        ),
    ]
