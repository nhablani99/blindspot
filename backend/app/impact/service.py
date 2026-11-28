"""Assess one shipment: load its products, forecast each (engine.py), explain them (explain.py), store the rows.

Each run replaces the shipment's rows, so impact_assessments always holds the latest forecast.
Changes are staged on the session; the caller commits, so a failed decision leaves no forecast behind.
"""

import logging
from datetime import UTC, date, datetime
from typing import Optional

from sqlmodel import Session, delete, select

from app.config import Settings, settings
from app.impact.engine import ImpactConfig, ProductInput, assess_products, worst_risk
from app.impact.explain import ImpactExplainer, ImpactFacts
from app.models import ImpactAssessment, POItem, Product, Shipment, ShipmentStatus

logger = logging.getLogger(__name__)


# Today's date in UTC, the clock every forecast is measured from.
def utc_today() -> date:
    return datetime.now(UTC).date()


# The engine's config from the app settings.
def impact_config(source: Settings = settings) -> ImpactConfig:
    return ImpactConfig(
        customs_buffer_days=source.impact_customs_buffer_days,
        delivery_buffer_days=source.impact_delivery_buffer_days,
        promo_factor=source.impact_promo_factor,
    )


# The distinct products on a PO, in the order their lines were added.
def _po_products(session: Session, po_id: int) -> list[Product]:
    rows = session.exec(
        select(Product).join(POItem, POItem.product_id == Product.id).where(POItem.po_id == po_id).order_by(POItem.id)
    ).all()
    return list({p.id: p for p in rows}.values())


# The engine's input for each product; products with bad data are logged and left out.
def _inputs(products: list[Product], shipment_id: int) -> list[tuple[Product, ProductInput]]:
    inputs = []
    for p in products:
        try:
            inputs.append((p, ProductInput(p.id, p.stock_on_hand, p.daily_sales_rate, p.next_promo_date)))
        except ValueError as e:
            logger.warning("impact_product_skipped shipment_id=%s product_id=%s error=%s", shipment_id, p.id, e)
    return inputs


# Forecast, explain and store every product on the shipment, replacing its previous rows.
def assess_shipment(
    session: Session,
    shipment_id: int,
    *,
    explainer: ImpactExplainer,
    today: date,
    config: Optional[ImpactConfig] = None,
) -> list[ImpactAssessment]:
    config = config or impact_config()
    # Lock the shipment so two decisions on it at once cannot both insert rows and clash.
    shipment = session.exec(select(Shipment).where(Shipment.id == shipment_id).with_for_update()).one()
    session.exec(delete(ImpactAssessment).where(ImpactAssessment.shipment_id == shipment_id))
    if shipment.status == ShipmentStatus.delivered:
        logger.info("impact_skipped_delivered shipment_id=%s", shipment_id)
        return []

    inputs = _inputs(_po_products(session, shipment.po_id), shipment_id)
    if not inputs:
        return []
    impacts = assess_products([i for _, i in inputs], shipment.current_eta, today, config)
    names = {p.id: p.name for p, _ in inputs}
    explained = explainer([ImpactFacts(names[i.product_id], i) for i in impacts], config.promo_factor)

    rows = [
        ImpactAssessment(
            shipment_id=shipment_id,
            product_id=i.product_id,
            stockout_date=i.stockout_date,
            available_date=i.available_date,
            gap_days=i.gap_days,
            units_short=i.units_short,
            risk_level=i.risk_level,
            explanation=explained[i.product_id].explanation,
            suggested_actions=list(explained[i.product_id].actions),
        )
        for i in impacts
    ]
    session.add_all(rows)
    session.flush()
    logger.info(
        "impact_assessed shipment_id=%s products=%d risk=%s eta=%s",
        shipment_id, len(rows), worst_risk(r.risk_level for r in rows).value, shipment.current_eta,
    )
    return rows
