"""
M6: ORM model tests using SQLite in-memory.
Verifies table creation, CRUD, and index existence without PostgreSQL.
"""
from __future__ import annotations
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, PromotionRule, Quote, RedemptionClaim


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


# ── Schema existence ──────────────────────────────────────────────────────────

class TestSchemaCreation:
    def test_all_tables_exist(self, engine):
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert "promotion_rules" in tables
        assert "quotes" in tables
        assert "redemption_claims" in tables

    def test_promotion_rules_columns(self, engine):
        insp = inspect(engine)
        cols = {c["name"] for c in insp.get_columns("promotion_rules")}
        for name in ("rule_id", "rule_type", "enabled", "priority", "stackable",
                     "exclusivity_group", "starts_at", "ends_at", "config",
                     "created_at", "updated_at"):
            assert name in cols, f"Missing column: {name}"

    def test_quotes_columns(self, engine):
        insp = inspect(engine)
        cols = {c["name"] for c in insp.get_columns("quotes")}
        for name in ("quote_id", "customer_id", "currency", "subtotal_minor",
                     "total_discount_minor", "total_minor", "line_allocations",
                     "promotions", "optimal", "created_at"):
            assert name in cols, f"Missing column: {name}"

    def test_redemption_claims_columns(self, engine):
        insp = inspect(engine)
        cols = {c["name"] for c in insp.get_columns("redemption_claims")}
        for name in ("claim_id", "rule_id", "customer_id", "quote_id", "status",
                     "reserved_at", "expires_at", "redeemed_at", "released_at"):
            assert name in cols, f"Missing column: {name}"

    def test_indexes_exist(self, engine):
        insp = inspect(engine)
        quote_idxs = {i["name"] for i in insp.get_indexes("quotes")}
        claim_idxs = {i["name"] for i in insp.get_indexes("redemption_claims")}
        assert "ix_quotes_customer_created" in quote_idxs
        assert "ix_claims_customer_rule_status" in claim_idxs
        assert "ix_claims_expires_at" in claim_idxs


# ── PromotionRule CRUD ────────────────────────────────────────────────────────

class TestPromotionRuleCRUD:
    def test_insert_and_query(self, session):
        rule = PromotionRule(
            rule_id="R001",
            rule_type="PERCENT_OFF",
            enabled=True,
            priority=5,
            stackable=False,
            config={"product_ids": ["SHIRT"], "percent": 20},
        )
        session.add(rule)
        session.flush()

        fetched = session.get(PromotionRule, "R001")
        assert fetched is not None
        assert fetched.rule_type == "PERCENT_OFF"
        assert fetched.config["percent"] == 20

    def test_disabled_rule(self, session):
        rule = PromotionRule(
            rule_id="R002",
            rule_type="FIXED_OFF",
            enabled=False,
            config={"product_ids": ["CAP"], "amount_minor": 100},
        )
        session.add(rule)
        session.flush()

        fetched = session.get(PromotionRule, "R002")
        assert fetched.enabled is False

    def test_exclusivity_group_nullable(self, session):
        rule = PromotionRule(
            rule_id="R003",
            rule_type="PERCENT_OFF",
            config={"product_ids": ["P"], "percent": 10},
        )
        session.add(rule)
        session.flush()

        fetched = session.get(PromotionRule, "R003")
        assert fetched.exclusivity_group is None


# ── Quote CRUD ────────────────────────────────────────────────────────────────

class TestQuoteCRUD:
    def test_insert_and_query(self, session):
        qid = str(uuid.uuid4())
        q = Quote(
            quote_id=qid,
            customer_id="C1",
            currency="USD",
            subtotal_minor=5000,
            total_discount_minor=1000,
            total_minor=4000,
            line_allocations=[
                {"line_id": "L1", "original_minor": 4000,
                 "discount_minor": 800, "final_minor": 3200},
                {"line_id": "L2", "original_minor": 1000,
                 "discount_minor": 200, "final_minor": 800},
            ],
            promotions=[
                {"rule_id": "R001", "rule_type": "PERCENT_OFF",
                 "saving_minor": 1000, "affected_line_ids": ["L1"]},
            ],
            optimal=True,
        )
        session.add(q)
        session.flush()

        fetched = session.get(Quote, qid)
        assert fetched is not None
        assert fetched.total_minor == 4000
        assert len(fetched.line_allocations) == 2
        assert fetched.line_allocations[0]["line_id"] == "L1"
        assert len(fetched.promotions) == 1

    def test_optimal_flag_stored(self, session):
        qid = str(uuid.uuid4())
        q = Quote(
            quote_id=qid,
            customer_id="C2",
            currency="USD",
            subtotal_minor=1000,
            total_discount_minor=0,
            total_minor=1000,
            line_allocations=[],
            promotions=[],
            optimal=False,
        )
        session.add(q)
        session.flush()
        assert session.get(Quote, qid).optimal is False


# ── RedemptionClaim CRUD ──────────────────────────────────────────────────────

class TestRedemptionClaimCRUD:
    def test_insert_reserved_claim(self, session):
        now = datetime.now(timezone.utc)
        cid = str(uuid.uuid4())
        claim = RedemptionClaim(
            claim_id=cid,
            rule_id="R001",
            customer_id="C1",
            quote_id=str(uuid.uuid4()),
            status="RESERVED",
            reserved_at=now,
            expires_at=now,
        )
        session.add(claim)
        session.flush()

        fetched = session.get(RedemptionClaim, cid)
        assert fetched is not None
        assert fetched.status == "RESERVED"
        assert fetched.redeemed_at is None

    def test_status_transitions(self, session):
        now = datetime.now(timezone.utc)
        cid = str(uuid.uuid4())
        claim = RedemptionClaim(
            claim_id=cid,
            rule_id="R002",
            customer_id="C3",
            quote_id=str(uuid.uuid4()),
            status="RESERVED",
            reserved_at=now,
            expires_at=now,
        )
        session.add(claim)
        session.flush()

        claim.status = "REDEEMED"
        claim.redeemed_at = now
        session.flush()

        fetched = session.get(RedemptionClaim, cid)
        assert fetched.status == "REDEEMED"
        assert fetched.redeemed_at is not None


# ── Migration script syntax check ─────────────────────────────────────────────

class TestMigrationScript:
    def test_migration_importable(self):
        import importlib.util
        import pathlib
        path = pathlib.Path("alembic/versions/0001_initial_schema.py")
        spec = importlib.util.spec_from_file_location("migration_0001", path)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)  # type: ignore[union-attr]
        assert hasattr(m, "upgrade")
        assert hasattr(m, "downgrade")
        assert m.revision == "0001"
        assert m.down_revision is None
