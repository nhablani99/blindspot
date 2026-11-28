"""Which internal department hears about which at-risk product: plain code, no Claude, no database.

Each suggested action (app/impact/explain.py) belongs to exactly one department. A department gets
one brief listing what it is asked to do and every medium- or high-risk product that needs it.
Low, unknown and no-risk products are never sent: nobody needs to act on them yet.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Optional

from app.models import Department, RiskLevel

ACTION_DEPARTMENT: dict[str, Department] = {
    "pause_promotion": Department.marketing,
    "enable_preorders": Department.store,
    "expedite_trucking": Department.operations,
    "notify_customers": Department.support,
}

NOTIFY_LEVELS = frozenset({RiskLevel.high, RiskLevel.medium})


@dataclass(frozen=True)
class AtRiskProduct:
    product_id: int
    name: str
    risk_level: RiskLevel
    stockout_date: Optional[date]
    available_date: Optional[date]
    gap_days: Optional[int]
    units_short: Optional[int]
    promo_date: Optional[date]  # the product's next promotion, when one is set
    actions: tuple[str, ...]  # suggested actions, most useful first


@dataclass(frozen=True)
class DepartmentBrief:
    department: Department
    asks: tuple[str, ...]  # this department's actions, in the order products first suggested them
    products: tuple[AtRiskProduct, ...]  # the products that need those actions, in input order


# Whether a shipment at this risk level should start the communications step.
def should_notify(risk: RiskLevel) -> bool:
    return risk in NOTIFY_LEVELS


# One brief per department that has something to do, in the Department enum's order.
def route(products: Iterable[AtRiskProduct]) -> list[DepartmentBrief]:
    asks: dict[Department, dict[str, None]] = {}
    needing: dict[Department, dict[int, AtRiskProduct]] = {}
    for p in products:
        if not should_notify(p.risk_level):
            continue
        for action in p.actions:
            department = ACTION_DEPARTMENT.get(action)
            if department is None:
                continue
            asks.setdefault(department, {})[action] = None
            needing.setdefault(department, {})[p.product_id] = p
    return [
        DepartmentBrief(d, tuple(asks[d]), tuple(needing[d].values()))
        for d in Department
        if d in asks
    ]
