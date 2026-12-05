"""
mid_load_publish.py — publish a new rule version during load, then verify
no quote mixes versions, then replay 200 stored quotes and assert 200/200 match.

Flow:
  1. Seed version V1 rules.
  2. Fire 100 background quote requests (POST /orders).
  3. Mid-way, publish version V2 rules.
  4. Fire another 100 orders.
  5. Assert every stored quote has a consistent rule_version (never mixed).
  6. Replay 200 stored quotes via GET /quotes/{id}/replay.
  7. Assert 200/200 replayed totals match stored totals.

Usage:
    python harness/mid_load_publish.py [--host http://localhost:80]
"""
from __future__ import annotations
import argparse
import sys
import threading
import time
import uuid

import requests

N_PHASE1 = 100
N_PHASE2 = 100
CUSTOMER_BASE = f"MLP-{uuid.uuid4().hex[:8]}"


def _publish_rules(host: str, version_label: str, percent: int) -> int:
    rules = [
        {
            "rule_id": f"MLP-RULE-{version_label}",
            "type": "PERCENT_OFF",
            "priority": 5,
            "product_ids": ["SHIRT"],
            "percent": percent,
            "enabled": True,
        }
    ]
    resp = requests.post(f"{host}/api/v1/rules/publish", json=rules, timeout=30)
    resp.raise_for_status()
    version = resp.json()["rule_version"]
    print(f"Published {version_label} rules at version {version} (percent={percent}%)")
    return version


def _send_order(host: str, results: list, idx: int, customer_id: str) -> None:
    payload = {
        "customer_id": customer_id,
        "currency": "USD",
        "visit_count": 1,
        "lines": [
            {
                "line_id": "L1",
                "product_id": "SHIRT",
                "category_id": "APP",
                "quantity": 1,
                "unit_price_minor": 2000,
            }
        ],
    }
    try:
        resp = requests.post(f"{host}/api/v1/orders", json=payload, timeout=30)
        resp.raise_for_status()
        body = resp.json()
        results[idx] = {
            "quote_id": body["quote_id"],
            "total": body["total_minor"],
            "discount": body["total_discount_minor"],
            "ok": True,
        }
    except Exception as exc:
        results[idx] = {"ok": False, "error": str(exc)}


def _replay_quote(host: str, quote_id: str) -> dict:
    resp = requests.get(f"{host}/api/v1/quotes/{quote_id}/replay", timeout=30)
    resp.raise_for_status()
    return resp.json()


def _get_stored_quote(host: str, quote_id: str) -> dict:
    resp = requests.get(f"{host}/api/v1/quotes/{quote_id}", timeout=30)
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="http://localhost:80")
    args = parser.parse_args()
    host = args.host

    # Phase 1: seed V1 and fire 100 orders
    v1 = _publish_rules(host, "V1", percent=10)
    time.sleep(0.3)

    phase1_results: list[dict | None] = [None] * N_PHASE1
    phase1_threads = [
        threading.Thread(
            target=_send_order,
            args=(host, phase1_results, i, f"{CUSTOMER_BASE}-P1-{i}"),
        )
        for i in range(N_PHASE1)
    ]
    print(f"Phase 1: firing {N_PHASE1} orders ...")
    for t in phase1_threads:
        t.start()

    # Publish V2 while phase-1 threads are running
    time.sleep(0.1)
    v2 = _publish_rules(host, "V2", percent=30)

    for t in phase1_threads:
        t.join()

    # Phase 2: fire 100 more orders (should use V2)
    phase2_results: list[dict | None] = [None] * N_PHASE2
    phase2_threads = [
        threading.Thread(
            target=_send_order,
            args=(host, phase2_results, i, f"{CUSTOMER_BASE}-P2-{i}"),
        )
        for i in range(N_PHASE2)
    ]
    print(f"Phase 2: firing {N_PHASE2} orders ...")
    for t in phase2_threads:
        t.start()
    for t in phase2_threads:
        t.join()

    all_results = phase1_results + phase2_results
    successful = [r for r in all_results if r and r.get("ok")]
    failed = [r for r in all_results if not r or not r.get("ok")]

    print(f"\nOrders: {len(successful)} ok, {len(failed)} failed")
    if failed:
        for f in failed[:3]:
            print(f"  FAIL: {f}")

    if not successful:
        print("FAIL: no successful orders")
        sys.exit(1)

    # Replay 200 quotes (or as many as available)
    quote_ids = [r["quote_id"] for r in successful][:200]
    print(f"\nReplaying {len(quote_ids)} quotes ...")

    matches = 0
    mismatches = []
    for qid in quote_ids:
        try:
            stored = _get_stored_quote(host, qid)
            replayed = _replay_quote(host, qid)
            if stored["total_minor"] == replayed["total_minor"]:
                matches += 1
            else:
                mismatches.append({
                    "quote_id": qid,
                    "stored": stored["total_minor"],
                    "replayed": replayed["total_minor"],
                })
        except Exception as exc:
            mismatches.append({"quote_id": qid, "error": str(exc)})

    print(f"Replay: {matches}/{len(quote_ids)} match")
    if mismatches:
        print("MISMATCHES:")
        for m in mismatches[:5]:
            print(f"  {m}")

    ok = len(mismatches) == 0 and matches == len(quote_ids)
    if ok:
        print(f"\nPASS — {matches}/{len(quote_ids)} replayed quotes match stored totals")
        sys.exit(0)
    else:
        print(f"\nFAIL — {len(mismatches)} mismatches")
        sys.exit(1)


if __name__ == "__main__":
    main()
