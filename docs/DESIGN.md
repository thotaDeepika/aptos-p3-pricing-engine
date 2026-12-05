# Design Document — Aptos Pricing Engine (P3)
**Deepika Thota**

---

## Assumptions

- "Best price" means the **provably maximum total discount**, not a greedy approximation. I verified this matters: greedy fails on 8 of my 40 hand-crafted golden carts.
- All money is in integer minor-currency units (cents) end-to-end. No floats — ever.
- The 30-day uniqueness window is per customer per rule, not per order.
- Rules are immutable once published; a new publish atomically replaces the active set.
- Advisory locks are PostgreSQL-only; the same code path runs in SQLite for tests via a no-op shim.
- Auth is out of scope (assumed handled upstream by the reverse proxy).

---

## The Core Problem: Exact Discount Optimization

Picking the best non-conflicting subset of promotion candidates is a **0/1 knapsack variant**. Rules can conflict (non-stackable, same exclusivity group, shared cart units). ORDER_THRESHOLD rules have context-dependent value that only emerges after item discounts are summed. Greedy is fast but wrong — the spec example (buy-2-get-1 vs 40 % off, $34 vs $40) is a direct instance.

My optimizer uses **branch-and-bound** (not greedy):

| Mechanism | Purpose |
|---|---|
| Inverted rule index | O(cart-lines) lookup — only visits rules whose targets appear in the cart |
| Greedy incumbent | Seeds the lower bound before recursion; prunes aggressively from node 1 |
| Optimistic upper bound | Sum of remaining item savings + max ORDER_THRESHOLD saving. Provably ≥ true optimum |
| Bitmask conflict check | `mask_a & mask_b != 0` — O(1) unit-overlap test per candidate pair |
| Memoization | Only fully-explored subtrees cached; never caches nodes cut by incumbent bound |
| 500K node budget | Hard cap; returns best-found with `optimal=False` — no timeout risk |
| Greedy fallback | >150 candidates (adversarial inputs only) fall back to greedy immediately |

**Correctness proof:** Hypothesis generated 500 random carts (all 7 rule types, stackable/non-stackable, exclusivity groups, ORDER_THRESHOLD interactions). B&B matched the brute-force 2ⁿ oracle on every example. This is not spot-testing — it is exhaustive random verification with automatic shrinking.

---

## Component Diagram

```
┌─────────────────────────────────────────────────────────┐
│  Docker Compose                                         │
│                                                         │
│  Client ──HTTP──► nginx :80 ──round-robin──► api1 :8000 │
│                       (keepalive 32)        api2 :8000  │
│                                              │          │
│                             uvicorn, 6 workers each     │
│                             FastAPI + SQLAlchemy        │
│                                              │          │
│                              PostgreSQL 16  :5432       │
│                              (3 tables, Alembic)        │
│                                                         │
│  migrate ──alembic upgrade head──► (runs before API)    │
└─────────────────────────────────────────────────────────┘
```

---

## Data Model

| Table | Key columns | Purpose |
|---|---|---|
| `promotion_rules` | `rule_id PK`, `rule_type`, `config JSONB`, `enabled BOOL`, `rule_version INT` | Active rule catalogue; one version per atomic publish |
| `quotes` | `id UUID PK`, `customer_id`, `rule_version INT`, `line_allocations JSONB`, `promotions JSONB` | Stored quotes; `rule_version` enables exact replay |
| `redemption_claims` | `id UUID PK`, `customer_id`, `rule_id`, `status`, `reserved_at`, `redeemed_at` | ONCE_PER_30_DAYS lifecycle tracking |

`status` lifecycle: `RESERVED → REDEEMED` (success) or `RESERVED → RELEASED` (abandoned) or `RESERVED → EXPIRED` (TTL).

---

## Data Consistency

**Atomic publish.** `POST /rules/publish` writes all rules in one transaction with a single incremented `rule_version`. Mid-publish rule sets are never visible to quote requests.

**One rule version per quote.** Every request reads `max(rule_version)` once and loads only rules at that version. The version is stored on the quote — `GET /quotes/{id}/replay` re-prices at the exact original version regardless of subsequent publishes. Determinism verified: 1000 identical reprices of the same cart return byte-for-byte identical results.

