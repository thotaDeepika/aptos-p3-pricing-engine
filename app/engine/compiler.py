"""Compile Pydantic rule models into fast-access frozen CompiledRule dataclasses."""
from __future__ import annotations
from dataclasses import dataclass

from app.domain.rules import (
    BundleRule,
    BuyXGetYRule,
    FixedOffRule,
    NthVisitRule,
    OncePer30DaysRule,
    OrderThresholdRule,
    PercentOffRule,
    PromotionRule,
)


@dataclass(frozen=True)
class CompiledRule:
    rule_id: str
    rule_type: str
    priority: int
    exclusivity_group: str | None
    stackable: bool
    enabled: bool
    is_order_level: bool

    product_ids: frozenset[str]
    category_ids: frozenset[str]
    buy_product_ids: frozenset[str]
    buy_category_ids: frozenset[str]
    get_product_ids: frozenset[str]
    get_category_ids: frozenset[str]
    bundle_items: tuple[tuple[str, int], ...]  # (product_id, quantity)

    percent: float | None
    amount_minor: int | None
    max_discount_minor: int | None
    buy_quantity: int
    get_quantity: int
    bundle_price_minor: int | None
    threshold_minor: int | None
    nth: int | None


def compile_rule(rule: PromotionRule) -> CompiledRule:
    """Flatten a validated Pydantic rule into an immutable CompiledRule."""
    base: dict = dict(
        rule_id=rule.rule_id,
        rule_type=rule.type,
        priority=rule.priority,
        exclusivity_group=rule.exclusivity_group,
        stackable=rule.stackable,
        enabled=rule.enabled,
        is_order_level=False,
        product_ids=frozenset(),
        category_ids=frozenset(),
        buy_product_ids=frozenset(),
        buy_category_ids=frozenset(),
        get_product_ids=frozenset(),
        get_category_ids=frozenset(),
        bundle_items=(),
        percent=None,
        amount_minor=None,
        max_discount_minor=None,
        buy_quantity=0,
        get_quantity=0,
        bundle_price_minor=None,
        threshold_minor=None,
        nth=None,
    )

    if isinstance(rule, PercentOffRule):
        base.update(
            product_ids=frozenset(rule.product_ids),
            category_ids=frozenset(rule.category_ids),
            percent=rule.percent,
            max_discount_minor=rule.max_discount_minor,
        )
    elif isinstance(rule, FixedOffRule):
        base.update(
            product_ids=frozenset(rule.product_ids),
            category_ids=frozenset(rule.category_ids),
            amount_minor=rule.amount_minor,
        )
    elif isinstance(rule, BuyXGetYRule):
        base.update(
            buy_product_ids=frozenset(rule.buy_product_ids),
            buy_category_ids=frozenset(rule.buy_category_ids),
            get_product_ids=frozenset(rule.get_product_ids),
            get_category_ids=frozenset(rule.get_category_ids),
            buy_quantity=rule.buy_quantity,
            get_quantity=rule.get_quantity,
        )
    elif isinstance(rule, BundleRule):
        base.update(
            bundle_items=tuple((item.product_id, item.quantity) for item in rule.items),
            bundle_price_minor=rule.bundle_price_minor,
        )
    elif isinstance(rule, OrderThresholdRule):
        base.update(
            is_order_level=True,
            threshold_minor=rule.threshold_minor,
            percent=rule.percent,
            amount_minor=rule.amount_minor,
        )
    elif isinstance(rule, NthVisitRule):
        base.update(
            is_order_level=True,
            nth=rule.nth,
            percent=rule.percent,
            amount_minor=rule.amount_minor,
        )
    elif isinstance(rule, OncePer30DaysRule):
        is_order = not rule.product_ids and not rule.category_ids
        base.update(
            is_order_level=is_order,
            product_ids=frozenset(rule.product_ids),
            category_ids=frozenset(rule.category_ids),
            percent=rule.percent,
            amount_minor=rule.amount_minor,
        )

    return CompiledRule(**base)
