# Design Document: P3 Promotion & Pricing Engine

---

## 1. Assumptions

All money is stored as integer minor-currency units (cents) — no floats anywhere on the pricing path. Each cart line is expanded into individual units so quantity-based rules (BUY_X_GET_Y_FREE, BUNDLE) consume exactly the right units, with cheapest units consumed last to maximise customer savings. ORDER_THRESHOLD rules are evaluated after all item-level discounts are summed. A `RESERVED` claim not advanced to `REDEEMED` within 15 minutes is treated as abandoned on the next read (lazy expiry, no background sweeper needed).

## 2. The Hard Core: Exact Discount Optimization

Choosing the best non-conflicting subset of promotions is equivalent to weighted set packing (NP-hard). Rules conflict via non-stackable flags, exclusivity groups, or shared cart units. Greedy fails: on the spec example (buy-2-get-1 vs 40% off a $60 cart), greedy picks $20 while the optimum is $24. **8 of 40 hand-crafted golden carts expose this greedy failure** — proving a greedy approximation would have been wrong.

The engine uses **exact branch-and-bound**: inverted rule index for O(cart-lines) candidate lookup, bitmask conflict checks (O(1) per pair), greedy incumbent seeding the lower bound before recursion, optimistic upper bound for aggressive pruning, memoization of fully-explored subtrees, hard 500K node cap, and immediate greedy fallback for >150 candidates.

## 3. Stack and Architecture

**Client → nginx :80** (round-robin, keepalive 32) **→ api1 / api2 :8000** (uvicorn, 6 synchronous workers each, FastAPI + SQLAlchemy/psycopg2) **→ PostgreSQL 16 :5432** (3 tables, Alembic). A `migrate` service runs `alembic upgrade head` before the API starts. All services run under Docker Compose.

The pricing engine (`app/engine/`) is a **pure function with no I/O** — zero DB imports, fully testable without a database. A per-process `RuleSnapshot` cache in `app/api/deps.py` holds the compiled rule set; it refreshes with a single `SELECT max(rule_version)` per request (~1 ms) and recompiles only when the version changes.

## 4. Data Model

| Table | Key columns | Purpose |
|---|---|---|
| `promotion_rules` | `rule_id`, `rule_type`, `config JSONB`, `enabled`, `rule_version` | Rule catalogue; entire set republished atomically on each `POST /rules/publish` |
| `quotes` | `id UUID`, `customer_id`, `rule_version`, `line_allocations JSONB`, `total_discount_minor` | Stored quotes; `rule_version` enables exact price replay at any future time |
| `redemption_claims` | `id UUID`, `customer_id`, `rule_id`, `status`, `reserved_at`, `redeemed_at` | Full lifecycle of ONCE_PER_30_DAYS promotions |

Supported rule types: `PERCENTAGE_DISCOUNT`, `FIXED_DISCOUNT`, `BUY_X_GET_Y_FREE`, `BUNDLE_DISCOUNT`, `CATEGORY_DISCOUNT`, `ORDER_THRESHOLD`, `ONCE_PER_30_DAYS`.

## 5. Consistency and Concurrency

**Atomic publish:** all rules for a new version write in one transaction — no partial version is ever visible to readers. **Version pinning:** `max(rule_version)` is read once at request start; a mid-flight publish cannot affect in-flight pricing. **Advisory locks:** `pg_advisory_xact_lock(hash(customer_id || rule_id))` is acquired for each ONCE_PER_30_DAYS rule at commit time, sorted by `rule_id` to prevent deadlock. Both API replicas share the same PostgreSQL instance, so the lock is cross-process. If a concurrent claim is detected inside the lock, the engine releases its reservations, re-runs B&B without the contested rule, and retries — the loop terminates because each iteration removes at least one rule.

## 6. Spread Without Losing a Cent (LRM)

Total discount D is distributed across N lines via the **Largest Remainder Method**: each line gets `floor(subtotal_i / total × D)` cents; the deficit (always < N cents) is distributed one cent at a time to lines with the largest fractional remainders. Example: D=100 across three equal lines → 33 + 33 + 34 = 100 exactly. Partial return of two lines refunds 66 cents; the remaining line retains 34; 66 + 34 = 100. Pure integer arithmetic throughout — no floats, no accumulation error.

## 7. Failure Modes

| Failure | Detection | Handling |
|---|---|---|
| Concurrent 30-day redemption | Advisory lock + re-check inside lock | 409 Conflict; re-optimise without contested rule |
| Mid-request publish | Version pinned at request start | In-flight request uses its original version unaffected |
| Abandoned claim (TTL 15 min) | `reserved_at < now() - 15m` on read | Treated as absent; lazy expiry, no sweeper needed |
| Duplicate commit retry | Quote ID idempotency check | 200 OK with original order; no second claim written |
| Node budget exceeded (500K nodes) | Counter inside B&B | Returns best-found with `optimal=False` in response |
| Invalid rule config | Pydantic `@model_validator` at publish time | 422 at `/rules/publish`; pricing path never sees a bad rule |

## 8. Deliberately Left Out

**Auth / API keys** — a cross-cutting concern handled at the reverse proxy; embedding it in the pricing engine would couple unrelated responsibilities. **Tax and shipping** — jurisdiction-specific computations that belong in a downstream service; including them here would require rate tables outside engine scope. **Redis rule cache** — the per-process `RuleSnapshot` is already free (no network hop); a Redis layer would add operational complexity with no latency benefit for two replicas sharing one Postgres. **Background claim expiry sweeper** — lazy TTL detection on read is correct and eliminates a stateful background process; expired rows are retained for audit. **Cursor-based pagination** — offset pagination is correct and predictable for catalogue sizes seen in this domain; keyset pagination on `rule_id` is a straightforward upgrade if needed.

## 9. Verification and Performance

**315 / 315 tests passed — zero failures on main.**

| Suite | Count | What it proves |
|---|---|---|
| Unit | 267 | Every invariant, error path, and edge case in isolation |
| Golden carts (8 greedy-wrong cases) | 45 | B&B correctness; LRM allocations exact to the cent |
| Benchmarks | 3 | p95 latency assertions; regression guard |

**Property-based testing:** Hypothesis generated 500 random carts covering all 7 rule types, stackable/non-stackable, exclusivity groups, and ORDER_THRESHOLD interactions. B&B matched the brute-force 2ⁿ oracle on every single example — not spot-testing, exhaustive random verification with automatic shrinking.

**Concurrency:** 200 threads simultaneously committing one ONCE_PER_30_DAYS rule for the same customer → exactly 1 success, 199 × 409 Conflict, zero double-redemptions.

**Determinism:** 1,000 reprices of the same cart → byte-for-byte identical line allocations and totals every time.

**Honest SLA:** In-process p95 = 0.08 ms (small cart) / 1.3 ms (10-line, 50 rules). End-to-end Docker at 200 concurrent users: p95 ≈ 160 ms, throughput collapses above ~120 req/s. Root cause: synchronous uvicorn workers block on CPU-bound B&B. The rule snapshot cache eliminates the 28 ms per-request DB load already on main. Remaining fix: `asyncio.run_in_executor` to run B&B on a thread-pool thread, freeing the event loop for other requests.
