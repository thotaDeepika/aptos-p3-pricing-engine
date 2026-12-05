# Aptos Pricing Engine — P3

A production-grade promotional pricing engine built in Python. Given a customer cart and a set of promotion rules, it finds the **optimal combination of discounts** (branch-and-bound optimizer), generates a fully audited quote with per-line LRM allocations, and persists orders with concurrency-safe 30-day claim management.

---

## Quick Start

```bash
# Install dependencies
pip install -e ".[test,load]"

# Run all unit tests
python -m pytest tests/unit/ -v

# Run SLA benchmark assertions
python -m pytest tests/benchmark/test_sla.py -v -s

# Start the API (requires PostgreSQL — see Docker section)
uvicorn app.main:app --reload
```

---

## Architecture

```
app/
├── domain/        # Immutable value objects (Cart, CartLine, CartUnit, money, rules)
├── engine/        # Core pricing pipeline
│   ├── compiler.py    # Pydantic → CompiledRule (frozen dataclass, O(1) lookups)
│   ├── index.py       # Inverted rule index (O(cart-size) candidate lookup)
│   ├── candidates.py  # Candidate generation (all 7 rule types)
│   ├── optimizer.py   # Greedy / Branch-and-Bound / Brute-force optimizer
│   └── pricer.py      # price_cart() → Quote with LRM spread and PromotionTrace
├── services/      # Application services
│   ├── claims.py        # ONCE_PER_30_DAYS lifecycle (RESERVED→REDEEMED|RELEASED|EXPIRED)
│   └── commit_pricer.py # commit_price_cart(): advisory locks + re-optimization loop
├── db/            # SQLAlchemy models and session factory
├── api/           # FastAPI routes, schemas, dependency injection
└── main.py        # Application entry point
```

---

## Promotion Rule Types

| Type | Description |
|---|---|
| `PERCENT_OFF` | Percentage discount on specific products/categories |
| `FIXED_OFF` | Fixed-amount discount per unit |
| `BUY_X_GET_Y` | Buy X units, get Y units free (cheapest eligible) |
| `BUNDLE` | Fixed total price when specific items are purchased together |
| `ORDER_THRESHOLD` | Order-level discount when subtotal (after item discounts) exceeds threshold |
| `NTH_VISIT` | Discount for customers on their Nth visit this month |
| `ONCE_PER_30_DAYS` | Each customer may redeem this rule at most once per 30 days |

Rules support `stackable`, `exclusivity_group`, `priority`, `starts_at`/`ends_at`, and per-type validation via Pydantic v2 discriminated unions.

---

## Optimizer

The optimizer (`app/engine/optimizer.py`) supports three modes:

- **`branch_and_bound`** (default): Exact optimal solution. Greedy incumbent provides tight initial lower bound; optimistic upper bound prunes branches early. Memoizes fully-explored subtrees. Deterministic tie-breaking via tuple sort.
- **`greedy`**: Priority-then-saving sort, O(n) selection. Used as the B&B incumbent seed.
- **`brute_force`**: 2^n exhaustive search. Used in tests to verify B&B finds the same optimum.

**Key correctness properties** (all verified by test suite):
- B&B ≥ greedy on every random cart (300 Hypothesis examples)
- B&B = brute-force oracle on 7 diverse structured carts
- B&B = oracle on 500 random Hypothesis carts (all 7 rule types)
- Upper bound is provably optimistic: `_upper_bound ≥ true_optimum`

---

## Quote Generation (LRM Spread)

`price_cart(cart, units, result)` → `Quote`:

1. Separates item discounts from ORDER_THRESHOLD candidates.
2. Computes `post_item_subtotal = subtotal - item_savings`.
3. Recomputes ORDER_THRESHOLD actual savings using `post_item_subtotal`.
4. Spreads `total_discount` across lines proportionally via **Largest Remainder Method** (integer arithmetic, lossless: `sum(line.discount_minor) == total_discount_minor` exactly).
5. Builds a `PromotionTrace` per applied promotion (affected line IDs, saving amount).

**Refund**: `compute_refund(quote, returned_line_ids)` = sum of `final_minor` for returned lines. Returning all lines refunds `total_minor` exactly.

---

## 30-Day Claims (Concurrency)

`commit_price_cart()` in `app/services/commit_pricer.py`:

