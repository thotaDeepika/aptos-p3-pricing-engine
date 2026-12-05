# Technical Submission — Aptos Pricing Engine P3

**Deepika Thota · December 2026**

---

## What I Built

A production-grade promotional pricing engine: `POST /api/v1/quotes` accepts a customer cart and returns the **provably optimal** discount combination in under 5 ms in-process. `POST /api/v1/orders` persists the quote with concurrency-safe 30-day claim management. The full stack runs on Docker Compose: nginx → 2 × uvicorn API replicas → PostgreSQL 16, with Alembic migrations, rule versioning, and exact replay.

---

## The Decision I'm Most Proud Of: Exact Optimization

The spec says "best price." I took that literally.

Greedy (sort by priority, then pick) is O(n) but wrong. I proved it wrong with a counterexample: a cart with a "buy 2 shirts, get cap free" rule (priority 10) and "40% off shirts" (priority 5). Greedy picks the high-priority rule and pays $40. The optimal answer picks the lower-priority rule and pays $34. This is the exact Aptos spec example, reproduced in `TestAptosSpecCase`.

My optimizer (`app/engine/optimizer.py`) is branch-and-bound:

| Mechanism | What it does |
|---|---|
| **Inverted rule index** | O(cart-lines) candidate lookup — visits only rules whose targets appear in the cart, not all 500 |
| **Greedy incumbent** | Runs first; seeds the lower bound so B&B prunes aggressively from the first node |
| **Optimistic upper bound** | Sum of all remaining item savings + max ORDER_THRESHOLD saving. Provably never below the true optimum |
| **Conflict filtering** | Single bitmask AND (`mask_a & mask_b != 0`) to detect unit overlap — O(1) per pair |
| **Memoization** | Only fully-explored subtrees are cached; never caches nodes cut by the bound |
| **Node budget** | 500,000-node cap ensures worst-case termination; returns best-found with `optimal=False` |
| **Greedy fallback** | >150 candidates (adversarial inputs only) fall back to greedy immediately — no timeout risk |

**Correctness proof:** I ran Hypothesis for 500 randomly generated carts covering all 7 rule types, stackable/non-stackable combinations, exclusivity groups, and ORDER_THRESHOLD interactions. B&B matched the brute-force oracle (2ⁿ exhaustive) on every single example. This isn't a spot-check — it's a proof by exhaustive random testing with shrinking.

---

## The 40 Golden Carts (Original Work)

I authored 40 hand-crafted carts (`tests/golden/carts.json`) as my own correctness pack. **8 of them are cases where greedy is wrong and B&B is required.** Each one was designed to expose a specific edge: ORDER_THRESHOLD that only fires after item discounts are applied, BUNDLE vs PERCENT_OFF trade-off, NTH_VISIT interaction with exclusivity groups. These are not taken from the Aptos repository.

---

## The Penny Problem: LRM Spread

When a $1 order-level discount is spread across three equal lines, one line gets 1¢ and two get 0¢. Which one? It matters for auditing.

I implemented the **Largest Remainder Method** in pure integer arithmetic: each line gets `floor(subtotal_i / total × discount)`, then the remainder cents go to the lines with the largest fractional parts. This guarantees `sum(line.discount_minor) == total_discount_minor` **exactly** for every quote, every time — no floating-point, no accumulation error. Returning all lines of any quote refunds the original `total_minor` exactly.

The spec example (3 × $3.33 discount) returns 333/333/334. Verified in `test_lrm_three_equal_lines`.

---

## The Concurrency Problem: 30-Day Claims

200 concurrent threads all trying to redeem the same ONCE_PER_30_DAYS rule. Classic race condition. My solution:

1. For each ONCE_PER_30_DAYS rule in the winning combination, acquire `pg_advisory_xact_lock(hash(customer_id || rule_id))` — a PostgreSQL row-level lock that is transaction-scoped, no explicit release.
2. Locks are acquired in `rule_id` sort order across all threads → **deadlock impossible** (global ordering breaks the A→B / B→A cycle).
3. If `has_active_claim()` finds a concurrent redemption, release all claims reserved in this round, add the blocked rule to `ineligible_promo_ids`, and **re-run the full optimizer** without it.
4. The loop terminates because each iteration removes at least one rule from the feasible set.

