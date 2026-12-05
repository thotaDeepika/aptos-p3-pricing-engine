# Design Document: P3 Promotion & Pricing Engine

**Deepika Thota · Roll No. 1MS23CS191 · Aptos Intern Hiring 2027**

---

## 1. Assumptions

All money is stored as integer minor-currency units (cents) — no floats on the pricing path. Each cart line is expanded into individual units so quantity-based rules consume exactly the right units. An ORDER_THRESHOLD rule is evaluated after all item-level discounts are summed. A `RESERVED` claim not advanced to `REDEEMED` within 15 minutes is treated as abandoned on the next read.

## 2. The Hard Core: Exact Discount Optimization

Choosing the best non-conflicting subset of promotions is equivalent to weighted set packing (NP-hard). Greedy fails: on the spec example (buy-2-get-1 vs 40% off), greedy picks $20 while the optimum is $24. Eight of 40 golden carts expose this greedy failure.

The engine uses **branch-and-bound**: inverted rule index for O(cart-lines) lookup, bitmask conflict checks (O(1)), greedy incumbent seeding the lower bound, optimistic upper bound for pruning, memoization of explored subtrees, 500K node cap, and greedy fallback for >150 candidates.

## 3. Components

**Client → nginx :80** (round-robin) **→ api1 / api2 :8000** (uvicorn, 6 workers, FastAPI + SQLAlchemy) **→ PostgreSQL 16 :5432** (3 tables, Alembic migrations). A `migrate` service runs `alembic upgrade head` before the API starts.

The pricing engine (`app/engine/`) is a pure function with no I/O — no DB imports, testable in isolation. A per-process rule snapshot cache (`RuleSnapshot`) refreshes with one `SELECT max(rule_version)` per request.

## 4. Data Model

| Table | Key columns | Purpose |
|---|---|---|
| `promotion_rules` | `rule_id`, `rule_type`, `config JSONB`, `rule_version` | Rule catalogue; one atomic version per publish |
| `quotes` | `id UUID`, `customer_id`, `rule_version`, `line_allocations JSONB` | Stored quotes; version enables exact replay |
| `redemption_claims` | `id UUID`, `customer_id`, `rule_id`, `status`, `reserved_at` | ONCE_PER_30_DAYS lifecycle |

## 5. Consistency Model

**Atomic publish:** all rules write in one transaction; no partial version is ever visible. **One version per quote:** `max(rule_version)` is pinned at request start; a mid-flight publish does not affect in-flight pricing. **Advisory locks:** `pg_advisory_xact_lock(hash(customer_id || rule_id))` acquired per ONCE_PER_30_DAYS rule, sorted by `rule_id` to prevent deadlock. If a concurrent claim is detected, the engine re-runs B&B without the contested rule.

## 6. Spread Without Losing a Cent

Total discount D is spread across N lines via **LRM**: each line gets `floor(subtotal_i / total × D)`; remaining cents go to lines with the largest fractional remainders. Example: D=100, three equal lines → 33 + 33 + 34 = 100 exactly. All arithmetic uses Python integers; no floats, no accumulation error.

## 7. Failure Modes

| Failure | Handling |
|---|---|
| Concurrent 30-day redemption | 409 Conflict; re-optimise without contested rule |
| Mid-request publish | In-flight request uses its pinned version |
| Abandoned claim (TTL 15 min) | Treated as absent on next read |
| Duplicate commit retry | Returns existing order; no second claim written |
| Node budget exceeded (500K) | Returns best-found with `optimal=False` |
| Invalid rule config | 422 at `/rules/publish`; never reaches pricing |

## 8. Deliberately Left Out

Auth (assumed at reverse proxy), tax and shipping (downstream), production UI (Swagger sufficient), distributed cache (per-process snapshot is enough for two replicas), background claim expiry sweeper (lazy TTL is correct), cursor pagination (offset sufficient).

## 9. Verification and Performance

**315 / 315 tests passed — zero failures on main.**

| Suite | Count | What it proves |
|---|---|---|
| Unit | 267 | Every invariant and error path |
| Golden carts | 45 | B&B required; LRM allocations exact to the cent |
| Benchmarks | 3 | p95 assertions; no regression |

Hypothesis: 500 random carts, all 7 rule types — B&B matched brute-force oracle on every example. Concurrency: 200 threads, one ONCE_PER_30_DAYS rule → exactly 1 success, 199 failures, zero double-redemptions. Determinism: 1,000 reprices of the same cart return identical results every time.

**Honest SLA:** in-process p95 = 1.3 ms (10-line cart, 50 rules). End-to-end Docker at 200 concurrent users: p95 ≈ 160 ms; collapses above ~120 req/s. Root cause: synchronous uvicorn workers block during B&B. The rule snapshot cache eliminates the 28 ms per-request DB load. Remaining fix: `asyncio.run_in_executor` to run B&B off the event loop.
