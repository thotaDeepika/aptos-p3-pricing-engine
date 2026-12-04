"""
M10 in-process performance benchmark.

Measures throughput and latency of the pricing engine (optimizer + pricer)
and the full HTTP round-trip via FastAPI TestClient (SQLite in-memory, no PG).

Run:
    python tests/benchmark/bench_engine.py
"""
from __future__ import annotations
import statistics
import time
from typing import Callable

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.api.deps import get_active_rules, get_db
from app.db.models import Base
from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import price_cart
from app.main import app


# ── fixtures ─────────────────────────────────────────────────────────────────

def _rules(*rule_dicts):
    return [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 5, **d}))
        for i, d in enumerate(rule_dicts)
    ]


RULES_TYPICAL = _rules(
    {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
    {"type": "PERCENT_OFF", "product_ids": ["PANTS"], "percent": 15},
    {"type": "BUY_X_GET_Y", "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
     "get_product_ids": ["CAP"], "get_quantity": 1},
    {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10},
)

CART_SMALL = Cart(
    customer_id="BENCH",
    currency="USD",
    visit_count=1,
    lines=(
        CartLine(line_id="L1", product_id="SHIRT", category_id="APP", quantity=1, unit_price_minor=2000),
        CartLine(line_id="L2", product_id="PANTS", category_id="APP", quantity=1, unit_price_minor=3500),
        CartLine(line_id="L3", product_id="CAP",   category_id="ACC", quantity=1, unit_price_minor=800),
    ),
)

CART_LARGE = Cart(
    customer_id="BENCH",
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
    # stackable=True so units accumulate discounts rather than competing — avoids adversarial B&B
    {"type": "PERCENT_OFF", "stackable": True,
     "product_ids": [["SHIRT", "PANTS", "CAP", "BELT", "SHOES"][i % 5]], "percent": 5 + (i % 10)}
    for i in range(50)
])


# ── timing harness ────────────────────────────────────────────────────────────

def _bench(label: str, fn: Callable, n: int = 500) -> dict:
    times: list[float] = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)  # ms

    p50 = statistics.median(times)
    p95 = statistics.quantiles(times, n=100)[94]
    p99 = statistics.quantiles(times, n=100)[98]
    rps = 1000 / p50 if p50 > 0 else float("inf")
    print(
        f"  {label:<45}  "
        f"p50={p50:6.2f}ms  p95={p95:6.2f}ms  p99={p99:6.2f}ms  "
        f"~{rps:,.0f} req/s"
    )
    return {"label": label, "p50": p50, "p95": p95, "p99": p99, "rps": rps, "n": n}


# ── engine benchmarks ─────────────────────────────────────────────────────────

def bench_engine():
    index_typical = RuleIndex(RULES_TYPICAL)
    index_large = RuleIndex(RULES_LARGE)
    units_small = CART_SMALL.expand_units()
    units_large = CART_LARGE.expand_units()

    results = []
    print("\n=== Engine (optimizer + pricer) ===")

    def run_small():
        cands = generate_candidates(CART_SMALL, units_small, index_typical)
        result = optimize(cands, CART_SMALL)
        price_cart(CART_SMALL, units_small, result)

    def run_large():
        cands = generate_candidates(CART_LARGE, units_large, index_large)
        result = optimize(cands, CART_LARGE)
        price_cart(CART_LARGE, units_large, result)

    def run_greedy():
        cands = generate_candidates(CART_SMALL, units_small, index_typical)
        result = optimize(cands, CART_SMALL, mode="greedy")
        price_cart(CART_SMALL, units_small, result)

    results.append(_bench("small cart (3 lines, 4 rules) B&B", run_small, n=500))
    results.append(_bench("large cart (10 lines, 50 rules) B&B", run_large, n=200))
    results.append(_bench("small cart greedy (baseline)", run_greedy, n=500))
    return results


# ── HTTP benchmarks (TestClient, SQLite) ──────────────────────────────────────

def bench_http():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_sess():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_active_rules] = lambda: RULES_TYPICAL
    app.dependency_overrides[get_db] = _get_sess
    client = TestClient(app)

    payload_small = {
        "customer_id": "BENCH",
        "lines": [
            {"line_id": "L1", "product_id": "SHIRT", "category_id": "APP",
             "quantity": 1, "unit_price_minor": 2000},
            {"line_id": "L2", "product_id": "PANTS", "category_id": "APP",
             "quantity": 1, "unit_price_minor": 3500},
        ],
    }

    results = []
    print("\n=== HTTP (TestClient / SQLite) ===")

    def call_quote():
        resp = client.post("/api/v1/quotes", json=payload_small)
        assert resp.status_code == 200

    def call_order():
        resp = client.post("/api/v1/orders", json=payload_small)
        assert resp.status_code == 201

    def call_health():
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200

    results.append(_bench("POST /api/v1/quotes  (no DB write)", call_quote, n=50))
    results.append(_bench("POST /api/v1/orders  (SQLite write)", call_order, n=50))
    results.append(_bench("GET  /api/v1/health  (liveness)", call_health, n=100))

    app.dependency_overrides.clear()
    return results


# ── summary ───────────────────────────────────────────────────────────────────

def main():
    print("Aptos Pricing Engine — M10 Performance Benchmark")
    print("=" * 70)

    engine_results = bench_engine()
    http_results = bench_http()

    all_results = engine_results + http_results
    print("\n=== Summary ===")
    print(f"{'Benchmark':<45}  {'p50 ms':>8}  {'p95 ms':>8}  {'p99 ms':>8}  {'req/s':>10}")
    print("-" * 90)
    for r in all_results:
        print(
            f"  {r['label']:<43}  {r['p50']:>8.2f}  {r['p95']:>8.2f}  {r['p99']:>8.2f}  {r['rps']:>10,.0f}"
        )

    quote_rps = next(r["rps"] for r in http_results if "quotes" in r["label"])
    order_rps = next(r["rps"] for r in http_results if "orders" in r["label"])
    print(f"\nQuote throughput: {quote_rps:,.0f} req/s")
    print(f"Order throughput: {order_rps:,.0f} req/s")

    if quote_rps < 50:
        print("\nWARNING: quote throughput below 50 req/s target")
    else:
        print(f"\nAll targets met. Engine well within SLA for typical carts.")


if __name__ == "__main__":
    main()