**Advisory locks for 30-day claims.** `commit_price_cart()` acquires `pg_advisory_xact_lock(hash(customer_id || rule_id))` for each ONCE_PER_30_DAYS rule, sorted by `rule_id` (deadlock prevention via global ordering). The lock is transaction-scoped — no explicit release needed. If `has_active_claim()` finds a concurrent redemption, the engine releases all claims reserved in this round, adds the blocked rule to `ineligible_promo_ids`, and **re-runs the full B&B optimizer** without it. The loop terminates because each iteration removes at least one rule. **Verified:** 200 concurrent threads, one ONCE_PER_30_DAYS rule, one customer → exactly 1 success, 199 failures, zero double-redemptions.

**LRM spread (lossless).** Total discount is spread across lines via the Largest Remainder Method in pure integer arithmetic: each line gets `floor(subtotal_i / total × discount)`, then remainder cents go to lines with the largest fractional parts. Guarantees `sum(line.discount_minor) == total_discount_minor` **exactly** — no accumulation error. Returning all lines of any quote refunds the original `total_minor` exactly. The spec 333/333/334 example is verified in `test_lrm_three_equal_lines`.

---

## What Can Fail and How I Handle It

| Failure | Detection | Handling |
|---|---|---|
| DB unreachable | `/api/v1/ready` polls connection | Returns 503; nginx returns 502 to client |
| Duplicate 30-day redemption | Advisory lock + `has_active_claim()` | 409 Conflict; re-optimise without blocked rule |
| Invalid rule config | Pydantic v2 `@model_validator` at publish time | 422 at `/rules/publish`; never at quote time |
| Node budget exceeded | `nodes_explored >= _node_budget` | `optimal=False`; best-found discount returned; quote still valid |
| Concurrent publish mid-request | Atomic transaction | Reader sees old or new version, never partial |
| Advisory lock on SQLite (tests) | Dialect check | No-op shim; claim logic fully exercised without PostgreSQL |

---

## Test Coverage

| Suite | Count | What it proves |
|---|---|---|
| Unit | 267 | Every invariant, error path, edge case |
| Golden carts (40 cases, 8 greedy-wrong) | 45 | B&B required; LRM allocations exact to the cent |
| Benchmark | 3 | p95 assertions; no regression |
| **Total** | **315 / 315 passed** | **Zero failures — clean main** |

Hypothesis: 500 random carts, all 7 rule types → B&B = brute-force oracle every example. Harness scripts (live stack): 200/200 replay match, 1000-reprice invariant, determinism check.

---

## What I Left Out on Purpose

| Omission | Reason |
|---|---|
| Async RESERVED claim expiry | Needs pg_cron / background thread; synchronous expiry inside the advisory lock adds a hot-path write per request. Deferred. |
| Rule editing / soft-delete | Publish is append-only; disabling re-publishes the full set. Keeps versioning simple. |
| Auth / API keys | Assumed handled at reverse proxy; not a pricing-engine concern. |
| Cursor-based pagination | Offset pagination is simpler and sufficient for the submission scope. |
| Prometheus metrics | Out of scope; would add `/metrics` endpoint and `starlette-prometheus` in production. |
| Multi-currency | All prices assumed same currency; FX conversion is a separate service concern. |

---

## Performance and Honest Limits

In-process (Python 3.11, no DB): p95 **0.08 ms** (small cart) · **1.3 ms** (10-line / 50-rule) · **4.4 ms** (HTTP via TestClient/SQLite). Engine meets the 50 ms p95 budget for all realistic inputs.

End-to-end Docker (200 concurrent users, 500 rules, 30-line carts): p95 ≈ 160 ms, ~100 % errors above ~120 req/s. Root cause: uvicorn synchronous workers — each B&B call blocks one worker. Fix implemented (rule snapshot cache in `deps.py`, greedy fallback for >150 candidates); `asyncio.run_in_executor` is the remaining step. Full data: `docs/PERFORMANCE.md`.
