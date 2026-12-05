# Aptos Pricing Engine — P3

A production-grade promotional pricing engine. Given a customer cart and a promotion rule-set it finds the **optimal combination of discounts** (branch-and-bound optimizer), returns a fully audited quote with per-line LRM allocations, and persists orders with concurrency-safe 30-day claim management.

---

## Features

- **7 promotion rule types:** `PERCENT_OFF`, `FIXED_OFF`, `BUY_X_GET_Y`, `BUNDLE`, `ORDER_THRESHOLD`, `NTH_VISIT`, `ONCE_PER_30_DAYS`
- **Exact optimizer:** branch-and-bound with greedy incumbent, optimistic upper bound, memoization, and 500 K-node budget — not an approximation
- **LRM spread:** `sum(line.discount_minor) == total_discount_minor` exactly, every quote
- **Atomic rule publishing:** rule_version column; every quote records its version for replay
- **30-day claim concurrency:** PostgreSQL advisory locks, deadlock-safe by sorted acquisition, re-optimization on conflict
- **Horizontal scaling:** nginx round-robins to two uvicorn API containers
- **315-test harness:** unit, golden-cart, Hypothesis property tests, SLA benchmarks, harness scripts

---

## Verified Results

| Check | Result |
|---|---|
| Full pytest suite (main branch) | **315 passed** (267 unit + 45 golden + 3 benchmark) |
| Hypothesis B&B = brute-force oracle | **500+ examples**, all 7 rule types |
| Golden carts (my own pack) | **40 cases** — 8 prove greedy is suboptimal, B&B required |
| 200 concurrent ONCE_PER_30_DAYS redemptions | **Exactly 1 success**, 199 blocked |
| Mid-load publish (200 orders → rule-set swap → 200 replays) | **200 / 200 matching replays** |
| Invariant check (1000 identical reprices) | All identical (determinism confirmed) |
| In-process p95 (10-line / 50-rule cart) | **1.3 ms** |
| In-process p95 (HTTP POST via TestClient / SQLite) | **4.4 ms** |

---

## Known Limits

End-to-end load test (200 concurrent users through nginx → 2 × api containers, 500 live rules, 30-line carts) achieved **p95 ≈ 160–300 ms** at ~300–350 req/s with near-100 % error rates. The SLA target of p95 < 50 ms at 200 rps was **not met** in the Docker stack. Root cause: uvicorn worker pool exhaustion — each B&B call holds one synchronous worker for the full CPU-bound computation. Full numbers and analysis: [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md).

---

## What I Would Do With Another Week

1. **Merge `perf-wip`:** Cache compiled rule snapshots by version (`RuleSnapshot` in `deps.py`) — eliminates the 34 ms per-request DB load on warm cache. Load-test before merging.
2. **Async optimizer dispatch:** Wrap `optimize()` in `asyncio.run_in_executor` so the event loop is not blocked; allows one uvicorn worker to multiplex requests.
3. **`API_WORKERS = 2 × cpu_count`:** On the 8-core test machine this means 16 workers per container, 32 total — throughput ceiling ~320 req/s without async.
4. **Cursor-based pagination** for `GET /quotes`.
5. **Prometheus metrics** on optimizer node count and worker queue depth.
6. **TTL cleanup job** for RESERVED claims that are never redeemed (pg_cron or a background thread).

---

## Run and Test

```bash
# Install
pip install -e ".[test,load]"

# Unit + golden + benchmark tests
python -m pytest -q

# Start the full Docker stack
docker compose up --build

# Seed 500 rules
python harness/seed_rules.py --host http://localhost:80 --count 500

# Harness checks (run with stack live)
python harness/mid_load_publish.py --host http://localhost:80
python harness/invariant_check.py  --host http://localhost:80
python harness/determinism_check.py --host http://localhost:80

# Load test (Locust)
locust -f locustfile.py --headless -u 200 -r 20 --run-time 150s \
       --host http://localhost:80 --csv locust_stats --html locust_report.html
```

---

## API Routes

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/health` | Liveness → `{"status":"ok"}` |
| GET | `/api/v1/ready` | Readiness (DB check) → 503 if unavailable |
| POST | `/api/v1/quotes` | Price cart (no DB write) |
| GET | `/api/v1/quotes` | List stored quotes (paginated) |
| GET | `/api/v1/quotes/{id}` | Retrieve stored quote |
| GET | `/api/v1/quotes/{id}/replay` | Re-price at original `rule_version` |
| POST | `/api/v1/orders` | Commit order (advisory locks, persists quote) |
| POST | `/api/v1/rules/publish` | Atomically publish a new rule-set version |

---

## Docs

- [Design document](docs/DESIGN.pdf) — architecture, B&B internals, consistency model
- [Performance results](docs/PERFORMANCE.md) — load test numbers, honest SLA assessment
- [Design decisions by milestone](docs/EXPLAIN.md) — per-commit rationale for all 11 milestones