1. Runs the full B&B optimizer.
2. For each `ONCE_PER_30_DAYS` rule in the result, acquires a **PostgreSQL advisory lock** (`pg_advisory_xact_lock`) sorted by `rule_id` to prevent deadlock.
3. Calls `reserve_claim()` — fails if the customer has an active claim (RESERVED or REDEEMED) within the last 30 days.
4. If any reservation fails, **releases** already-reserved claims, adds the blocked rule to `ineligible_promo_ids`, and **re-runs the optimizer** without that rule. Loop terminates because each iteration eliminates at least one rule.
5. On success, `redeem_claim()` transitions all reservations to REDEEMED.

---

## API

| Endpoint | Method | Description |
|---|---|---|
| `/api/v1/health` | GET | Liveness probe → `{"status": "ok"}` |
| `/api/v1/ready` | GET | Readiness probe: DB connection check → 503 if unavailable |
| `/api/v1/quotes` | POST | Pure pricing (no DB write). Returns `QuoteResponse`. |
| `/api/v1/quotes` | GET | List stored quotes (paginated, newest-first; `?offset=&limit=`). |
| `/api/v1/orders` | POST | Commit mode: runs `commit_price_cart()`, stores quote. Returns 201. |
| `/api/v1/quotes/{id}` | GET | Retrieve stored quote by ID. Returns 404 if not found. |
| `/api/v1/quotes/{id}/replay` | GET | Re-price stored cart at original `rule_version` (determinism check). |
| `/api/v1/rules/publish` | POST | Atomically publish a new rule-set version; old versions remain for replay. |

Validation errors return HTTP 422. Empty `lines` or negative `unit_price_minor` → 422.

---

## Docker

```bash
# Build and start (runs migrations before API)
docker-compose up --build

# Or individually
docker build -t aptos-pricing .
docker run -e DATABASE_URL=postgresql+psycopg2://... -p 8000:8000 aptos-pricing
```

The stack runs two API replicas (`api1`, `api2`) behind an nginx reverse proxy. nginx listens on port 80 and round-robins between the two backends. The `migrate` service runs `alembic upgrade head` before either API starts (`service_completed_successfully` condition). nginx waits for both APIs to pass their health checks before accepting traffic.

```bash
# Verify after startup
curl http://localhost/api/v1/health    # liveness
curl http://localhost/api/v1/ready     # DB readiness
```

---

## Load Testing

```bash
# Install Locust
pip install locust

# Run headless against a live server (20 users, ramp 5/sec, 60s)
locust -f locustfile.py --headless -u 20 -r 5 --run-time 60s --host http://localhost:8000

# Or open the Locust web UI
locust -f locustfile.py --host http://localhost:8000
```

**Measured performance** (in-process, Python 3.11):

| Scenario | p50 | p95 | p99 |
|---|---|---|---|
| Engine: 3-line cart, 4 rules (B&B) | 0.05ms | 0.08ms | 0.14ms |
| Engine: 10-line cart, 50 stackable rules (B&B) | 1.0ms | 1.3ms | 2.3ms |
| HTTP POST /quotes (TestClient / SQLite) | 3.3ms | 4.4ms | 5.5ms |
| HTTP POST /orders (TestClient / SQLite write) | 4.5ms | 6.1ms | 12ms |

---

## Tests

```bash
# Unit tests (267 tests, ~2 min)
python -m pytest tests/unit/ -v

# SLA benchmark assertions (3 tests, ~1s)
python -m pytest tests/benchmark/test_sla.py -v -s

# Standalone benchmark script (prints latency table)
python tests/benchmark/bench_engine.py
```

```bash
# Golden cart regression tests (40 cases, 45 tests)
python -m pytest tests/golden/ -v
```

Test coverage spans: money arithmetic, rule parsing, cart expansion, candidate generation, optimizer (greedy/B&B/brute-force), pricer, ORM models, claim lifecycle, FastAPI endpoints, golden carts, Hypothesis property tests (800+ examples total).

**Golden pack** (`tests/golden/carts.json`): 40 hand-crafted cases authored for this project, including 8 cases where greedy finds a suboptimal answer and B&B is required. The 3400 vs 4000 and LRM 333/333/334 cases are consistent with the Aptos worked examples but the JSON fixture set is original work, not taken from the Aptos repository.

---

## Design Decisions

See [`docs/EXPLAIN.md`](docs/EXPLAIN.md) for per-milestone rationale covering all 11 milestones: integer-only money, LRM spread, B&B pruning correctness, advisory lock ordering, lazy engine creation, and more.
