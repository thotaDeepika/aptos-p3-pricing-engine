"""M7: ONCE_PER_30_DAYS claim lifecycle and commit-mode pricing tests."""
from __future__ import annotations
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, RedemptionClaim
from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.compiler import compile_rule
from app.services.claims import (
    expire_stale_claims,
    has_active_claim,
    redeem_claim,
    release_claim,
    reserve_claim,
)
from app.services.commit_pricer import commit_price_cart


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def engine():
    eng = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def session(engine):
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    s = Session()
    yield s
    s.rollback()
    s.close()


def _now():
    return datetime.now(timezone.utc)


# ── reserve/redeem/release/expire ─────────────────────────────────────────────

class TestClaimLifecycle:
    def test_reserve_new_claim(self, session):
        qid = str(uuid.uuid4())
        cid = reserve_claim(session, "C1", "R001", qid)
        assert cid is not None
        claim = session.get(RedemptionClaim, cid)
        assert claim.status == "RESERVED"
        assert claim.customer_id == "C1"
        assert claim.rule_id == "R001"

    def test_reserve_blocked_by_existing_reserved(self, session):
        qid = str(uuid.uuid4())
        cid1 = reserve_claim(session, "C2", "R010", qid)
        assert cid1 is not None
        # Second attempt for same customer+rule is blocked
        cid2 = reserve_claim(session, "C2", "R010", str(uuid.uuid4()))
        assert cid2 is None

    def test_reserve_blocked_by_redeemed(self, session):
        qid = str(uuid.uuid4())
        cid = reserve_claim(session, "C3", "R020", qid)
        assert cid is not None
        redeem_claim(session, cid)
        # Same customer can't claim again within 30 days
        cid2 = reserve_claim(session, "C3", "R020", str(uuid.uuid4()))
        assert cid2 is None

    def test_different_customer_same_rule_allowed(self, session):
        qid1 = str(uuid.uuid4())
        qid2 = str(uuid.uuid4())
        c1 = reserve_claim(session, "CA", "R030", qid1)
        c2 = reserve_claim(session, "CB", "R030", qid2)
        assert c1 is not None
        assert c2 is not None

    def test_different_rule_same_customer_allowed(self, session):
        qid = str(uuid.uuid4())
        c1 = reserve_claim(session, "CD", "R040", qid)
        c2 = reserve_claim(session, "CD", "R041", qid)
        assert c1 is not None
        assert c2 is not None

    def test_redeem_reserved_claim(self, session):
        cid = reserve_claim(session, "CE", "R050", str(uuid.uuid4()))
        result = redeem_claim(session, cid)
        assert result is True
        claim = session.get(RedemptionClaim, cid)
        assert claim.status == "REDEEMED"
        assert claim.redeemed_at is not None

    def test_redeem_nonexistent_returns_false(self, session):
        assert redeem_claim(session, str(uuid.uuid4())) is False

    def test_redeem_already_redeemed_returns_false(self, session):
        cid = reserve_claim(session, "CF", "R060", str(uuid.uuid4()))
        redeem_claim(session, cid)
        assert redeem_claim(session, cid) is False

    def test_release_reserved_claim(self, session):
        cid = reserve_claim(session, "CG", "R070", str(uuid.uuid4()))
        result = release_claim(session, cid)
        assert result is True
        claim = session.get(RedemptionClaim, cid)
        assert claim.status == "RELEASED"
        assert claim.released_at is not None

    def test_release_frees_slot(self, session):
        """After RELEASED, the same customer can claim the same rule again."""
        cid = reserve_claim(session, "CH", "R080", str(uuid.uuid4()))
        release_claim(session, cid)
        cid2 = reserve_claim(session, "CH", "R080", str(uuid.uuid4()))
        assert cid2 is not None

    def test_release_nonexistent_returns_false(self, session):
        assert release_claim(session, str(uuid.uuid4())) is False


# ── expiry ────────────────────────────────────────────────────────────────────

class TestExpiry:
    def test_expire_stale_claims(self, session):
        past = _now() - timedelta(seconds=1)
        # Insert an already-expired claim directly
        claim = RedemptionClaim(
            claim_id=str(uuid.uuid4()),
            rule_id="REXP",
            customer_id="CEXP",
            quote_id=str(uuid.uuid4()),
            status="RESERVED",
            reserved_at=past - timedelta(hours=1),
            expires_at=past,
        )
        session.add(claim)
        session.flush()

        count = expire_stale_claims(session)
        assert count >= 1  # at least the one we inserted

        refreshed = session.get(RedemptionClaim, claim.claim_id)
        assert refreshed.status == "EXPIRED"

    def test_expired_claim_frees_slot(self, session):
        """After expiry, the customer can claim the same rule again."""
        past = _now() - timedelta(seconds=1)
        claim = RedemptionClaim(
            claim_id=str(uuid.uuid4()),
            rule_id="REXP2",
            customer_id="CEXP2",
            quote_id=str(uuid.uuid4()),
            status="RESERVED",
            reserved_at=past - timedelta(hours=1),
            expires_at=past,
        )
        session.add(claim)
        session.flush()
        expire_stale_claims(session)

        # Now a new reservation should succeed
        cid = reserve_claim(session, "CEXP2", "REXP2", str(uuid.uuid4()))
        assert cid is not None

    def test_active_reserved_claim_not_expired(self, session):
        """Claims with future expires_at are not touched by expire_stale_claims."""
        cid = reserve_claim(session, "CY", "RY", str(uuid.uuid4()), ttl_seconds=3600)
        expire_stale_claims(session)
        claim = session.get(RedemptionClaim, cid)
        assert claim.status == "RESERVED"


