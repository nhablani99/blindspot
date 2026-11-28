"""Department drafts for one accepted update: read the stored forecast, route it, draft, save.

The forecast comes from impact_assessments (app/impact/service.py has just written it), so the
numbers in a draft are always the ones the shipment page shows. Changes are staged on the session;
the caller commits, so a failed decision leaves no drafts behind.
"""

import logging

from sqlmodel import Session, select

from app.comms.draft import CommsDrafter, ShipmentContext
from app.comms.routing import AtRiskProduct, route
from app.models import ImpactAssessment, MessageSent, Product, PurchaseOrder, Shipment, Update

logger = logging.getLogger(__name__)


# The shipment's stored forecast as routing input, in product order.
def _at_risk_products(session: Session, shipment_id: int) -> list[AtRiskProduct]:
    rows = session.exec(
        select(ImpactAssessment, Product)
        .join(Product, Product.id == ImpactAssessment.product_id)
        .where(ImpactAssessment.shipment_id == shipment_id)
        .order_by(ImpactAssessment.id)
    ).all()
    return [
        AtRiskProduct(
            product_id=p.id,
            name=p.name,
            risk_level=a.risk_level,
            stockout_date=a.stockout_date,
            available_date=a.available_date,
            gap_days=a.gap_days,
            units_short=a.units_short,
            promo_date=p.next_promo_date,
            actions=tuple(a.suggested_actions),
        )
        for a, p in rows
    ]


# Discard the shipment's pending department drafts from other updates: a new forecast makes them stale.
# Returns the ids of the updates whose drafts were discarded, so their paused threads can be closed.
def discard_pending_drafts(session: Session, shipment_id: int, *, keep_update_id: int) -> list[int]:
    stale = session.exec(
        select(MessageSent).where(
            MessageSent.shipment_id == shipment_id,
            MessageSent.department.is_not(None),
            MessageSent.status == "draft",
            MessageSent.update_id != keep_update_id,
        )
    ).all()
    for m in stale:
        m.status = "discarded"
        session.add(m)
    update_ids = sorted({m.update_id for m in stale if m.update_id is not None})
    if stale:
        logger.info("comms_drafts_superseded shipment_id=%s messages=%d update_ids=%s", shipment_id, len(stale), update_ids)
    return update_ids


# Draft and save one message per department that must act on the update's shipment.
def draft_department_messages(session: Session, update_id: int, *, drafter: CommsDrafter) -> list[MessageSent]:
    update = session.get(Update, update_id)
    shipment = session.get(Shipment, update.shipment_id)
    briefs = route(_at_risk_products(session, shipment.id))
    if not briefs:
        return []
    po = session.get(PurchaseOrder, shipment.po_id)
    context = ShipmentContext(po.po_number, shipment.container_no, shipment.current_eta, update.summary)
    rows = [
        MessageSent(
            shipment_id=shipment.id,
            department=d.department,
            update_id=update.id,
            subject=d.subject,
            body=d.body,
            auto_sent=False,
        )
        for d in drafter(context, briefs)
    ]
    session.add_all(rows)
    session.flush()  # the ids name the drafts in the review pause
    logger.info(
        "comms_drafted shipment_id=%s update_id=%s departments=%s",
        shipment.id, update.id, [r.department.value for r in rows],
    )
    return rows
