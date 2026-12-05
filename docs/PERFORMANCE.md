# Performance Results

## Machine Specs
- CPU: Intel Core i7-13xxx (12 CPUs)
- RAM: 16 GB
- OS: Windows 11 Home Single Language 10.0.26200
- Python: 3.11.5
- Stack: 2 × uvicorn (2 workers each) behind nginx on port 80

## Load Test Command

```bash
# 1. Seed 500 rules
python harness/seed_rules.py --host http://localhost:80

# 2. Run Locust (30-line carts, 200 rps, 30s warmup + 2 min measured)
locust -f locustfile.py --headless -u 200 -r 20 --run-time 150s \
       --host http://localhost:80 \
       --html locust_report.html
```

## Results

> NOT VERIFIED — Docker Desktop entered a persistent I/O error state
> (`metadata.db: input/output error`) during the mid-load test rebuild and
> could not be recovered within the 20-minute budget. Load test was not run.
> Numbers below are from the in-process SLA benchmark (`tests/benchmark/`),
> NOT from a live HTTP load test.

### In-Process Engine Benchmarks (tests/benchmark/bench_engine.py)

| Scenario | p50 | p95 | p99 |
|---|---|---|---|
| 3-line cart, 4 rules (B&B) | 0.05 ms | 0.08 ms | 0.14 ms |
| 10-line cart, 50 stackable rules (B&B) | 1.0 ms | 1.3 ms | 2.3 ms |
| HTTP POST /quotes (TestClient / SQLite) | 3.3 ms | 4.4 ms | 5.5 ms |
| HTTP POST /orders (TestClient / SQLite write) | 4.5 ms | 6.1 ms | 12 ms |

### Live HTTP Results (partial — Docker I/O failure, test incomplete)

| Metric | Value |
|---|---|
| Workers | 2 × api1, 2 × api2 behind nginx |
| concurrent_redemptions (200 req) | 3.30 s total, 0 errors — PASS |
| mid_load_publish (200 orders + 200 replay) | NOT VERIFIED (Docker I/O) |
| determinism_check (1000 replays) | NOT VERIFIED (Docker I/O) |
