# DESIGN — System Architecture and Key Decisions

---

## Overview

The Aptos Pricing Engine is a FastAPI microservice that evaluates promotional rules against shopping carts and returns optimal quotes. It is built around three invariants:

1. **Correctness** — the discount combination returned is provably optimal (not greedy-approximate).
2. **Losslessness** — `sum(line.discount_minor) == total_discount_minor` exactly, for every quote.
3. **Fairness** — a customer who abandons a cart (RELEASED) or whose hold expires (EXPIRED) is not penalized against their 30-day usage limit.

---

## Domain Layer (`app/domain/`)

### Integer-only money

All prices and discounts are stored as `int` in minor currency units (cents). `percent_off` uses `Decimal` with `ROUND_HALF_UP` and immediately casts to `int`. Float arithmetic is never used for money.

### Immutable value objects

`Cart`, `CartLine`, and `CartUnit` are `@dataclass(frozen=True)`. Immutability allows the optimizer to pass cart references across threads and to memoize subproblem solutions without defensive copies.

### Pydantic v2 discriminated union

All 7 rule types share one `TypeAdapter[PromotionRule]` built once at import time (not rebuilt per request). The `type` field is the discriminator. Each subclass's `@model_validator(mode="after")` validates invariants at rule-load time, never at quote time.

---

## Engine Pipeline (`app/engine/`)

```
Cart + Rules
    │
    ▼
compile_rule()       ← Pydantic model → CompiledRule (frozen dataclass, frozenset fields)
    │
    ▼
RuleIndex            ← inverted index: product_id/category_id → [CompiledRule]
    │
    ▼
generate_candidates()← per-rule, per-applicable-unit CandidateApplication objects
    │
    ▼
optimize()           ← branch-and-bound (or greedy / brute-force)
    │
    ▼
price_cart()         ← LRM spread → Quote with LineAllocation + PromotionTrace
```

### Candidate generation

`generate_candidates()` uses `RuleIndex` to visit only the products/categories present in the cart, not all rules. For BXGY rules, the canonical approach generates O(n/X) candidates by advancing a shared `used` set rather than enumerating all C(n,X) buy-unit combinations, preventing a combinatorial explosion.

ORDER_THRESHOLD candidates carry `saving_minor=0`; their actual value is computed at combination-evaluation time against the post-item-discount subtotal.

### Branch-and-Bound optimizer

The B&B optimizer:
- Builds a greedy incumbent first (priority-then-saving sort) for a tight initial lower bound.
- Uses an optimistic upper bound = sum(remaining item savings) + max(ORDER_THRESHOLD saving at the most-discounted possible subtotal).
- Prunes branches where `current_saving + upper_bound(remaining) ≤ best_saving`.
- Memoizes only fully-explored subtrees (never caches nodes cut by the incumbent bound).
- Is deterministic: tie-breaking via `(saving, suffix_selection_tuple)` sort.
- Accepts a `_node_budget` parameter that caps runtime for adversarial inputs.

Correctness verified against a brute-force oracle on 500 Hypothesis random carts (all 7 rule types).

---

## Quote Generation: LRM Spread (`app/engine/pricer.py`)

The **Largest Remainder Method** allocates `total_discount_minor` across lines proportional to their subtotals using pure integer arithmetic:

1. Each line gets `floor(subtotal_i / total_subtotal × total_discount)`.
2. The remainder `total_discount - sum(floors)` is distributed one cent at a time to the lines with the largest fractional parts; ties break toward the last (highest-index) line.

This guarantees `sum(line.discount_minor) == total_discount_minor` exactly, with no floating-point rounding artifacts. It is tested at the penny level (e.g., 1-cent discount on three equal lines → [0, 0, 1]).

---

## Persistence (`app/db/`)

### Schema

Three tables in one Alembic migration (`0001_initial_schema`):

| Table | Purpose |
|---|---|
| `promotion_rules` | Rule definitions; `config` JSON column holds rule-type-specific fields |
| `quotes` | Stored quotes with `line_allocations` and `promotions` as JSON |
| `redemption_claims` | ONCE_PER_30_DAYS lifecycle tracking |

### Cross-dialect compatibility

Python-side `default=_now` works with SQLite (tests); SQL `server_default=text("now()")` works with PostgreSQL (production). The two coexist: ORM inserts use the Python default, raw SQL uses the server function.

### Lazy engine creation

`app/db/session.py` defers `create_engine()` to first use. The bare `postgresql://` scheme is normalized to `postgresql+psycopg2://` to prevent SQLAlchemy 2.1+ from defaulting to the psycopg v3 driver (not installed).

---

## Concurrency (`app/services/commit_pricer.py`)

### Advisory lock

`commit_price_cart()` acquires `pg_advisory_xact_lock(hash(customer_id || rule_id))` before checking `has_active_claim()`. The lock is transaction-scoped — no explicit unlock needed. On SQLite (tests), the advisory lock is a no-op.

### Deadlock prevention

ONCE_PER_30_DAYS rules are sorted by `rule_id` before lock acquisition. If two concurrent requests for the same customer want rules [R001, R002], they always acquire R001 first, eliminating the A→B / B→A deadlock.

### Re-optimization on blocked claim

If a claim fails (already redeemed by a concurrent request), the engine:
1. Releases any claims reserved in this round.
2. Adds the blocked rule to `ineligible_promo_ids`.
3. Re-runs the full B&B optimizer without that rule.

This loop terminates because each iteration eliminates at least one rule from the feasible set.

---

## API (`app/api/`)

### Dependency injection

`get_active_rules` and `get_db` are FastAPI dependencies injected via `Depends()`. All 14 API tests override both with `app.dependency_overrides` — no PostgreSQL required for the test suite.

### SQLite in tests

FastAPI routes run in a thread pool via anyio. SQLite in-memory databases are per-connection; different threads get different empty databases. `StaticPool` forces all sessions to share one underlying connection, ensuring the tables created by `create_all` are visible to route handlers.

---

## Testing Strategy

| Layer | Test file | What it proves |
|---|---|---|
| Money arithmetic | `test_money.py` | LRM correctness, percent_off rounding |
| Rule parsing | `test_rules.py` | All 7 types, validation errors |
| Cart + units | `test_cart.py` | expand_units, subtotal |
| Candidates | `test_candidates.py` | Per-type candidate counts, BXGY canonicality |
| Optimizer | `test_optimizer.py`, `test_optimizer_m4.py` | B&B=oracle, greedy-wrong counter-example, determinism |
| Correctness suite | `test_correctness.py` | Hypothesis 500-example B&B=oracle, benchmark |
| Pricer | `test_pricer.py` | LRM invariant, trace, refund |
| ORM models | `test_models.py` | Schema creation, CRUD, migration importable |
| Claims | `test_claims.py` | Full lifecycle, 30-day window, re-optimization |
| API | `test_api.py` | Endpoints via TestClient, 422 validation |
| Golden carts | `test_golden.py` | 14 named fixtures, Hypothesis invariants |
| SLA | `benchmark/test_sla.py` | p95 < 5ms (small cart), p95 < 50ms (large cart) |
