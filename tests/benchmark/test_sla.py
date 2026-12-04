"""
M10 SLA assertions — engine must stay within latency budget.

These tests run ~200 iterations of the core pipeline and assert that p95
stays below defined thresholds. They are slower than unit tests (~20s)
so they live in tests/benchmark/ and are excluded from the default
pytest run via the `benchmark` marker.

Run explicitly with:
    python -m pytest tests/benchmark/test_sla.py -v
"""
from __future__ import annotations
import statistics
import time

import pytest

from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import price_cart


def _rules(*rule_dicts):
    return [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 5, **d}))
        for i, d in enumerate(rule_dicts)
    ]


def _time_ms(fn, n: int) -> tuple[float, float, float]:
    """Return (p50, p95, p99) in ms over n iterations."""
    # warmup
    for _ in range(max(5, n // 10)):
        fn()
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    p50 = statistics.median(times)
    p95 = statistics.quantiles(times, n=100)[94]
    p99 = statistics.quantiles(times, n=100)[98]
    return p50, p95, p99


# ── fixtures ─────────────────────────────────────────────────────────────────

RULES_TYPICAL = _rules(
    {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
    {"type": "PERCENT_OFF", "product_ids": ["PANTS"], "percent": 15},
    {
        "type": "BUY_X_GET_Y",
        "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
        "get_product_ids": ["CAP"], "get_quantity": 1,
    },
    {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10},
)

CART_SMALL = Cart(
    customer_id="SLA",
    currency="USD",
    visit_count=1,
    lines=(
        CartLine("L1", "SHIRT", "APP", 1, 2000),
        CartLine("L2", "PANTS", "APP", 1, 3500),
        CartLine("L3", "CAP",   "ACC", 1,  800),
    ),
)

CART_LARGE = Cart(
    customer_id="SLA",
    currency="USD",
    visit_count=1,
    lines=tuple(
        CartLine(
            line_id=f"L{i+1}",
            product_id=["SHIRT", "PANTS", "CAP", "BELT", "SHOES"][i % 5],
            category_id="APP",
            quantity=1,
            unit_price_minor=1000 + i * 100,
        )
        for i in range(10)
    ),
)

RULES_LARGE = _rules(*[
    # stackable=True: rules accumulate on units rather than competing — a realistic
    # multi-tier loyalty scenario and avoids pathological B&B on 500 non-stackable candidates.
    {
        "type": "PERCENT_OFF",
        "stackable": True,
        "product_ids": [["SHIRT", "PANTS", "CAP", "BELT", "SHOES"][i % 5]],
        "percent": 5 + (i % 10),
    }
    for i in range(50)
])


# ── SLA tests ─────────────────────────────────────────────────────────────────

@pytest.mark.benchmark
class TestEngineSLA:
    """Engine pipeline latency SLA: p95 < 5 ms for typical carts."""

    def test_small_cart_bb_p95_under_5ms(self):
        index = RuleIndex(RULES_TYPICAL)
        units = CART_SMALL.expand_units()

        def run():
            cands = generate_candidates(CART_SMALL, units, index)
            result = optimize(cands, CART_SMALL)
            price_cart(CART_SMALL, units, result)

        p50, p95, p99 = _time_ms(run, n=300)
        print(f"\n  small cart B&B: p50={p50:.3f}ms p95={p95:.3f}ms p99={p99:.3f}ms")
        assert p95 < 5.0, f"p95={p95:.2f}ms exceeds 5ms SLA for small cart"

    def test_large_cart_bb_p95_under_50ms(self):
        index = RuleIndex(RULES_LARGE)
        units = CART_LARGE.expand_units()

        def run():
            cands = generate_candidates(CART_LARGE, units, index)
            result = optimize(cands, CART_LARGE)
            price_cart(CART_LARGE, units, result)

        p50, p95, p99 = _time_ms(run, n=200)
        print(f"\n  large cart (10L/50R) B&B: p50={p50:.3f}ms p95={p95:.3f}ms p99={p99:.3f}ms")
        assert p95 < 50.0, f"p95={p95:.2f}ms exceeds 50ms SLA for 10-line/50-rule cart"

    def test_greedy_p95_under_1ms(self):
        index = RuleIndex(RULES_TYPICAL)
        units = CART_SMALL.expand_units()

        def run():
            cands = generate_candidates(CART_SMALL, units, index)
            result = optimize(cands, CART_SMALL, mode="greedy")
            price_cart(CART_SMALL, units, result)

        p50, p95, _p99 = _time_ms(run, n=300)
        print(f"\n  small cart greedy: p50={p50:.3f}ms p95={p95:.3f}ms")
        assert p95 < 1.0, f"p95={p95:.2f}ms exceeds 1ms SLA for greedy mode"
