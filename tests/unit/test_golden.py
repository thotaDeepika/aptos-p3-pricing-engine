"""
M9: Golden cart tests (exact regression fixtures) and extended Hypothesis properties.

Golden carts provide a stable regression baseline: if any optimizer or pricing
change shifts these numbers, the test fails immediately with the old vs new value.

Hypothesis tests cover the full pipeline (cart → candidates → optimize → price_cart)
with properties that must hold for ANY randomly generated cart.
"""
from __future__ import annotations
import statistics
from dataclasses import dataclass

import pytest
from hypothesis import given, settings, assume
from hypothesis import strategies as st

from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import Quote, price_cart


# ── helpers ───────────────────────────────────────────────────────────────────

def _line(lid, pid, qty, price, cat="CAT"):
    return CartLine(line_id=lid, product_id=pid, category_id=cat,
                    quantity=qty, unit_price_minor=price)


def _cart(*lines, visit=1, cid="C1"):
    return Cart(customer_id=cid, currency="USD", visit_count=visit, lines=tuple(lines))


def _build_quote(cart, *rule_dicts):
    rules = [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rule_dicts)
    ]
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    return price_cart(cart, units, result)


# ── Golden carts ──────────────────────────────────────────────────────────────

@dataclass
class GoldenCase:
    name: str
    cart: Cart
    rule_dicts: list[dict]
    expected_total_discount: int
    expected_total: int
    expected_promo_rule_ids: set[str]  # R-prefixed IDs


GOLDEN_CASES: list[GoldenCase] = [
    GoldenCase(
        name="PERCENT_OFF_single_unit",
        cart=_cart(_line("L1", "SHIRT", 1, 2000)),
        rule_dicts=[{"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20}],
        expected_total_discount=400,
        expected_total=1600,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="FIXED_OFF_single_unit",
        cart=_cart(_line("L1", "BELT", 1, 500)),
        rule_dicts=[{"type": "FIXED_OFF", "product_ids": ["BELT"], "amount_minor": 100}],
        expected_total_discount=100,
        expected_total=400,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="BXGY_buy2_get1_free",
        cart=_cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000)),
        rule_dicts=[{
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        }],
        expected_total_discount=1000,
        expected_total=4000,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="BUNDLE_two_items",
        # 1 A @1000 + 1 B @800 at-la-carte=1800; bundle price 500 → save 1300
        cart=_cart(_line("L1", "A", 1, 1000), _line("L2", "B", 1, 800)),
        rule_dicts=[{
            "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 500,
        }],
        expected_total_discount=1300,
        expected_total=500,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="ORDER_THRESHOLD_percent",
        # subtotal 6000 > threshold 5000; 10% of 6000 = 600
        cart=_cart(_line("L1", "SHIRT", 1, 6000)),
        rule_dicts=[{"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10}],
        expected_total_discount=600,
        expected_total=5400,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="ORDER_THRESHOLD_not_met",
        # subtotal 4000 < threshold 5000; no discount
        cart=_cart(_line("L1", "SHIRT", 1, 4000)),
        rule_dicts=[{"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10}],
        expected_total_discount=0,
        expected_total=4000,
        expected_promo_rule_ids=set(),
    ),
    GoldenCase(
        name="NTH_VISIT_matches",
        # visit=3 matches nth=3; 10% of 2000 = 200
        cart=_cart(_line("L1", "SHIRT", 1, 2000), visit=3),
        rule_dicts=[{"type": "NTH_VISIT", "nth": 3, "percent": 10}],
        expected_total_discount=200,
        expected_total=1800,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="NTH_VISIT_no_match",
        # visit=2 ≠ nth=3; no discount
        cart=_cart(_line("L1", "SHIRT", 1, 2000), visit=2),
        rule_dicts=[{"type": "NTH_VISIT", "nth": 3, "percent": 10}],
        expected_total_discount=0,
        expected_total=2000,
        expected_promo_rule_ids=set(),
    ),
    GoldenCase(
        name="ONCE_PER_30_DAYS_order_level",
        # 15% of 2000 = 300
        cart=_cart(_line("L1", "SHIRT", 1, 2000)),
        rule_dicts=[{"type": "ONCE_PER_30_DAYS", "percent": 15}],
        expected_total_discount=300,
        expected_total=1700,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="EXCLUSIVITY_GROUP_picks_best",
        # Both rules share group G; B&B picks 30% (600) over 10% (200)
        cart=_cart(_line("L1", "SHIRT", 1, 2000)),
        rule_dicts=[
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10, "exclusivity_group": "G"},
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 30, "exclusivity_group": "G"},
        ],
        expected_total_discount=600,
        expected_total=1400,
        expected_promo_rule_ids={"R001"},
    ),
    GoldenCase(
        name="APTOS_SPEC_BXGY_vs_PERCENT40",
        # 2 shirts @2000 + 1 cap @1000. B&B picks PERCENT_OFF 40% (save 1600) over BXGY (save 1000)
        cart=_cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000)),
        rule_dicts=[
            {"type": "BUY_X_GET_Y", "priority": 10,
             "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
             "get_product_ids": ["CAP"], "get_quantity": 1},
            {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"], "percent": 40},
        ],
        expected_total_discount=1600,
        expected_total=3400,
        expected_promo_rule_ids={"R001"},
    ),
    GoldenCase(
        name="MULTILINE_LRM_sum",
        # 2 shirts @2000 + 1 cap @1000 = 5000. 10% off shirts = 400.
        # LRM: shirts 4000/5000*400=320, cap 1000/5000*400=80. sum=400 ✓
        cart=_cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000)),
        rule_dicts=[{"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10}],
        expected_total_discount=400,
        expected_total=4600,
        expected_promo_rule_ids={"R000"},
    ),
    GoldenCase(
        name="STACKABLE_two_rules_combine",
        # Two stackable rules on same product: 10% + fixed 100 → 200+100=300
        cart=_cart(_line("L1", "SHIRT", 1, 2000)),
        rule_dicts=[
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10, "stackable": True},
            {"type": "FIXED_OFF", "product_ids": ["SHIRT"], "amount_minor": 100, "stackable": True},
        ],
        expected_total_discount=300,
        expected_total=1700,
        expected_promo_rule_ids={"R000", "R001"},
    ),
    GoldenCase(
        name="ZERO_DISCOUNT_no_matching_rules",
        cart=_cart(_line("L1", "SHIRT", 1, 1000)),
        rule_dicts=[{"type": "PERCENT_OFF", "product_ids": ["PANTS"], "percent": 20}],
        expected_total_discount=0,
        expected_total=1000,
        expected_promo_rule_ids=set(),
    ),
]


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c.name for c in GOLDEN_CASES])
def test_golden_cart(case: GoldenCase):
    quote = _build_quote(case.cart, *case.rule_dicts)
    assert quote.total_discount_minor == case.expected_total_discount, (
        f"[{case.name}] discount: expected {case.expected_total_discount} got {quote.total_discount_minor}"
    )
    assert quote.total_minor == case.expected_total, (
        f"[{case.name}] total: expected {case.expected_total} got {quote.total_minor}"
    )
    actual_ids = {p.rule_id for p in quote.promotions}
    assert actual_ids == case.expected_promo_rule_ids, (
        f"[{case.name}] promo ids: expected {case.expected_promo_rule_ids} got {actual_ids}"
    )


