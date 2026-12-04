"""
M2 tests: compiler, inverted index, and all 7 candidate generators.
Max-candidate answer: 50,000 (500 BUY_X_GET_Y rules × 100 combos each).
"""
import pytest
from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import (
    CandidateApplication,
    _BXGY_COMBO_LIMIT,
    candidate_count_report,
    generate_candidates,
)
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex


# ── helpers ───────────────────────────────────────────────────────────────────

def _line(lid, pid, qty, price, cat="CAT"):
    return CartLine(
        line_id=lid, product_id=pid, category_id=cat,
        quantity=qty, unit_price_minor=price,
    )


def _cart(*lines, visit=1):
    return Cart(customer_id="C1", currency="USD", visit_count=visit, lines=tuple(lines))


def _rule(type_, **kw):
    return compile_rule(parse_rule({"rule_id": "R001", "priority": 10, "type": type_, **kw}))


def _gen(cart, *rule_dicts):
    rules = [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rule_dicts)
    ]
    units = cart.expand_units()
    return generate_candidates(cart, units, RuleIndex(rules))


# ── compiler ──────────────────────────────────────────────────────────────────

class TestCompiler:
    def test_percent_off_fields(self):
        r = _rule("PERCENT_OFF", product_ids=["SKU_A"], percent=25.0)
        assert r.rule_type == "PERCENT_OFF"
        assert r.product_ids == frozenset({"SKU_A"})
        assert r.percent == 25.0
        assert r.is_order_level is False

    def test_fixed_off_fields(self):
        r = _rule("FIXED_OFF", product_ids=["SKU_B"], amount_minor=300)
        assert r.amount_minor == 300
        assert r.is_order_level is False

    def test_bxgy_fields(self):
        r = _rule("BUY_X_GET_Y",
                  buy_product_ids=["SHIRT"], buy_quantity=2,
                  get_product_ids=["CAP"], get_quantity=1)
        assert r.buy_product_ids == frozenset({"SHIRT"})
        assert r.buy_quantity == 2
        assert r.get_quantity == 1

    def test_bundle_fields(self):
        r = _rule("BUNDLE",
                  items=[{"product_id": "A"}, {"product_id": "B"}],
                  bundle_price_minor=1500)
        assert r.bundle_price_minor == 1500
        assert r.bundle_items == (("A", 1), ("B", 1))

    def test_order_threshold_is_order_level(self):
        r = _rule("ORDER_THRESHOLD", threshold_minor=5000, percent=10)
        assert r.is_order_level is True
        assert r.threshold_minor == 5000
        assert r.percent == 10.0

    def test_nth_visit_is_order_level(self):
        r = _rule("NTH_VISIT", nth=3, percent=20)
        assert r.is_order_level is True
        assert r.nth == 3

    def test_once_per_30_no_target_is_order_level(self):
        r = _rule("ONCE_PER_30_DAYS", percent=15)
        assert r.is_order_level is True

    def test_once_per_30_with_target_not_order_level(self):
        r = _rule("ONCE_PER_30_DAYS", percent=15, product_ids=["SKU"])
        assert r.is_order_level is False
        assert "SKU" in r.product_ids


# ── index ─────────────────────────────────────────────────────────────────────

class TestRuleIndex:
    def test_non_matching_product_excluded(self):
        r = _rule("PERCENT_OFF", product_ids=["SHOES"], percent=10)
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        idx = RuleIndex([r])
        assert idx.applicable_rules(cart.expand_units()) == []

    def test_matching_product_included(self):
        r = _rule("PERCENT_OFF", product_ids=["SHIRT"], percent=10)
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        idx = RuleIndex([r])
        assert len(idx.applicable_rules(cart.expand_units())) == 1

    def test_category_match(self):
        r = _rule("PERCENT_OFF", category_ids=["APPAREL"], percent=10)
        cart = _cart(_line("L1", "SHIRT", 1, 2000, "APPAREL"))
        idx = RuleIndex([r])
        assert len(idx.applicable_rules(cart.expand_units())) == 1

    def test_order_level_always_returned(self):
        r = _rule("ORDER_THRESHOLD", threshold_minor=1000, percent=5)
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        idx = RuleIndex([r])
        assert len(idx.applicable_rules(cart.expand_units())) == 1

    def test_no_duplicate_rules_returned(self):
        # Rule matches via both product_id and category_id — must appear exactly once.
        r = compile_rule(parse_rule({
            "rule_id": "R1", "priority": 0, "type": "PERCENT_OFF",
            "product_ids": ["SHIRT"], "category_ids": ["APPAREL"], "percent": 10,
        }))
        cart = _cart(_line("L1", "SHIRT", 2, 2000, "APPAREL"))
        idx = RuleIndex([r])
        assert len(idx.applicable_rules(cart.expand_units())) == 1

    def test_bxgy_indexed_by_buy_and_get_products(self):
        r = _rule("BUY_X_GET_Y",
                  buy_product_ids=["SHIRT"], buy_quantity=1,
                  get_product_ids=["CAP"], get_quantity=1)
        # Cart has only GET product; rule still found because CAP is in get_product_ids.
        cart = _cart(_line("L1", "CAP", 1, 1000))
        idx = RuleIndex([r])
        assert len(idx.applicable_rules(cart.expand_units())) == 1


