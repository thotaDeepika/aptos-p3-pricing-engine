"""
concurrent_redemptions.py — verify exactly-once ONCE_PER_30_DAYS under load.

Sends 200 concurrent POST /api/v1/orders for the SAME customer and the SAME
ONCE_PER_30_DAYS rule through nginx.  Exactly 1 must succeed with the offer;
the other 199 must be priced WITHOUT it (the re-optimisation path).

Usage:
    python harness/concurrent_redemptions.py [--host http://localhost:80]

Exit 0 on success, 1 on failure.
"""
from __future__ import annotations
import argparse
import sys
import threading
import time
import uuid

import requests

CUSTOMER_ID = f"CONC-{uuid.uuid4().hex[:8]}"
RULE_ID = f"OPR-{uuid.uuid4().hex[:8]}"
N_REQUESTS = 200
UNIT_PRICE = 5000  # well above any threshold


def _seed_once_rule(host: str) -> None:
    """Insert a ONCE_PER_30_DAYS rule as a fresh rule version."""
    rules = [
        {
            "rule_id": RULE_ID,
            "type": "ONCE_PER_30_DAYS",
            "priority": 10,
            "percent": 50,
            "enabled": True,
        }
    ]
    resp = requests.post(f"{host}/api/v1/rules/publish", json=rules, timeout=30)
    resp.raise_for_status()
    print(f"Seeded rule {RULE_ID} at version {resp.json()['rule_version']}")


def _send_order(host: str, results: list, idx: int) -> None:
    payload = {
        "customer_id": CUSTOMER_ID,
        "currency": "USD",
        "visit_count": 1,
        "lines": [
            {
                "line_id": "L1",
                "product_id": "SHIRT",
                "category_id": "APP",
                "quantity": 1,
                "unit_price_minor": UNIT_PRICE,
            }
        ],
    }
    try:
        resp = requests.post(f"{host}/api/v1/orders", json=payload, timeout=30)
        resp.raise_for_status()
        body = resp.json()
        has_offer = any(
            p["rule_type"] == "ONCE_PER_30_DAYS" for p in body.get("promotions", [])
        )
        results[idx] = {
            "status": resp.status_code,
            "total": body["total_minor"],
            "has_offer": has_offer,
            "quote_id": body["quote_id"],
        }
    except Exception as exc:
        results[idx] = {"status": -1, "error": str(exc), "has_offer": False}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="http://localhost:80")
    args = parser.parse_args()

    _seed_once_rule(args.host)
    time.sleep(0.5)

    results: list[dict | None] = [None] * N_REQUESTS
    threads = [
        threading.Thread(target=_send_order, args=(args.host, results, i))
        for i in range(N_REQUESTS)
    ]

    print(f"Firing {N_REQUESTS} concurrent requests for customer {CUSTOMER_ID} ...")
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0
    print(f"All threads finished in {elapsed:.2f}s")

    # Analyse
    errors = [r for r in results if r and r.get("status", -1) == -1]
    with_offer = [r for r in results if r and r.get("has_offer")]
    without_offer = [r for r in results if r and not r.get("has_offer")]

    print(f"\nResults ({N_REQUESTS} requests):")
    print(f"  Errors:          {len(errors)}")
    print(f"  With offer:      {len(with_offer)}")
    print(f"  Without offer:   {len(without_offer)}")

    if errors:
        print("ERRORS:")
        for e in errors[:5]:
            print(f"  {e}")

    ok = len(with_offer) == 1 and len(without_offer) == N_REQUESTS - 1 and len(errors) == 0
    if ok:
        print(f"\nPASS — exactly 1 redemption, {N_REQUESTS - 1} priced without offer")
        sys.exit(0)
    else:
        print(f"\nFAIL — expected exactly 1 with offer, got {len(with_offer)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
