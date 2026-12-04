"""M8: FastAPI endpoint tests using TestClient with dependency injection override."""
from __future__ import annotations
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_active_rules, get_db
from app.db.models import Base
from app.domain.rules import parse_rule
from app.engine.compiler import compile_rule
from app.main import app


# ── test infrastructure ───────────────────────────────────────────────────────

def _rules(*rule_dicts):
    return [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rule_dicts)
    ]


def _make_client(rules=None, db_session=None):
    """Return a TestClient with dependency overrides."""
    if rules is not None:
        app.dependency_overrides[get_active_rules] = lambda: rules
    if db_session is not None:
        app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


@pytest.fixture(scope="module")
def sqlite_engine():
    # StaticPool + check_same_thread=False: ensures all sessions share one in-memory DB,
    # even when FastAPI routes run in a thread pool (otherwise each thread gets its own empty DB).
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def sqlite_session(sqlite_engine):
    Session = sessionmaker(bind=sqlite_engine, autocommit=False, autoflush=False)
    s = Session()
    yield s
    s.rollback()
    s.close()


# ── health check ──────────────────────────────────────────────────────────────

class TestHealth:
    def test_health_ok(self):
        client = TestClient(app)
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


# ── POST /quotes ──────────────────────────────────────────────────────────────

class TestCreateQuote:
    def _post_quote(self, payload, rules=None):
        client = _make_client(rules=rules or [])
        return client.post("/api/v1/quotes", json=payload)

    def test_no_rules_zero_discount(self):
        resp = self._post_quote({
            "customer_id": "C1",
            "lines": [{"line_id": "L1", "product_id": "SHIRT",
                        "category_id": "APP", "quantity": 1, "unit_price_minor": 2000}],
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_discount_minor"] == 0
        assert body["total_minor"] == 2000
        assert body["subtotal_minor"] == 2000

    def test_percent_off_discount(self):
        rules = _rules({"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20})
        resp = self._post_quote(
            {
                "customer_id": "C1",
                "lines": [{"line_id": "L1", "product_id": "SHIRT",
                            "category_id": "APP", "quantity": 1, "unit_price_minor": 2000}],
            },
            rules=rules,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_discount_minor"] == 400  # 20% of 2000
        assert body["total_minor"] == 1600

    def test_bxgy_discount(self):
        rules = _rules({
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        })
        resp = self._post_quote(
            {
                "customer_id": "C1",
                "lines": [
                    {"line_id": "L1", "product_id": "SHIRT",
                     "category_id": "APP", "quantity": 2, "unit_price_minor": 2000},
                    {"line_id": "L2", "product_id": "CAP",
                     "category_id": "ACC", "quantity": 1, "unit_price_minor": 1000},
                ],
            },
            rules=rules,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_discount_minor"] == 1000  # 1 cap free
        assert body["total_minor"] == 4000

    def test_quote_has_promotion_trace(self):
        rules = _rules({"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        resp = self._post_quote(
            {
                "customer_id": "C1",
                "lines": [{"line_id": "L1", "product_id": "SHIRT",
                            "category_id": "APP", "quantity": 1, "unit_price_minor": 1000}],
            },
            rules=rules,
        )
        body = resp.json()
        assert len(body["promotions"]) == 1
        assert body["promotions"][0]["rule_type"] == "PERCENT_OFF"
        assert body["promotions"][0]["saving_minor"] == 100

    def test_lrm_sum_invariant_in_response(self):
        rules = _rules({"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        resp = self._post_quote(
            {
                "customer_id": "C1",
                "lines": [
                    {"line_id": "L1", "product_id": "SHIRT",
                     "category_id": "APP", "quantity": 1, "unit_price_minor": 2000},
                    {"line_id": "L2", "product_id": "SHIRT",
                     "category_id": "APP", "quantity": 1, "unit_price_minor": 1000},
                ],
            },
            rules=rules,
        )
        body = resp.json()
        line_discounts = sum(la["discount_minor"] for la in body["lines"])
        assert line_discounts == body["total_discount_minor"]

    def test_optimal_flag_in_response(self):
        resp = self._post_quote({
            "customer_id": "C1",
            "lines": [{"line_id": "L1", "product_id": "SHIRT",
                        "category_id": "APP", "quantity": 1, "unit_price_minor": 1000}],
        })
        assert resp.json()["optimal"] is True

    def test_missing_lines_422(self):
        client = _make_client(rules=[])
        resp = client.post("/api/v1/quotes", json={"customer_id": "C1", "lines": []})
        assert resp.status_code == 422

    def test_negative_unit_price_422(self):
        client = _make_client(rules=[])
        resp = client.post("/api/v1/quotes", json={
            "customer_id": "C1",
            "lines": [{"line_id": "L1", "product_id": "P", "category_id": "C",
                        "quantity": 1, "unit_price_minor": -1}],
        })
        assert resp.status_code == 422

    def test_aptos_spec_case(self):
        """2 shirts @2000 + 1 cap @1000. B&B picks PERCENT_OFF 40% → saves 1600."""
        rules = [
            compile_rule(parse_rule({
                "rule_id": "RX", "priority": 10,
                "type": "BUY_X_GET_Y",
                "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
                "get_product_ids": ["CAP"], "get_quantity": 1,
            })),
            compile_rule(parse_rule({
                "rule_id": "RY", "priority": 5,
                "type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 40,
            })),
        ]
        resp = self._post_quote(
            {
                "customer_id": "C1",
                "lines": [
                    {"line_id": "L1", "product_id": "SHIRT",
                     "category_id": "APP", "quantity": 2, "unit_price_minor": 2000},
                    {"line_id": "L2", "product_id": "CAP",
                     "category_id": "ACC", "quantity": 1, "unit_price_minor": 1000},
                ],
            },
            rules=rules,
        )
        body = resp.json()
        assert body["total_discount_minor"] == 1600
        assert body["total_minor"] == 3400


# ── POST /orders ──────────────────────────────────────────────────────────────

class TestCreateOrder:
    def test_order_stores_quote(self, sqlite_session):
        rules = _rules({"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        client = _make_client(rules=rules, db_session=sqlite_session)
        resp = client.post("/api/v1/orders", json={
            "customer_id": "CO1",
            "lines": [{"line_id": "L1", "product_id": "SHIRT",
                        "category_id": "APP", "quantity": 1, "unit_price_minor": 2000}],
        })
        assert resp.status_code == 201
        body = resp.json()
        assert body["total_discount_minor"] == 200

        # Verify stored in DB
        from sqlalchemy import select
        from app.db.models import Quote as QuoteRow
        row = sqlite_session.execute(
            select(QuoteRow).where(QuoteRow.quote_id == body["quote_id"])
        ).scalar_one_or_none()
        assert row is not None
        assert row.total_discount_minor == 200

    def test_order_returns_201(self, sqlite_session):
        rules = _rules()
        client = _make_client(rules=rules, db_session=sqlite_session)
        resp = client.post("/api/v1/orders", json={
            "customer_id": "CO2",
            "lines": [{"line_id": "L1", "product_id": "P",
                        "category_id": "C", "quantity": 1, "unit_price_minor": 1000}],
        })
        assert resp.status_code == 201


# ── GET /quotes/{quote_id} ────────────────────────────────────────────────────

class TestGetQuote:
    def test_get_stored_quote(self, sqlite_session):
        rules = _rules({"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 15})
        client = _make_client(rules=rules, db_session=sqlite_session)

        # Create an order first
        create_resp = client.post("/api/v1/orders", json={
            "customer_id": "CG1",
            "lines": [{"line_id": "L1", "product_id": "SHIRT",
                        "category_id": "APP", "quantity": 1, "unit_price_minor": 2000}],
        })
        quote_id = create_resp.json()["quote_id"]

        # Retrieve it
        get_resp = client.get(f"/api/v1/quotes/{quote_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["quote_id"] == quote_id

    def test_get_nonexistent_quote_404(self, sqlite_session):
        client = _make_client(rules=[], db_session=sqlite_session)
        resp = client.get(f"/api/v1/quotes/{uuid.uuid4()}")
        assert resp.status_code == 404