# ── PERCENT_OFF ───────────────────────────────────────────────────────────────

class TestPercentOff:
    def test_basic_saving(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        cands = _gen(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        assert len(cands) == 1
        assert cands[0].saving_minor == 200

    def test_one_candidate_per_matching_unit(self):
        cart = _cart(_line("L1", "SHIRT", 3, 2000))
        cands = _gen(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        assert len(cands) == 3

    def test_max_discount_cap(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        cands = _gen(cart, {
            "type": "PERCENT_OFF", "product_ids": ["SHIRT"],
            "percent": 50, "max_discount_minor": 150,
        })
        assert cands[0].saving_minor == 150

    def test_non_matching_product_no_candidate(self):
        cart = _cart(_line("L1", "SHOES", 1, 2000))
        cands = _gen(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        assert cands == []

    def test_category_match(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000, "APPAREL"))
        cands = _gen(cart, {"type": "PERCENT_OFF", "category_ids": ["APPAREL"], "percent": 20})
        assert cands[0].saving_minor == 400

    def test_unit_mask_per_unit(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000))
        cands = _gen(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        assert cands[0].unit_mask == 1   # unit index 0 → bit 0
        assert cands[1].unit_mask == 2   # unit index 1 → bit 1

    def test_saving_capped_at_full_price(self):
        # 100% of 100 = 100 (equals unit price, still valid)
        cart = _cart(_line("L1", "CHEAP", 1, 100))
        cands = _gen(cart, {"type": "PERCENT_OFF", "product_ids": ["CHEAP"], "percent": 100})
        assert cands[0].saving_minor == 100


# ── FIXED_OFF ─────────────────────────────────────────────────────────────────

class TestFixedOff:
    def test_basic(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        cands = _gen(cart, {"type": "FIXED_OFF", "product_ids": ["SHIRT"], "amount_minor": 300})
        assert len(cands) == 1
        assert cands[0].saving_minor == 300

    def test_capped_at_unit_price(self):
        cart = _cart(_line("L1", "SHIRT", 1, 200))
        cands = _gen(cart, {"type": "FIXED_OFF", "product_ids": ["SHIRT"], "amount_minor": 500})
        assert cands[0].saving_minor == 200

    def test_multiple_units(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000))
        cands = _gen(cart, {"type": "FIXED_OFF", "product_ids": ["SHIRT"], "amount_minor": 300})
        assert len(cands) == 2

    def test_no_match(self):
        cart = _cart(_line("L1", "SHOES", 1, 2000))
        cands = _gen(cart, {"type": "FIXED_OFF", "product_ids": ["SHIRT"], "amount_minor": 300})
        assert cands == []


# ── BUY_X_GET_Y ───────────────────────────────────────────────────────────────

class TestBuyXGetY:
    def test_buy2_get1_basic(self):
        cart = _cart(
            _line("L1", "SHIRT", 2, 2000),
            _line("L2", "CAP", 1, 1000),
        )
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        })
        assert len(cands) == 1
        assert cands[0].saving_minor == 1000

    def test_not_enough_buy_units(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000), _line("L2", "CAP", 1, 1000))
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        })
        assert cands == []

    def test_cheapest_get_unit_free(self):
        cart = _cart(
            _line("L1", "SHIRT", 1, 3000),
            _line("L2", "CAP_A", 1, 800),
            _line("L3", "CAP_B", 1, 1200),
        )
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 1,
            "get_product_ids": ["CAP_A", "CAP_B"], "get_quantity": 1,
        })
        assert len(cands) == 1
        assert cands[0].saving_minor == 800   # cheapest CAP is free

    def test_buy_get_same_product_overlap(self):
        # 3 SHIRTs: buy 2, get cheapest 1 free
        cart = _cart(_line("L1", "SHIRT", 3, 2000))
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["SHIRT"], "get_quantity": 1,
        })
        assert len(cands) >= 1
        assert all(c.saving_minor == 2000 for c in cands)

    def test_capped_at_bxgy_limit(self):
        # 30 units, buy_qty=2 → C(30,2)=435 combos, capped at _BXGY_COMBO_LIMIT
        lines = [_line(f"L{i}", "PROD", 1, 1000) for i in range(30)]
        cart = _cart(*lines)
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["PROD"], "buy_quantity": 2,
            "get_product_ids": ["PROD"], "get_quantity": 1,
        })
        assert len(cands) == _BXGY_COMBO_LIMIT

    def test_unit_mask_includes_buy_and_get(self):
        cart = _cart(
            _line("L1", "SHIRT", 1, 2000),
            _line("L2", "CAP", 1, 1000),
        )
        cands = _gen(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 1,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        })
        # SHIRT → unit 0 (bit 0), CAP → unit 1 (bit 1) → mask = 0b11 = 3
        assert cands[0].unit_mask == 0b11


