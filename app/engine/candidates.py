"""Candidate-application generator for all 7 promotion rule types."""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass

from app.domain.cart import Cart, CartUnit
from app.domain.money import cap_discount, percent_off
from app.engine.compiler import CompiledRule
from app.engine.index import RuleIndex


@dataclass(frozen=True)
class CandidateApplication:
    rule_id: str
    rule_type: str
    unit_mask: int          # bitmask: bit i set → unit[i] is consumed by this candidate
    saving_minor: int       # 0 for ORDER_THRESHOLD (computed by optimizer at combination time)
    group: str | None       # exclusivity_group, None if not set
    priority: int
    stackable: bool
    # ORDER_THRESHOLD fields; 0/None for other rule types
    threshold_minor: int
    threshold_percent: float | None
    threshold_amount: int | None


# ── internal helper ───────────────────────────────────────────────────────────

def _candidate(
    rule: CompiledRule,
    unit_mask: int,
    saving_minor: int,
    *,
    threshold_minor: int = 0,
    threshold_percent: float | None = None,
    threshold_amount: int | None = None,
) -> CandidateApplication:
    return CandidateApplication(
        rule_id=rule.rule_id,
        rule_type=rule.rule_type,
        unit_mask=unit_mask,
        saving_minor=saving_minor,
        group=rule.exclusivity_group,
        priority=rule.priority,
        stackable=rule.stackable,
        threshold_minor=threshold_minor,
        threshold_percent=threshold_percent,
        threshold_amount=threshold_amount,
    )


# ── per-type generators ───────────────────────────────────────────────────────

