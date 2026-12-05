"""
Golden-cart regression suite loaded from tests/golden/carts.json.

40 cases total — 8 greedy-wrong (B&B finds strictly better than greedy),
32 non-greedy-wrong.  Expected totals come from the brute-force oracle plus
the Aptos worked examples (GW-01: 3400 vs greedy 4000; GC-09: LRM spread
333/333/334; GC-09 refund for line 3 = 666).

NOTE: this is an independently constructed pack, not Aptos's official test
suite.  Cases are labelled GW-xx (greedy-wrong) and GC-xx (non-greedy-wrong).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import price_cart, compute_refund

_JSON = Path(__file__).parent / "carts.json"


def _load() -> list[dict]:
    return json.loads(_JSON.read_text())


def _build_cart(case: dict) -> Cart:
    return Cart(
        customer_id="TEST",
        currency="USD",
        visit_count=case.get("visit_count", 1),
        lines=tuple(
            CartLine(
                line_id=f"L{i+1}",
                product_id=ln["product_id"],
                category_id=ln["category_id"],
                quantity=ln["quantity"],
                unit_price_minor=ln["unit_price_minor"],
            )
            for i, ln in enumerate(case["lines"])
        ),
    )


def _build_rules(case: dict) -> list:
    return [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", **d}))
        for i, d in enumerate(case["rules"])
    ]


# ── parametrized golden test ──────────────────────────────────────────────────

@pytest.mark.parametrize("case", _load(), ids=lambda c: c["id"])
def test_golden_cart(case: dict) -> None:
    """B&B total must equal oracle total for every case."""
    cart = _build_cart(case)
    rules = _build_rules(case)
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))

    result = optimize(cands, cart, mode="branch_and_bound")
    quote = price_cart(cart, units, result)

    # Total discount equals oracle
    assert quote.total_discount_minor == case["oracle_saving"], (
        f"{case['id']} discount: got {quote.total_discount_minor} "
        f"expected {case['oracle_saving']}"
    )
    assert quote.total_minor == case["total_minor"]

    # LRM invariant: allocations must sum exactly to total_discount
    assert sum(la.discount_minor for la in quote.lines) == quote.total_discount_minor, (
        f"{case['id']} LRM sum mismatch"
    )

    # Greedy-wrong flag must match
    greedy_result = optimize(cands, cart, mode="greedy")
    is_wrong = greedy_result.total_saving_minor < result.total_saving_minor
    assert is_wrong == case["greedy_wrong"], (
        f"{case['id']} greedy_wrong flag: got {is_wrong} expected {case['greedy_wrong']}"
    )


# ── Aptos worked example: GW-01 ───────────────────────────────────────────────

def test_aptos_spec_3400_vs_4000() -> None:
    """
    GW-01 — 2 shirts @2000 + 1 cap @1000.
    BXGY priority=10 saves 1000 (greedy picks it → total 4000).
    PERCENT_OFF priority=5 saves 1600 (B&B picks it → total 3400).
    """
    cases = {c["id"]: c for c in _load()}
    case = cases["GW-01"]
    assert case["total_minor"] == 3400
    assert case["greedy_saving"] == 1000  # greedy picks BXGY
    assert case["oracle_saving"] == 1600  # B&B picks PERCENT_OFF
    assert case["greedy_wrong"] is True


# ── Aptos worked example: GC-09 LRM 333/333/334 ──────────────────────────────

def test_lrm_exact_spread_333_334() -> None:
    """
    GC-09 — 3 equal lines @1000, ORDER_THRESHOLD saves exactly 1000.
    LRM allocates [333, 333, 334]; last line's final_minor = 666.
    """
    cases = {c["id"]: c for c in _load()}
    case = cases["GC-09"]
    assert case["line_discounts"] == [333, 333, 334]
    assert case["line_finals"][2] == 666


def test_refund_last_line_666() -> None:
    """
    Returning line 3 of GC-09 must refund exactly 666 (its final_minor).
    compute_refund uses final_minor which is the customer's actual paid amount.
    """
    cases = {c["id"]: c for c in _load()}
    case = cases["GC-09"]
    cart = _build_cart(case)
    rules = _build_rules(case)
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    quote = price_cart(cart, units, result)
    refund = compute_refund(quote, frozenset(["L3"]))
    assert refund == 666, f"expected refund 666, got {refund}"


# ── greedy-wrong count assertion ─────────────────────────────────────────────

def test_exactly_8_greedy_wrong() -> None:
    """The pack must contain exactly 8 greedy-wrong cases."""
    cases = _load()
    gw = [c for c in cases if c["greedy_wrong"]]
    assert len(gw) == 8, f"expected 8 greedy-wrong, got {len(gw)}: {[c['id'] for c in gw]}"


def test_exactly_40_cases() -> None:
    """The pack must contain exactly 40 cases."""
    assert len(_load()) == 40
