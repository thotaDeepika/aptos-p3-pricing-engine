"""
Commit-mode pricing: price a cart, reserve all ONCE_PER_30_DAYS claims,
re-optimize on contention. Advisory locks prevent double-booking under
concurrent requests for the same (customer, rule) pair.

Advisory lock strategy:
  - Keys are acquired in sorted rule_id order to prevent deadlock.
  - Each lock is pg_advisory_xact_lock (auto-released on commit/rollback).
  - On SQLite (tests), the advisory lock call is skipped.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.domain.cart import Cart, CartUnit
from app.engine.candidates import generate_candidates
from app.engine.compiler import CompiledRule
from app.engine.index import RuleIndex
from app.engine.optimizer import OptimizationResult, optimize
from app.engine.pricer import Quote, price_cart
from app.services.claims import redeem_claim, release_claim, reserve_claim


def _advisory_lock(conn, customer_id: str, rule_id: str) -> None:
    """PostgreSQL transaction-scoped advisory lock. No-op on other dialects (SQLite tests)."""
    if conn.dialect.name != "postgresql":
        return
    # Combine customer+rule into a 63-bit int key; stay positive for pg_advisory_xact_lock.
    key = hash((customer_id, rule_id)) & 0x7FFFFFFFFFFFFFFF
    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


def commit_price_cart(
    cart: Cart,
    units: tuple[CartUnit, ...],
    rules: list[CompiledRule],
    session: Session,
    *,
    ttl_seconds: int = 900,
) -> tuple[Quote, OptimizationResult]:
    """
    Price a cart in commit mode:

    1. Run B&B optimizer (excluding any ineligible ONCE_PER_30_DAYS rules).
    2. For each ONCE_PER_30_DAYS selected promotion, sorted by rule_id:
       a. Acquire advisory lock (PostgreSQL only).
       b. Try to reserve claim.
       c. If claim is blocked (customer already claimed in last 30 days):
          - Release all reservations from this round.
          - Add rule to ineligible set.
          - Restart loop from step 1.
    3. All claims reserved: redeem them and return (quote, result).

    The sort order in step 2 (ascending rule_id) ensures consistent lock
    acquisition order across concurrent requests, preventing deadlock.
    """
    ineligible: frozenset[str] = frozenset()
    index = RuleIndex(rules)  # built once; ineligible filtering is in generate_candidates

    while True:
        cands = generate_candidates(
            cart, units, index,
            ineligible_promo_ids=ineligible,
        )
        result = optimize(cands, cart)
        quote = price_cart(cart, units, result)

        # Identify ONCE_PER_30_DAYS selected rules; sort for deterministic lock order.
        once_cands = sorted(
            [c for c in result.selected if c.rule_type == "ONCE_PER_30_DAYS"],
            key=lambda c: c.rule_id,
        )

        if not once_cands:
            break  # no claims to reserve

        conn = session.connection()
        reserved: list[tuple[str, str]] = []  # [(rule_id, claim_id)]
        blocked: str | None = None

        for cand in once_cands:
            _advisory_lock(conn, cart.customer_id, cand.rule_id)
            claim_id = reserve_claim(
                session, cart.customer_id, cand.rule_id,
                quote.quote_id, ttl_seconds,
            )
            if claim_id is None:
                blocked = cand.rule_id
                break
            reserved.append((cand.rule_id, claim_id))

        if blocked is not None:
            for _rid, cid in reserved:
                release_claim(session, cid)
            ineligible = ineligible | frozenset([blocked])
            continue

        # All claims reserved; redeem them atomically with the order commit.
        for _rid, claim_id in reserved:
            redeem_claim(session, claim_id)

        break

    return quote, result