# ── 30-day window ─────────────────────────────────────────────────────────────

class TestThirtyDayWindow:
    def test_redeemed_outside_30_days_allows_new_claim(self, session):
        """A REDEEMED claim older than 30 days does NOT block a new reservation."""
        old_time = _now() - timedelta(days=31)
        claim = RedemptionClaim(
            claim_id=str(uuid.uuid4()),
            rule_id="ROLD",
            customer_id="COLD",
            quote_id=str(uuid.uuid4()),
            status="REDEEMED",
            reserved_at=old_time,
            expires_at=old_time + timedelta(seconds=900),
            redeemed_at=old_time,
        )
        session.add(claim)
        session.flush()

        # Should be allowed since the REDEEMED claim is >30 days old
        cid = reserve_claim(session, "COLD", "ROLD", str(uuid.uuid4()))
        assert cid is not None


# ── has_active_claim ──────────────────────────────────────────────────────────

class TestHasActiveClaim:
    def test_no_claims_returns_false(self, session):
        assert has_active_claim(session, "CNONE", "RNONE") is False

    def test_reserved_claim_returns_true(self, session):
        reserve_claim(session, "CHC", "RHC", str(uuid.uuid4()))
        assert has_active_claim(session, "CHC", "RHC") is True

    def test_released_claim_returns_false(self, session):
        cid = reserve_claim(session, "CHD", "RHD", str(uuid.uuid4()))
        release_claim(session, cid)
        assert has_active_claim(session, "CHD", "RHD") is False


# ── commit_price_cart ─────────────────────────────────────────────────────────

def _line(lid, pid, qty, price):
    return CartLine(line_id=lid, product_id=pid, category_id="CAT",
                    quantity=qty, unit_price_minor=price)


def _cart(*lines, visit=1):
    return Cart(customer_id="CC1", currency="USD", visit_count=visit, lines=tuple(lines))


class TestCommitPricerClaims:
    def test_no_once_rules_no_claims(self, session):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        rules = [compile_rule(parse_rule({
            "rule_id": "P001", "type": "PERCENT_OFF",
            "product_ids": ["SHIRT"], "percent": 10, "priority": 0,
        }))]
        units = cart.expand_units()
        quote, result = commit_price_cart(cart, units, rules, session)
        assert quote.total_discount_minor == 200
        # No claims created
        from sqlalchemy import select
        claims = session.execute(
            select(RedemptionClaim).where(RedemptionClaim.customer_id == "CC1")
        ).scalars().all()
        assert all(c.rule_type_free for c in claims) if claims else True

    def test_once_rule_reserves_then_redeems(self, session):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        rules = [compile_rule(parse_rule({
            "rule_id": "O001", "type": "ONCE_PER_30_DAYS",
            "percent": 10, "priority": 0, "stackable": True,
        }))]
        units = cart.expand_units()
        quote, result = commit_price_cart(cart, units, rules, session, ttl_seconds=3600)
        assert quote.total_discount_minor > 0

        from sqlalchemy import select
        claims = session.execute(
            select(RedemptionClaim).where(
                RedemptionClaim.customer_id == "CC1",
                RedemptionClaim.rule_id == "O001",
            )
        ).scalars().all()
        assert len(claims) == 1
        assert claims[0].status == "REDEEMED"

    def test_once_rule_blocked_re_optimizes(self, session):
        """
        First call redeems O002. Second call for the same customer should:
        - Find O002 blocked (already claimed)
        - Re-optimize without O002
        - Return a quote without that promotion.
        """
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        once_rule = compile_rule(parse_rule({
            "rule_id": "O002", "type": "ONCE_PER_30_DAYS",
            "percent": 20, "priority": 0, "stackable": True,
        }))
        pct_rule = compile_rule(parse_rule({
            "rule_id": "P002", "type": "PERCENT_OFF",
            "product_ids": ["SHIRT"], "percent": 10, "priority": 0,
        }))
        rules = [once_rule, pct_rule]
        units = cart.expand_units()

        # First purchase: O002 redeemed (200 minor saving)
        q1, r1 = commit_price_cart(cart, units, rules, session, ttl_seconds=3600)
        once_savings = {p.rule_id: p.saving_minor for p in q1.promotions}
        assert "O002" in once_savings

        # Second purchase same customer: O002 blocked, falls back to P002 (10% = 200)
        q2, r2 = commit_price_cart(cart, units, rules, session, ttl_seconds=3600)
        promo_ids = {p.rule_id for p in q2.promotions}
        assert "O002" not in promo_ids
        # P002 fires: 10% of 2000 = 200
        assert q2.total_discount_minor == 200
