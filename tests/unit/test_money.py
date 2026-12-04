"""Tests for integer minor-unit money utilities."""
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from app.domain.money import percent_off, cap_discount, lrm_spread


class TestPercentOff:
    def test_basic_40pct_shirt(self):
        # Spec greedy-wrong example: 40% off $20 shirt = $8
        assert percent_off(2000, 40) == 800

    def test_basic_15pct(self):
        assert percent_off(1000, 15) == 150

    def test_round_half_up_exactly_half(self):
        # 1% of 150 = 1.50 → rounds half-up to 2
        assert percent_off(150, 1) == 2

    def test_round_half_up_below_half(self):
        # 1% of 149 = 1.49 → rounds down to 1
        assert percent_off(149, 1) == 1

    def test_round_half_up_above_half(self):
        # 40% of 103 = 41.2 → rounds to 41
        assert percent_off(103, 40) == 41

    def test_100pct_takes_full_price(self):
        assert percent_off(999, 100) == 999

    def test_zero_price(self):
        assert percent_off(0, 40) == 0

    def test_greedy_wrong_total_saving(self):
        # Rule Y: 40% off both $20 shirts → 800 + 800 = 1600 saved, total = 3400
        shirt_saving = percent_off(2000, 40)
        assert shirt_saving * 2 == 1600
        assert 5000 - shirt_saving * 2 == 3400


class TestCapDiscount:
    def test_discount_below_eligible(self):
        assert cap_discount(500, 1000) == 500

    def test_discount_equals_eligible(self):
        assert cap_discount(1000, 1000) == 1000

    def test_discount_exceeds_eligible(self):
        # A discount never exceeds the eligible value (spec rule)
        assert cap_discount(1500, 1000) == 1000

    def test_negative_discount_clamped_to_zero(self):
        assert cap_discount(-10, 100) == 0

    def test_zero_eligible_gives_zero(self):
        assert cap_discount(100, 0) == 0


class TestLrmSpread:
    def test_spec_example_equal_lines(self):
        # Spec: 1000 over three equal $10 lines → 333, 333, 334
        result = lrm_spread(1000, [1000, 1000, 1000])
        assert result == [333, 333, 334]
        assert sum(result) == 1000

    def test_ties_go_to_last_line(self):
        # All remainders equal → only the last line gets the extra unit
        result = lrm_spread(10, [10, 10, 10])
        assert result[-1] == max(result)
        assert sum(result) == 10

    def test_exact_proportional_no_remainder(self):
        result = lrm_spread(100, [30, 20, 50])
        assert result == [30, 20, 50]

    def test_two_lines_uneven(self):
        result = lrm_spread(10, [3, 7])
        assert sum(result) == 10

    def test_zero_discount(self):
        assert lrm_spread(0, [100, 200]) == [0, 0]

    def test_single_line(self):
        assert lrm_spread(500, [999]) == [500]

    def test_empty_lines(self):
        assert lrm_spread(0, []) == []

    def test_one_minor_unit_over_three_lines(self):
        # Only the last line gets the 1-unit leftover
        result = lrm_spread(1, [1, 1, 1])
        assert result == [0, 0, 1]
        assert sum(result) == 1

    def test_partial_return_example(self):
        # Spec: return the line that carried 334 → refund = 1000 - 334 = 666
        allocations = lrm_spread(1000, [1000, 1000, 1000])
        assert allocations[2] == 334
        assert 1000 - allocations[2] == 666


@given(
    total=st.integers(min_value=0, max_value=10_000),
    values=st.lists(st.integers(min_value=0, max_value=10_000), min_size=1, max_size=20),
)
@settings(max_examples=500)
def test_lrm_sum_always_equals_total(total: int, values: list[int]) -> None:
    """Property: lrm_spread always distributes exactly total_discount."""
    result = lrm_spread(total, values)
    assert len(result) == len(values)
    assert sum(result) == total
    assert all(v >= 0 for v in result)