# ── BUNDLE ────────────────────────────────────────────────────────────────────

class TestBundle:
    def test_basic_bundle_saving(self):
        cart = _cart(
            _line("L1", "A", 1, 2000),
            _line("L2", "B", 1, 1500),
        )
        cands = _gen(cart, {
            "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 2500,
        })
        assert len(cands) == 1
        assert cands[0].saving_minor == 1000  # (2000+1500) - 2500

    def test_missing_item_no_candidate(self):
        cart = _cart(_line("L1", "A", 1, 2000))
        cands = _gen(cart, {
            "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 500,
        })
        assert cands == []

    def test_no_saving_no_candidate(self):
        cart = _cart(_line("L1", "A", 1, 1000), _line("L2", "B", 1, 1000))
        cands = _gen(cart, {
            "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 2000,
        })
        assert cands == []

    def test_multiple_non_overlapping_bundles(self):
        # 2 A's + 2 B's → 2 non-overlapping bundles
        cart = _cart(
            _line("L1", "A", 2, 1000),
            _line("L2", "B", 2, 800),
        )
        cands = _gen(cart, {
            "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 500,
        })
        assert len(cands) == 2
        assert cands[0].unit_mask & cands[1].unit_mask == 0   # masks don't overlap


# ── ORDER_THRESHOLD ───────────────────────────────────────────────────────────

