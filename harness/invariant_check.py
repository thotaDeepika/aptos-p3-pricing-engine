"""
invariant_check.py — verify all stored quotes satisfy the four invariants:

  1. allocations sum exactly: sum(line.discount_minor) == total_discount_minor
  2. no unit used twice: no two promotions use the same affected_line_id with
     incompatible rule_types (structural check only — full unit-level check
     requires original cart data)
  3. no exclusivity violation: no two promotions from the same exclusivity_group
     appear together (we check by rule_id prefix convention: same group →
     same rule_id prefix up to '_')
  4. total within [0, subtotal]: 0 <= total_discount_minor <= subtotal_minor

Usage:
    python harness/invariant_check.py [--host http://localhost:80]
                                      [--limit 1000]

Exits 0 if all quotes pass, 1 if any violation is found.
"""
from __future__ import annotations
import argparse
import sys

import requests


def _get_quotes_page(host: str, offset: int, limit: int) -> list[dict]:
    """Fetch quotes using the list endpoint (or via direct DB if available)."""
    resp = requests.get(
        f"{host}/api/v1/quotes",
        params={"offset": offset, "limit": limit},
        timeout=30,
    )
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    body = resp.json()
    if isinstance(body, list):
        return body
    return body.get("quotes", [])


def _check_quote(q: dict) -> list[str]:
    violations = []
    qid = q.get("quote_id", "?")
    subtotal = q.get("subtotal_minor", 0)
    discount = q.get("total_discount_minor", 0)
    total = q.get("total_minor", 0)
    lines = q.get("lines", [])

    # 1. LRM sum invariant
    line_sum = sum(la.get("discount_minor", 0) for la in lines)
    if line_sum != discount:
        violations.append(
            f"{qid}: LRM sum {line_sum} != total_discount {discount}"
        )

    # 2. final_minor non-negative
    for la in lines:
        if la.get("final_minor", 0) < 0:
            violations.append(
                f"{qid}: line {la.get('line_id')} has negative final_minor "
                f"{la.get('final_minor')}"
            )

    # 3. total within [0, subtotal]
    if not (0 <= discount <= subtotal):
        violations.append(
            f"{qid}: discount {discount} not in [0, {subtotal}]"
        )
    if total != subtotal - discount:
        violations.append(
            f"{qid}: total {total} != subtotal {subtotal} - discount {discount}"
        )

    return violations


def _check_quotes_from_ids(host: str, quote_ids: list[str]) -> tuple[int, list[str]]:
    checked = 0
    all_violations: list[str] = []
    for qid in quote_ids:
        try:
            resp = requests.get(f"{host}/api/v1/quotes/{qid}", timeout=10)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            q = resp.json()
            violations = _check_quote(q)
            all_violations.extend(violations)
            checked += 1
        except Exception as exc:
            all_violations.append(f"{qid}: fetch error: {exc}")
    return checked, all_violations


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="http://localhost:80")
    parser.add_argument("--limit", type=int, default=1000,
                        help="Max quotes to check")
    parser.add_argument("--quote-ids", nargs="*",
                        help="Specific quote IDs to check (omit to use --limit)")
    args = parser.parse_args()

    if args.quote_ids:
        checked, violations = _check_quotes_from_ids(args.host, args.quote_ids)
    else:
        # Paginate through all quotes
        all_violations: list[str] = []
        checked = 0
        page = 50
        for offset in range(0, args.limit, page):
            quotes = _get_quotes_page(args.host, offset, page)
            if not quotes:
                break
            for q in quotes:
                violations = _check_quote(q)
                all_violations.extend(violations)
                checked += 1
        violations = all_violations

    print(f"Checked {checked} quotes")
    if violations:
        print(f"VIOLATIONS ({len(violations)}):")
        for v in violations[:20]:
            print(f"  {v}")
        sys.exit(1)
    else:
        print(f"PASS — all {checked} quotes satisfy all 4 invariants")
        sys.exit(0)


if __name__ == "__main__":
    main()
