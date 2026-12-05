"""
determinism_check.py — 1000-reprice determinism check through the API.

Sends 1 POST /api/v1/orders to create a stored quote, then calls
GET /api/v1/quotes/{id}/replay 1000 times and asserts every result
produces an identical total_minor and identical promotion trace.

Usage:
    python harness/determinism_check.py [--host http://localhost:80]
                                        [--reps 1000]
"""
from __future__ import annotations
import argparse
import sys
import time
import uuid

import requests


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="http://localhost:80")
    parser.add_argument("--reps", type=int, default=1000)
    args = parser.parse_args()
    host = args.host

    # Create one committed quote
    customer_id = f"DET-{uuid.uuid4().hex[:8]}"
    payload = {
        "customer_id": customer_id,
        "currency": "USD",
        "visit_count": 1,
        "lines": [
            {"line_id": "L1", "product_id": "SHIRT", "category_id": "APP",
             "quantity": 2, "unit_price_minor": 2000},
            {"line_id": "L2", "product_id": "CAP", "category_id": "ACC",
             "quantity": 1, "unit_price_minor": 1000},
        ],
    }
    resp = requests.post(f"{host}/api/v1/orders", json=payload, timeout=30)
    resp.raise_for_status()
    base = resp.json()
    quote_id = base["quote_id"]
    base_total = base["total_minor"]
    base_discount = base["total_discount_minor"]
    base_promos = sorted(
        (p["rule_id"], p["saving_minor"]) for p in base.get("promotions", [])
    )

    print(f"Base quote: {quote_id}")
    print(f"  total_minor={base_total} discount={base_discount}")
    print(f"  promotions={base_promos}")
    print(f"\nReplaying {args.reps} times ...")

    mismatches = 0
    t0 = time.perf_counter()
    for i in range(args.reps):
        try:
            r = requests.get(f"{host}/api/v1/quotes/{quote_id}/replay", timeout=15)
            r.raise_for_status()
            body = r.json()
            promos = sorted(
                (p["rule_id"], p["saving_minor"]) for p in body.get("promotions", [])
            )
            if body["total_minor"] != base_total or promos != base_promos:
                mismatches += 1
                if mismatches <= 3:
                    print(f"  MISMATCH rep {i}: total={body['total_minor']} promos={promos}")
        except Exception as exc:
            mismatches += 1
            if mismatches <= 3:
                print(f"  ERROR rep {i}: {exc}")

    elapsed = time.perf_counter() - t0
    print(f"\n{args.reps} replays in {elapsed:.1f}s ({elapsed*1000/args.reps:.1f} ms/rep)")
    print(f"Mismatches: {mismatches}/{args.reps}")

    if mismatches == 0:
        print(f"PASS — {args.reps}/{args.reps} identical")
        sys.exit(0)
    else:
        print(f"FAIL — {mismatches} non-deterministic results")
        sys.exit(1)


if __name__ == "__main__":
    main()
