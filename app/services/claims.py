"""
ONCE_PER_30_DAYS claim lifecycle.

Statuses:
  RESERVED  — created at quote time, held for TTL (default 15 min)
  REDEEMED  — order committed; counts against the 30-day window
  RELEASED  — payment failed / re-optimization dropped the rule; slot available again
  EXPIRED   — RESERVED claim not committed within TTL; slot available again

The 30-day uniqueness is: at most one REDEEMED claim with redeemed_at > now()-30d
per (customer_id, rule_id).  RESERVED claims are optimistic holds — multiple can
coexist if they haven't expired, but only one can transition to REDEEMED.
"""
from __future__ import annotations
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import RedemptionClaim

_WINDOW_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def has_active_claim(session: Session, customer_id: str, rule_id: str) -> bool:
    """
    True if the customer already has a REDEEMED claim for this rule within the
    last 30 days, OR a non-expired RESERVED claim.
    """
    cutoff = _now() - timedelta(days=_WINDOW_DAYS)
    row = session.execute(
        select(RedemptionClaim.claim_id).where(
            RedemptionClaim.customer_id == customer_id,
            RedemptionClaim.rule_id == rule_id,
            RedemptionClaim.status.in_(["RESERVED", "REDEEMED"]),
            RedemptionClaim.reserved_at > cutoff,
        ).limit(1)
    ).first()
    return row is not None


def reserve_claim(
    session: Session,
    customer_id: str,
    rule_id: str,
    quote_id: str,
    ttl_seconds: int = 900,
) -> str | None:
    """
    Attempt to reserve a ONCE_PER_30_DAYS claim. Returns claim_id on success,
    None if the customer has already used this promotion in the last 30 days.

    The advisory lock for (customer_id, rule_id) must be held by the caller
    before invoking this function (see commit_pricer.py).
    """
    if has_active_claim(session, customer_id, rule_id):
        return None
    now = _now()
    claim = RedemptionClaim(
        claim_id=str(uuid.uuid4()),
        rule_id=rule_id,
        customer_id=customer_id,
        quote_id=quote_id,
        status="RESERVED",
        reserved_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )
    session.add(claim)
    session.flush()
    return claim.claim_id


def redeem_claim(session: Session, claim_id: str) -> bool:
    """Mark a RESERVED claim as REDEEMED. Returns False if not found or not RESERVED."""
    claim = session.get(RedemptionClaim, claim_id)
    if claim is None or claim.status != "RESERVED":
        return False
    claim.status = "REDEEMED"
    claim.redeemed_at = _now()
    session.flush()
    return True


def release_claim(session: Session, claim_id: str) -> bool:
    """Mark a RESERVED claim as RELEASED. Returns False if not found or not RESERVED."""
    claim = session.get(RedemptionClaim, claim_id)
    if claim is None or claim.status != "RESERVED":
        return False
    claim.status = "RELEASED"
    claim.released_at = _now()
    session.flush()
    return True


def expire_stale_claims(session: Session) -> int:
    """
    Transition all RESERVED claims past their expires_at to EXPIRED.
    Intended to be called by a background job. Returns the number of rows updated.
    """
    result = session.execute(
        update(RedemptionClaim)
        .where(
            RedemptionClaim.status == "RESERVED",
            RedemptionClaim.expires_at <= _now(),
        )
        .values(status="EXPIRED")
        .execution_options(synchronize_session="fetch")
    )
    session.flush()
    return result.rowcount
