"""
Seed 500 promotion rules into the running API for load testing.

Usage:
    python harness/seed_rules.py [--host http://localhost:80]

Inserts rules at a NEW rule_version via POST /api/v1/rules/publish.
Prints the resulting rule_version on success.
"""
from __future__ import annotations
import argparse
import json
import random
import sys
import uuid

import requests

PRODUCTS = ["SHIRT", "PANTS", "CAP", "BELT", "SHOES", "JACKET", "BAG",
            "WATCH", "SCARF", "GLOVE", "COAT", "DRESS", "JEANS", "BOOT",
            "HAT", "SOCK", "TIE", "SUIT", "SKIRT", "VEST"]
CATEGORIES = ["APP", "ACC", "FOOT", "OUT", "FORM"]


def _make_rules(n: int = 500, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    rules: list[dict] = []

    for i in range(n):
        rule_type = rng.choice([
            "PERCENT_OFF", "PERCENT_OFF", "PERCENT_OFF",  # most common
            "FIXED_OFF",
            "BUY_X_GET_Y",
            "ORDER_THRESHOLD",
            "PERCENT_OFF",
        ])
        base = {
            "rule_id": f"SEED-{i:04d}",
            "type": rule_type,
            "priority": rng.randint(1, 10),
            "stackable": rng.random() < 0.3,
            "enabled": True,
        }

        if rule_type == "PERCENT_OFF":
            if rng.random() < 0.6:
                base["product_ids"] = [rng.choice(PRODUCTS)]
            else:
                base["category_ids"] = [rng.choice(CATEGORIES)]
            base["percent"] = rng.choice([5, 10, 15, 20, 25, 30, 40, 50])

        elif rule_type == "FIXED_OFF":
            if rng.random() < 0.6:
                base["product_ids"] = [rng.choice(PRODUCTS)]
            else:
                base["category_ids"] = [rng.choice(CATEGORIES)]
            base["amount_minor"] = rng.choice([100, 200, 500, 1000, 2000])

        elif rule_type == "BUY_X_GET_Y":
            buy_prod = rng.choice(PRODUCTS)
            get_prod = rng.choice(PRODUCTS)
            base["buy_product_ids"] = [buy_prod]
            base["buy_quantity"] = rng.choice([1, 2, 3])
            base["get_product_ids"] = [get_prod]
            base["get_quantity"] = 1

        elif rule_type == "ORDER_THRESHOLD":
            base["threshold_minor"] = rng.choice([3000, 5000, 10000, 20000])
            if rng.random() < 0.5:
                base["percent"] = rng.choice([5, 10, 15, 20])
            else:
                base["amount_minor"] = rng.choice([500, 1000, 2000])

        rules.append(base)

    return rules


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="http://localhost:80")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--count", type=int, default=500)
    args = parser.parse_args()

    rules = _make_rules(args.count, args.seed)
    url = f"{args.host}/api/v1/rules/publish"

    print(f"Seeding {len(rules)} rules to {url} ...")
    resp = requests.post(url, json=rules, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    print(f"OK — rule_version={body['rule_version']} rules_published={body['rules_published']}")


if __name__ == "__main__":
    main()
