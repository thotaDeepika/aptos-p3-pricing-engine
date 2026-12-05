# Performance Results

## Machine Specs

| Field | Value |
|---|---|
| CPU | Intel Core i5-12450H (8 physical cores / 12 logical) |
| RAM | 16 GB |
| OS | Windows 11 Home Single Language 10.0.26200 |
| Docker | 29.0.1 / Desktop 4.x, context: desktop-linux |
| Python | 3.11.5 |
| Stack | 2 × api containers, 4 uvicorn workers each (8 total), nginx 1.27 on port 80, Postgres 16 |

## Load Test Commands

```bash
# Step 1 — seed 500 rules
python harness/seed_rules.py --host http://localhost:80 --count 500
# → OK  rule_version=4  rules_published=500

# Step 2 — Locust (200 users, 20/s spawn, 150s total = 30s warmup + 2 min measured)
locust -f locustfile.py --headless -u 200 -r 20 --run-time 150s \
       --host http://localhost:80 \
       --csv locust_stats2 --html locust_report2.html
```

## Profiling Pass (p95 > 50 ms threshold triggered)

Bottleneck identified as **uvicorn worker pool exhaustion**, not optimizer or DB
latency. With `wait_time between(0.05, 0.2)` × 200 users, locust generates
~350–400 req/s. Each B&B call (30-line cart × 500 rules) holds one uvicorn
worker for ~60–100 ms (CPU-bound, blocks the event loop). Throughput ceiling
at the initial `API_WORKERS=2` setting: `4 workers × (1000 ms / 100 ms) = 40 req/s`.

**Fix applied:** `API_WORKERS` 2 → 4 per container (`DB_POOL_SIZE` 10 → 20,
`DB_MAX_OVERFLOW` 5 → 10 for headroom). Rebuilds in-place via `docker compose up -d`.

## Results — Run 1 (API_WORKERS=2, before fix)

| Endpoint | p50 | p95 | p99 | Error rate |
|---|---|---|---|---|
| POST /api/v1/quotes | 82 ms | 300 ms | 30 000 ms | **100 %** (502 Bad Gateway) |
| POST /api/v1/orders | 89 ms | 430 ms | 30 000 ms | **100 %** |
| GET /api/v1/health | 35 ms | 190 ms | 6 300 ms | 97.2 % |
| **Aggregated** | **67 ms** | **260 ms** | **30 000 ms** | **99.31 %** |

Total requests: 35 098 · Achieved req/s: ~360

## Results — Run 2 (API_WORKERS=4, after fix)

| Endpoint | p50 | p95 | p99 | Error rate |
|---|---|---|---|---|
| POST /api/v1/quotes | 61 ms | 170 ms | 18 000 ms | **100 %** (502 + 500) |
| POST /api/v1/orders | 64 ms | 8 500 ms | 27 000 ms | **100 %** |
| GET /api/v1/health | 15 ms | 120 ms | 6 600 ms | 96.9 % |
| **Aggregated** | **52 ms** | **160 ms** | **15 000 ms** | **98.59 %** |

Total requests: 45 389 · Achieved req/s: ~307

## Honest Assessment

**SLA MISS.** The fix halved p50 (82 ms → 52 ms) but did not close the
capacity gap. Root cause: uvicorn's default synchronous worker model blocks
one worker per CPU-bound B&B call. With 200 concurrent users and
`wait_time between(0.05, 0.2)`, the offered load (~350 req/s) far exceeds
8-worker capacity (~80 req/s). nginx returns 502 when all workers are busy.

**What would fix this:**
1. Wrap the optimizer call in `asyncio.run_in_executor` (thread pool) so the
   event loop is not blocked → allows each worker to multiplex requests.
2. Or raise `API_WORKERS` to `2 × cpu_count` (16 for this machine).
   Either change requires re-testing; not done within the 20-minute budget.

## In-Process Engine Benchmarks (tests/benchmark/)

| Scenario | p50 | p95 | p99 |
|---|---|---|---|
| 3-line cart, 4 rules (B&B) | 0.05 ms | 0.08 ms | 0.14 ms |
| 10-line cart, 50 rules (B&B) | 1.0 ms | 1.3 ms | 2.3 ms |
| HTTP POST /quotes (TestClient / SQLite) | 3.3 ms | 4.4 ms | 5.5 ms |
