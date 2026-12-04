"""Tests for Pydantic rule validation — all 7 types, valid and invalid inputs."""
import pytest
from pydantic import ValidationError
from app.domain.rules import parse_rule

# Shared base fields every valid rule must have
_BASE = {"rule_id": "R001", "priority": 10}


class TestPercentOff:
    def _make(self, **kw):
        return {**_BASE, "type": "PERCENT_OFF", "product_ids": ["SKU_A"], "percent": 40, **kw}

    def test_valid_product_target(self):
        rule = parse_rule(self._make())
        assert rule.percent == 40.0
        assert rule.rule_id == "R001"

    def test_valid_category_target(self):
        rule = parse_rule({**_BASE, "type": "PERCENT_OFF", "category_ids": ["SHIRTS"], "percent": 15})
        assert rule.category_ids == ["SHIRTS"]

    def test_no_target_raises(self):
        with pytest.raises(ValidationError, match="product_ids or category_ids"):
            parse_rule({**_BASE, "type": "PERCENT_OFF", "percent": 40})

    def test_percent_zero_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(percent=0))

    def test_percent_over_100_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(percent=101))

    def test_max_discount_cap_accepted(self):
        rule = parse_rule(self._make(max_discount_minor=500))
        assert rule.max_discount_minor == 500


class TestFixedOff:
    def _make(self, **kw):
        return {**_BASE, "type": "FIXED_OFF", "product_ids": ["SKU_B"], "amount_minor": 500, **kw}

    def test_valid(self):
        rule = parse_rule(self._make())
        assert rule.amount_minor == 500

    def test_no_target_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "FIXED_OFF", "amount_minor": 100})

    def test_zero_amount_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(amount_minor=0))

    def test_negative_amount_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(amount_minor=-1))


class TestBuyXGetY:
    def _make(self, **kw):
        return {
            **_BASE, "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
            **kw,
        }

    def test_valid(self):
        rule = parse_rule(self._make())
        assert rule.buy_quantity == 2
        assert rule.get_quantity == 1

    def test_missing_buy_target_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "BUY_X_GET_Y", "buy_quantity": 2, "get_product_ids": ["CAP"]})

    def test_missing_get_target_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "BUY_X_GET_Y", "buy_product_ids": ["SHIRT"], "buy_quantity": 2})

    def test_zero_buy_quantity_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(buy_quantity=0))

    def test_buy_category_valid(self):
        rule = parse_rule({
            **_BASE, "type": "BUY_X_GET_Y",
            "buy_category_ids": ["TOPS"], "buy_quantity": 3,
            "get_category_ids": ["ACCESSORIES"], "get_quantity": 1,
        })
        assert rule.buy_category_ids == ["TOPS"]


class TestBundle:
    def _make(self, **kw):
        return {
            **_BASE, "type": "BUNDLE",
            "items": [{"product_id": "A"}, {"product_id": "B"}],
            "bundle_price_minor": 2500,
            **kw,
        }

    def test_valid(self):
        rule = parse_rule(self._make())
        assert rule.bundle_price_minor == 2500
        assert len(rule.items) == 2

    def test_single_item_raises(self):
        with pytest.raises(ValidationError, match="at least 2"):
            parse_rule(self._make(items=[{"product_id": "A"}]))

    def test_negative_price_raises(self):
        with pytest.raises(ValidationError):
            parse_rule(self._make(bundle_price_minor=-1))

    def test_zero_price_allowed(self):
        # A "free bundle" promo is a valid edge case
        rule = parse_rule(self._make(bundle_price_minor=0))
        assert rule.bundle_price_minor == 0


class TestOrderThreshold:
    def test_valid_percent(self):
        rule = parse_rule({**_BASE, "type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10})
        assert rule.percent == 10

    def test_valid_fixed(self):
        rule = parse_rule({**_BASE, "type": "ORDER_THRESHOLD", "threshold_minor": 5000, "amount_minor": 500})
        assert rule.amount_minor == 500

    def test_both_percent_and_fixed_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            parse_rule({**_BASE, "type": "ORDER_THRESHOLD",
                        "threshold_minor": 5000, "percent": 10, "amount_minor": 500})

    def test_neither_effect_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            parse_rule({**_BASE, "type": "ORDER_THRESHOLD", "threshold_minor": 5000})

    def test_zero_threshold_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "ORDER_THRESHOLD", "threshold_minor": 0, "percent": 10})


class TestNthVisit:
    def test_valid_percent(self):
        rule = parse_rule({**_BASE, "type": "NTH_VISIT", "nth": 3, "percent": 20})
        assert rule.nth == 3

    def test_valid_fixed(self):
        rule = parse_rule({**_BASE, "type": "NTH_VISIT", "nth": 5, "amount_minor": 300})
        assert rule.amount_minor == 300

    def test_zero_nth_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "NTH_VISIT", "nth": 0, "percent": 10})

    def test_neither_effect_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            parse_rule({**_BASE, "type": "NTH_VISIT", "nth": 3})


class TestOncePer30Days:
    def test_valid_order_level_percent(self):
        rule = parse_rule({**_BASE, "type": "ONCE_PER_30_DAYS", "percent": 25})
        assert rule.percent == 25
        assert rule.product_ids == []  # order-level (no target)

    def test_valid_item_level_fixed(self):
        rule = parse_rule({**_BASE, "type": "ONCE_PER_30_DAYS",
                           "amount_minor": 1000, "product_ids": ["SKU_X"]})
        assert rule.amount_minor == 1000
        assert "SKU_X" in rule.product_ids

    def test_neither_effect_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            parse_rule({**_BASE, "type": "ONCE_PER_30_DAYS"})

    def test_both_effects_raises(self):
        with pytest.raises(ValidationError, match="exactly one"):
            parse_rule({**_BASE, "type": "ONCE_PER_30_DAYS", "percent": 10, "amount_minor": 500})


class TestUnknownAndMissing:
    def test_unknown_type_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({**_BASE, "type": "MYSTERY_DEAL", "product_ids": ["X"]})

    def test_missing_rule_id_raises(self):
        with pytest.raises(ValidationError):
            parse_rule({"type": "PERCENT_OFF", "percent": 10, "product_ids": ["X"]})

    def test_stackable_field_defaults_false(self):
        rule = parse_rule({**_BASE, "type": "PERCENT_OFF", "product_ids": ["X"], "percent": 10})
        assert rule.stackable is False

    def test_exclusivity_group_optional(self):
        rule = parse_rule({**_BASE, "type": "PERCENT_OFF", "product_ids": ["X"],
                           "percent": 10, "exclusivity_group": "GROUP_A"})
        assert rule.exclusivity_group == "GROUP_A"