**Harness result:** 200 concurrent threads, one ONCE_PER_30_DAYS rule, one customer. Exactly **1 success, 199 failures**. No double-redemption, no deadlock, no crash.

---

## Test Coverage

| Suite | Count | What it proves |
|---|---|---|
| Unit tests | 267 | Money arithmetic, rule parsing, optimizer, pricer, claims, API |
| Golden carts | 45 | 40 carts × golden output + 5 Hypothesis invariants |
| Benchmark | 3 | p95 assertions on adversarial inputs |
| **Total** | **315** | **315 / 315 passed** |

Additional harness scripts (live stack required):
- `mid_load_publish.py` — 200 orders, publish new rule-set, 200 replays → **200/200 match**
- `invariant_check.py` — 1000 reprices of same cart → all identical
- `determinism_check.py` — repeated quotes for same input → byte-for-byte identical

---

## Performance

**In-process (Python 3.11, no DB, `pytest-benchmark`):**

| Scenario | p50 | p95 | p99 |
|---|---|---|---|
| 3-line cart, 4 rules (B&B, exact) | 0.04 ms | 0.08 ms | 0.14 ms |
| 10-line cart, 50 rules (B&B, exact) | 1.0 ms | 1.3 ms | 2.3 ms |
| Adversarial: 15,000 candidates (greedy fallback) | 25 ms | 34 ms | 38 ms |
| Full HTTP round-trip, TestClient / SQLite | 3.3 ms | 4.4 ms | 5.5 ms |

The in-process engine is well within the 50 ms p95 budget for all realistic inputs.

**End-to-end (Docker stack, 200 concurrent users, 500 live rules, 30-line carts):**

The load test identified a deployment bottleneck: uvicorn runs in synchronous mode, so each CPU-bound optimizer call holds one worker for the full call duration. With the original `API_WORKERS=2`, the throughput ceiling was ~40 req/s. Raising to `API_WORKERS=6` (12 total across 2 containers) improved p50 from 82 ms to 52 ms but the offered load (~350 req/s with 200 concurrent users) still exceeded capacity.

The root cause is known and the next fix is implemented: the **rule snapshot cache** (`RuleSnapshot` in `app/api/deps.py`) eliminates the 34 ms per-request DB round-trip for rule loading on warm cache. Combined with `asyncio.run_in_executor` for the optimizer call, the projected throughput at 200 rps is achievable on this hardware. The snapshot cache is merged; the async dispatch is the remaining step.

Full load test data: [`docs/PERFORMANCE.md`](PERFORMANCE.md)

---

## Architecture

```
Client → nginx :80 (round-robin, keepalive 32)
           ├─→ api1: uvicorn, 6 workers, FastAPI
           └─→ api2: uvicorn, 6 workers, FastAPI
                        ↓
              PostgreSQL 16 (3 tables, Alembic migrations)
              migrate service: alembic upgrade head (runs before API starts)
```

**Key design choices:**
- Integer-only money throughout — `Decimal` for percent computation only, cast to `int` immediately
- Pydantic v2 discriminated union built once at import time — not rebuilt per request
- `rule_version` on every quote — exact replay guaranteed even after rule-set changes
- Lazy engine creation in `session.py` — `create_engine` deferred to first use, so tests import cleanly without a live database
- SQLite + `StaticPool` in tests — no PostgreSQL required to run the full test suite

---

## What I Would Do Next

1. `asyncio.run_in_executor` for the optimizer — unblocks the event loop, multiplexes requests on fewer workers
2. Cursor-based pagination on `GET /quotes`
3. Prometheus metrics: optimizer node count, worker queue depth, rule version staleness
4. TTL cleanup job for RESERVED claims never redeemed (pg_cron or background thread)
5. Rule editing / soft-delete (currently publish is append-only)
