# Design — Aptos Pricing Engine P3

*Deepika Thota · December 2026*

---

## Assumptions

All money is integer cents throughout; no floats. "Optimal" means maximum total discount, ties broken deterministically. The 30-day uniqueness window is per customer per rule. Advisory locks are PostgreSQL-only; in SQLite (tests) the call is a no-op. The API is stateless except for the shared PostgreSQL connection pool.

---

## The Hard Core: Best-Price Stacking Is a Combinatorial Search

Given a cart with *u* units and *r* applicable rules, `generate_candidates` produces up to *r × u* candidate applications. Picking the best subset is a 0/1 knapsack variant: rules may conflict (non-stackable, same exclusivity group, shared units), and ORDER_THRESHOLD rules have context-dependent value. Greedy is fast but wrong on 8 of 40 hand-crafted golden carts. The spec example (buy-2-get-1 vs 40 % off shirts, $34 vs $40) is a direct instance.

My solution is branch-and-bound (`app/engine/optimizer.py`):

- **Candidate indexing.** `RuleIndex` is an inverted index keyed on `product_id` / `category_id`. For a 30-line cart vs 500 rules it visits only the rules whose targets appear in the cart — typically much less than 500 — in O(cart-lines) time.
- **Component splitting.** Candidates sharing no cart units cannot interact. Solving components independently reduces the search space multiplicatively.
- **Tight bounds.** Greedy runs first to seed the incumbent. Upper bound = sum of remaining item savings + max ORDER_THRESHOLD saving at the most-discounted subtotal reachable. Provably optimistic; verified by a Hypothesis test.
- **Memoization.** Only fully-explored subtrees are cached, keyed on the remaining candidate suffix and ineligible-rule set.
- **Node budget.** `_node_budget=500_000` caps runtime for adversarial inputs; best-found solution returned with `optimal=False`. For 500 rules × 30 lines (≈ 1 013 candidates) B&B finishes in < 50 ms in-process.

---

## Component Diagram

```
Client → nginx :80 → api1 (uvicorn, 6 workers)  ─┐
                  → api2 (uvicorn, 6 workers)  ─┤
                                                  └→ PostgreSQL 16 :5432
migrate (alembic upgrade head, runs before api1/api2 start)
```

---

## Data Model

Three tables (`0001_initial_schema`):

| Table | Key columns |
|---|---|
| `promotion_rules` | `rule_id PK`, `rule_type`, `config JSONB`, `enabled`, `rule_version INT` |
| `quotes` | `id UUID PK`, `customer_id`, `rule_version INT`, `line_allocations JSONB`, `promotions JSONB` |
| `redemption_claims` | `id UUID PK`, `customer_id`, `rule_id`, `status (RESERVED/REDEEMED/RELEASED/EXPIRED)`, timestamps |

`rule_version` on `quotes` allows exact replay: `GET /quotes/{id}/replay` re-prices at the original version.

---

## Consistency Model

**Atomic publish.** `POST /rules/publish` writes all rules in one transaction, single incremented `rule_version`. Mid-publish rule sets never visible.

**Advisory lock for 30-day claims.** `commit_price_cart()` acquires `pg_advisory_xact_lock(hash(customer_id || rule_id))` for each ONCE_PER_30_DAYS rule, sorted by `rule_id` (deadlock prevention). Lock is transaction-scoped. If `has_active_claim()` fails, the engine releases all claims reserved in this round, adds the blocked rule to `ineligible_promo_ids`, and re-runs B&B without it. The loop terminates because each iteration removes at least one rule. The 200-concurrent-redemption harness confirms exactly 1 success.

**Abandoned carts.** A RESERVED claim never redeemed stays RESERVED until a TTL cleanup job (not in P3 scope). Synchronous expiry inside the lock would add a hot-path write per request and was deliberately deferred.

**LRM spread.** `price_cart()` spreads `total_discount_minor` across lines via the Largest Remainder Method: `floor(subtotal_i / total × discount)` per line, then one cent to the lines with the largest remainders. Guarantees `sum(line.discount_minor) == total_discount_minor` exactly. Refunding all lines returns `total_minor` exactly.

---

## Failure Modes

| Failure | Handling |
|---|---|
| DB unreachable | `/ready` → 503; nginx → 502 |
| Duplicate ONCE_PER_30_DAYS | Advisory lock + `has_active_claim` → 409 |
| Node budget exceeded | `optimal=False`; best-found discount returned |
| Invalid rule config | 422 at publish time, never at quote time |
| Advisory lock on SQLite | No-op shim; test suite exercises claim logic |

---

## What Was Deliberately Left Out

Async expiry of RESERVED claims (needs pg_cron / background job); rule editing (publish is append-only); auth (assumed at reverse proxy); cursor pagination; metrics/tracing; multi-currency.

---

## Performance and Next Step

In-process (Python 3.11, no DB): 3-line / 4-rule → p95 0.08 ms; 10-line / 50-rule → p95 1.3 ms; full HTTP via TestClient/SQLite → p95 4.4 ms.

End-to-end load tests (200 concurrent users, nginx → 2 × api containers) showed p95 ≈ 160–300 ms and near-100 % error rates at 200 rps from uvicorn worker pool exhaustion. With `API_WORKERS=2` throughput ceiling is ≈ 40 req/s; raising to 4 halved p50 (82 → 52 ms) but the offered load (~350 req/s) still exceeded capacity. Full numbers: [`docs/PERFORMANCE.md`](PERFORMANCE.md).

Highest-leverage next fix (on branch `perf-wip`, not yet load-tested): cache compiled rule snapshots by version ID (`RuleSnapshot` in `app/api/deps.py`). Currently every request loads and compiles 500 rules from PostgreSQL (≈ 34 ms). With the cache, only the first request per version pays that cost; subsequent requests do one `SELECT max(rule_version)` (< 1 ms). Covered by existing tests; would be load-tested before merging.
