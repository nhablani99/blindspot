"""Which department hears about which at-risk product: plain code, no Claude, no database."""

from datetime import date

from app.comms.routing import ACTION_DEPARTMENT, AtRiskProduct, DepartmentBrief, route, should_notify
from app.models import Department, RiskLevel


# A product forecast with the given risk and suggested actions.
def product(product_id, risk=RiskLevel.high, actions=("pause_promotion",), name=None, promo=date(2026, 12, 5)):
    return AtRiskProduct(
        product_id=product_id,
        name=name or f"Product {product_id}",
        risk_level=risk,
        stockout_date=date(2026, 12, 7),
        available_date=date(2026, 12, 14),
        gap_days=7,
        units_short=210,
        promo_date=promo,
        actions=tuple(actions),
    )


# The four actions each go to the department the spec names.
def test_each_action_has_its_department():
    assert ACTION_DEPARTMENT == {
        "pause_promotion": Department.marketing,
        "enable_preorders": Department.store,
        "expedite_trucking": Department.operations,
        "notify_customers": Department.support,
    }


# Only medium and high risk start the communications step.
def test_only_medium_and_high_notify():
    assert should_notify(RiskLevel.high) and should_notify(RiskLevel.medium)
    assert not any(should_notify(r) for r in (RiskLevel.low, RiskLevel.unknown, RiskLevel.none))


# One product with two actions reaches two departments, in the fixed department order.
def test_one_product_two_departments():
    p = product(1, actions=("notify_customers", "pause_promotion"))
    assert route([p]) == [
        DepartmentBrief(Department.marketing, ("pause_promotion",), (p,)),
        DepartmentBrief(Department.support, ("notify_customers",), (p,)),
    ]


# A department hears about every product that needs it, and only those.
def test_products_grouped_by_department():
    a = product(1, actions=("pause_promotion", "enable_preorders"))
    b = product(2, risk=RiskLevel.medium, actions=("enable_preorders",), promo=None)
    briefs = {b.department: b for b in route([a, b])}
    assert set(briefs) == {Department.marketing, Department.store}
    assert briefs[Department.marketing].products == (a,)
    assert briefs[Department.store].products == (a, b)


# Low, unknown and no-risk products are never sent, even with actions attached.
def test_products_below_medium_are_left_out():
    products = [product(i, risk=r, actions=("expedite_trucking",)) for i, r in enumerate([RiskLevel.low, RiskLevel.unknown, RiskLevel.none])]
    assert route(products) == []


# An at-risk product with no suggested actions asks nobody for anything.
def test_no_actions_no_message():
    assert route([product(1, actions=())]) == []


# An action outside the fixed list (old data, a renamed action) is ignored, not routed or raised.
def test_unknown_action_is_ignored():
    p = product(1, actions=("call_the_ceo", "expedite_trucking"))
    assert route([p]) == [DepartmentBrief(Department.operations, ("expedite_trucking",), (p,))]


# Nothing in, nothing out.
def test_empty_input():
    assert route([]) == []