def _gen_percent_off(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    result: list[CandidateApplication] = []
    for i, unit in enumerate(units):
        if unit.product_id in rule.product_ids or unit.category_id in rule.category_ids:
            d = percent_off(unit.unit_price_minor, rule.percent)  # type: ignore[arg-type]
            if rule.max_discount_minor is not None:
                d = min(d, rule.max_discount_minor)
            d = cap_discount(d, unit.unit_price_minor)
            if d > 0:
                result.append(_candidate(rule, 1 << i, d))
    return result


def _gen_fixed_off(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    result: list[CandidateApplication] = []
    for i, unit in enumerate(units):
        if unit.product_id in rule.product_ids or unit.category_id in rule.category_ids:
            d = cap_discount(rule.amount_minor or 0, unit.unit_price_minor)
            if d > 0:
                result.append(_candidate(rule, 1 << i, d))
    return result


def _gen_bxgy(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    """
    Generate canonical BXGY applications as k disjoint unit groups, not C(n, buy_qty)
    combinations.  Each application takes the lowest-index available buy units
    (interchangeable within price class) and the cheapest available get units
    (tie → lowest index).  This avoids exponential blowup while preserving
    optimality for identical/interchangeable units.
    """
    buy_eligible = [
        i for i, u in enumerate(units)
        if u.product_id in rule.buy_product_ids or u.category_id in rule.buy_category_ids
    ]
    get_eligible = [
        i for i, u in enumerate(units)
        if u.product_id in rule.get_product_ids or u.category_id in rule.get_category_ids
    ]
    if len(buy_eligible) < rule.buy_quantity:
        return []

    result: list[CandidateApplication] = []
    used: set[int] = set()

    while True:
        # Canonical: lowest available buy indices for this application.
        available_buy = [i for i in buy_eligible if i not in used]
        if len(available_buy) < rule.buy_quantity:
            break
        buy_units = available_buy[: rule.buy_quantity]
        buy_set = set(buy_units)

        # Cheapest available get units; must not overlap with committed buy units.
        available_get = [i for i in get_eligible if i not in used and i not in buy_set]
        if len(available_get) < rule.get_quantity:
            break

        chosen_get = sorted(available_get, key=lambda i: (units[i].unit_price_minor, i))[
            : rule.get_quantity
        ]
        saving = sum(units[i].unit_price_minor for i in chosen_get)
        buy_mask = sum(1 << i for i in buy_units)
        get_mask = sum(1 << i for i in chosen_get)
        result.append(_candidate(rule, buy_mask | get_mask, saving))

        used.update(buy_units)
        used.update(chosen_get)

    return result


def _gen_bundle(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    by_product: dict[str, list[int]] = defaultdict(list)
    for i, unit in enumerate(units):
        by_product[unit.product_id].append(i)

    # Quick check: enough units of every required product?
    for pid, qty in rule.bundle_items:
        if len(by_product.get(pid, [])) < qty:
            return []

    result: list[CandidateApplication] = []
    used: set[int] = set()

    while True:
        bundle_indices: list[int] = []
        ok = True
        for pid, qty in rule.bundle_items:
            available = [i for i in by_product[pid] if i not in used]
            if len(available) < qty:
                ok = False
                break
            bundle_indices.extend(available[:qty])

        if not ok:
            break

        total_price = sum(units[i].unit_price_minor for i in bundle_indices)
        saving = total_price - (rule.bundle_price_minor or 0)
        if saving <= 0:
            break  # bundle price >= à-la-carte total; no benefit

        used.update(bundle_indices)
        mask = sum(1 << i for i in bundle_indices)
        result.append(_candidate(rule, mask, saving))

    return result


def _gen_order_threshold(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    # If original subtotal is below threshold, post-discount subtotal cannot meet it.
    if cart.subtotal_minor < (rule.threshold_minor or 0):
        return []
    # saving_minor=0: the actual saving depends on the post-item-discount subtotal,
    # which the optimizer computes at combination-evaluation time (M3).
    return [
        _candidate(
            rule, 0, 0,
            threshold_minor=rule.threshold_minor or 0,
            threshold_percent=rule.percent,
            threshold_amount=rule.amount_minor,
        )
    ]


def _gen_nth_visit(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    if cart.visit_count != rule.nth:
        return []
    if rule.percent is not None:
        saving = percent_off(cart.subtotal_minor, rule.percent)
    else:
        saving = rule.amount_minor or 0
    saving = cap_discount(saving, cart.subtotal_minor)
    return [_candidate(rule, 0, saving)]


def _gen_once_per_30(
    rule: CompiledRule, cart: Cart, units: tuple[CartUnit, ...]
) -> list[CandidateApplication]:
    if rule.is_order_level:
        if rule.percent is not None:
            saving = percent_off(cart.subtotal_minor, rule.percent)
        else:
            saving = rule.amount_minor or 0
        saving = cap_discount(saving, cart.subtotal_minor)
        return [_candidate(rule, 0, saving)]
    else:
        result: list[CandidateApplication] = []
        for i, unit in enumerate(units):
            if unit.product_id in rule.product_ids or unit.category_id in rule.category_ids:
                if rule.percent is not None:
                    d = percent_off(unit.unit_price_minor, rule.percent)
                else:
                    d = cap_discount(rule.amount_minor or 0, unit.unit_price_minor)
                if d > 0:
                    result.append(_candidate(rule, 1 << i, d))
        return result


_GENERATORS = {
    "PERCENT_OFF": _gen_percent_off,
    "FIXED_OFF": _gen_fixed_off,
    "BUY_X_GET_Y": _gen_bxgy,
    "BUNDLE": _gen_bundle,
    "ORDER_THRESHOLD": _gen_order_threshold,
    "NTH_VISIT": _gen_nth_visit,
    "ONCE_PER_30_DAYS": _gen_once_per_30,
}


# ── public API ────────────────────────────────────────────────────────────────

def generate_candidates(
    cart: Cart,
    units: tuple[CartUnit, ...],
    index: RuleIndex,
    ineligible_promo_ids: frozenset[str] = frozenset(),
) -> list[CandidateApplication]:
    """
    Return all CandidateApplications for the given cart.

    ineligible_promo_ids: rule IDs excluded from this run (used in M7 commit-mode
    re-optimization when a claim fails).
    """
    result: list[CandidateApplication] = []
    for rule in index.applicable_rules(units):
        if rule.rule_id in ineligible_promo_ids or not rule.enabled:
            continue
        gen = _GENERATORS.get(rule.rule_type)
        if gen:
            result.extend(gen(rule, cart, units))
    return result


def candidate_count_report(
    cart: Cart,
    units: tuple[CartUnit, ...],
    rules: list[CompiledRule],
) -> dict[str, int]:
    """Return per-type and total candidate counts for diagnostics."""
    index = RuleIndex(rules)
    candidates = generate_candidates(cart, units, index)
    by_type: dict[str, int] = {}
    for c in candidates:
        by_type[c.rule_type] = by_type.get(c.rule_type, 0) + 1
    by_type["TOTAL"] = len(candidates)
    return by_type