# ── Golden LRM numbers ────────────────────────────────────────────────────────

class TestGoldenLRM:
    def test_multiline_exact_lrm_allocation(self):
        """
        Shirt line: 4000. Cap line: 1000. Total: 5000. Discount: 400.
        LRM floor: shirt=320, cap=80. Leftover=0. Result: [320, 80].
        """
        quote = _build_quote(
            _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000)),
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10},
        )
        l1 = next(la for la in quote.lines if la.line_id == "L1")
        l2 = next(la for la in quote.lines if la.line_id == "L2")
        assert l1.discount_minor == 320
        assert l2.discount_minor == 80

    def test_lrm_odd_discount_last_line_gets_remainder(self):
        """
        3 lines of 100 each. Total: 300. Discount: 1.
        LRM: each floor=0, remainder=100 each. Tie → last index gets remainder.
        Result: [0, 0, 1].
        """
        from app.domain.money import lrm_spread
        result = lrm_spread(1, [100, 100, 100])
        assert result == [0, 0, 1]


# ── Extended Hypothesis: full pipeline properties ─────────────────────────────

_rule_type_strategy = st.sampled_from([
    "PERCENT_OFF", "FIXED_OFF", "ORDER_THRESHOLD", "NTH_VISIT",
])


@st.composite
def random_simple_cart(draw):
    """Generate a small Cart with 1-4 lines and 0-5 rules; all using product P."""
    n_lines = draw(st.integers(min_value=1, max_value=4))
    lines = []
    for i in range(n_lines):
        qty = draw(st.integers(min_value=1, max_value=3))
        price = draw(st.integers(min_value=100, max_value=5000))
        lines.append(CartLine(
            line_id=f"L{i}", product_id="P", category_id="C",
            quantity=qty, unit_price_minor=price,
        ))
    visit = draw(st.integers(min_value=1, max_value=5))
    return Cart(customer_id="CH", currency="USD", visit_count=visit, lines=tuple(lines))