class TestOrderThreshold:
    def test_generates_one_candidate(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert len(cands) == 1

    def test_saving_is_zero(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert cands[0].saving_minor == 0

    def test_threshold_fields_populated_percent(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert cands[0].threshold_minor == 5000
        assert cands[0].threshold_percent == 10.0
        assert cands[0].threshold_amount is None

    def test_threshold_fields_populated_fixed(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "amount_minor": 400})
        assert cands[0].threshold_amount == 400
        assert cands[0].threshold_percent is None

    def test_below_threshold_no_candidate(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert cands == []

    def test_unit_mask_is_zero(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        cands = _gen(cart, {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert cands[0].unit_mask == 0


# ── NTH_VISIT ─────────────────────────────────────────────────────────────────

class TestNthVisit:
    def test_applies_on_matching_visit(self):
        cart = _cart(_line("L1", "X", 1, 5000), visit=3)
        cands = _gen(cart, {"type": "NTH_VISIT", "nth": 3, "percent": 20})
        assert len(cands) == 1
        assert cands[0].saving_minor == 1000

    def test_no_candidate_on_wrong_visit(self):
        cart = _cart(_line("L1", "X", 1, 5000), visit=2)
        cands = _gen(cart, {"type": "NTH_VISIT", "nth": 3, "percent": 20})
        assert cands == []

    def test_fixed_amount(self):
        cart = _cart(_line("L1", "X", 1, 5000), visit=5)
        cands = _gen(cart, {"type": "NTH_VISIT", "nth": 5, "amount_minor": 300})
        assert cands[0].saving_minor == 300

    def test_unit_mask_is_zero(self):
        cart = _cart(_line("L1", "X", 1, 5000), visit=1)
        cands = _gen(cart, {"type": "NTH_VISIT", "nth": 1, "percent": 10})
        assert cands[0].unit_mask == 0

    def test_visit_off_by_one_no_candidate(self):
        cart = _cart(_line("L1", "X", 1, 5000), visit=4)
        cands = _gen(cart, {"type": "NTH_VISIT", "nth": 3, "percent": 20})
        assert cands == []


# ── ONCE_PER_30_DAYS ──────────────────────────────────────────────────────────

class TestOncePer30:
    def test_order_level_percent(self):
        cart = _cart(_line("L1", "X", 1, 4000))
        cands = _gen(cart, {"type": "ONCE_PER_30_DAYS", "percent": 25})
        assert len(cands) == 1
        assert cands[0].saving_minor == 1000
        assert cands[0].unit_mask == 0

    def test_order_level_fixed_amount(self):
        cart = _cart(_line("L1", "X", 1, 4000))
        cands = _gen(cart, {"type": "ONCE_PER_30_DAYS", "amount_minor": 500})
        assert cands[0].saving_minor == 500

    def test_item_level_matches_product(self):
        cart = _cart(_line("L1", "SKU_X", 2, 1000))
        cands = _gen(cart, {
            "type": "ONCE_PER_30_DAYS",
            "amount_minor": 200, "product_ids": ["SKU_X"],
        })
        assert len(cands) == 2
        assert all(c.saving_minor == 200 for c in cands)
        assert all(c.unit_mask != 0 for c in cands)

    def test_item_level_no_match(self):
        cart = _cart(_line("L1", "SKU_Y", 1, 1000))
        cands = _gen(cart, {
            "type": "ONCE_PER_30_DAYS",
            "amount_minor": 200, "product_ids": ["SKU_X"],
        })
        assert cands == []


# ── ineligible filter ─────────────────────────────────────────────────────────

class TestIneligibleFilter:
    def test_ineligible_rule_skipped(self):
        r = compile_rule(parse_rule({
            "rule_id": "BAD", "priority": 0,
            "type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10,
        }))
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        units = cart.expand_units()
        idx = RuleIndex([r])
        cands = generate_candidates(cart, units, idx, ineligible_promo_ids=frozenset({"BAD"}))
        assert cands == []


# ── max candidate count ───────────────────────────────────────────────────────

class TestMaxCandidateCount:
    def test_50000_candidates(self):
        """
        Worst-case: 500 BUY_X_GET_Y rules, 30 units (1 per line), all same product.
        buy_quantity=2 → C(30,2)=435 combos per rule, capped at _BXGY_COMBO_LIMIT=100.
        Max total = 500 × 100 = 50,000.
        """
        lines = [_line(f"L{i}", "PROD", 1, 1000) for i in range(30)]
        cart = _cart(*lines)
        units = cart.expand_units()
        assert len(units) == 30

        rules = [
            compile_rule(parse_rule({
                "rule_id": f"R{i:03}", "priority": 0,
                "type": "BUY_X_GET_Y",
                "buy_product_ids": ["PROD"], "buy_quantity": 2,
                "get_product_ids": ["PROD"], "get_quantity": 1,
            }))
            for i in range(500)
        ]
        idx = RuleIndex(rules)
        cands = generate_candidates(cart, units, idx)

        assert len(cands) == 500 * _BXGY_COMBO_LIMIT  # 50,000

    def test_candidate_count_report(self):
        lines = [_line(f"L{i}", "PROD", 1, 1000) for i in range(30)]
        cart = _cart(*lines)
        units = cart.expand_units()
        rules = [
            compile_rule(parse_rule({
                "rule_id": f"R{i:03}", "priority": 0,
                "type": "BUY_X_GET_Y",
                "buy_product_ids": ["PROD"], "buy_quantity": 2,
                "get_product_ids": ["PROD"], "get_quantity": 1,
            }))
            for i in range(10)
        ]
        report = candidate_count_report(cart, units, rules)
        assert report["BUY_X_GET_Y"] == 10 * _BXGY_COMBO_LIMIT
        assert report["TOTAL"] == report["BUY_X_GET_Y"]