@st.composite
def random_rule_dict(draw, idx: int):
    rule_type = draw(_rule_type_strategy)
    base = {"rule_id": f"R{idx:03}", "priority": draw(st.integers(min_value=0, max_value=10))}
    if rule_type == "PERCENT_OFF":
        return {**base, "type": "PERCENT_OFF", "product_ids": ["P"],
                "percent": draw(st.floats(min_value=1.0, max_value=50.0))}
    if rule_type == "FIXED_OFF":
        return {**base, "type": "FIXED_OFF", "product_ids": ["P"],
                "amount_minor": draw(st.integers(min_value=1, max_value=200))}
    if rule_type == "ORDER_THRESHOLD":
        return {**base, "type": "ORDER_THRESHOLD",
                "threshold_minor": draw(st.integers(min_value=100, max_value=10000)),
                "percent": draw(st.floats(min_value=1.0, max_value=30.0))}
    # NTH_VISIT
    return {**base, "type": "NTH_VISIT",
            "nth": draw(st.integers(min_value=1, max_value=5)),
            "percent": draw(st.floats(min_value=1.0, max_value=30.0))}


@given(
    cart=random_simple_cart(),
    rule_dicts=st.lists(
        st.integers(min_value=0, max_value=4).flatmap(random_rule_dict),
        min_size=0, max_size=5,
    ),
)
@settings(max_examples=300, deadline=None)
def test_quote_invariants(cart, rule_dicts):
    """
    For any cart+rules combo:
    - subtotal == sum of original_minor
    - total_minor + total_discount == subtotal
    - sum of line discounts == total_discount
    - all final_minor >= 0
    - all discount_minor >= 0
    - total_discount >= 0
    """
    # Deduplicate rule_ids (Hypothesis may generate duplicates)
    seen_ids = set()
    unique_rules = []
    for d in rule_dicts:
        if d["rule_id"] not in seen_ids:
            seen_ids.add(d["rule_id"])
            unique_rules.append(d)

    rules = [compile_rule(parse_rule(d)) for d in unique_rules]
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    quote = price_cart(cart, units, result)

    # subtotal integrity
    assert quote.subtotal_minor == sum(la.original_minor for la in quote.lines)
    # total integrity
    assert quote.total_minor == quote.subtotal_minor - quote.total_discount_minor
    # LRM invariant
    assert sum(la.discount_minor for la in quote.lines) == quote.total_discount_minor
    # Non-negative
    assert quote.total_discount_minor >= 0
    for la in quote.lines:
        assert la.discount_minor >= 0
        assert la.final_minor >= 0
        assert la.original_minor >= 0


@given(
    cart=random_simple_cart(),
    rule_dicts=st.lists(
        st.integers(min_value=0, max_value=4).flatmap(random_rule_dict),
        min_size=0, max_size=4,
    ),
)
@settings(max_examples=300, deadline=None)
def test_bb_at_least_as_good_as_greedy(cart, rule_dicts):
    """B&B total saving >= greedy total saving for any cart."""
    seen_ids = set()
    unique_rules = []
    for d in rule_dicts:
        if d["rule_id"] not in seen_ids:
            seen_ids.add(d["rule_id"])
            unique_rules.append(d)

    rules = [compile_rule(parse_rule(d)) for d in unique_rules]
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    bb = optimize(cands, cart, mode="branch_and_bound")
    g = optimize(cands, cart, mode="greedy")
    assert bb.total_saving_minor >= g.total_saving_minor, (
        f"B&B={bb.total_saving_minor} < greedy={g.total_saving_minor}"
    )


@given(
    cart=random_simple_cart(),
    rule_dicts=st.lists(
        st.integers(min_value=0, max_value=3).flatmap(random_rule_dict),
        min_size=0, max_size=3,
    ),
)
@settings(max_examples=200, deadline=None)
def test_promotion_traces_saving_sum(cart, rule_dicts):
    """Sum of promotion trace savings == total_discount_minor."""
    seen_ids = set()
    unique_rules = []
    for d in rule_dicts:
        if d["rule_id"] not in seen_ids:
            seen_ids.add(d["rule_id"])
            unique_rules.append(d)

    rules = [compile_rule(parse_rule(d)) for d in unique_rules]
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    quote = price_cart(cart, units, result)

    trace_total = sum(p.saving_minor for p in quote.promotions)
    assert trace_total == quote.total_discount_minor
