"""Tests for cart model and unit expansion."""
from app.domain.cart import Cart, CartLine, CartUnit


def _line(line_id: str, product_id: str, qty: int, price: int,
          category_id: str = "CAT") -> CartLine:
    return CartLine(line_id=line_id, product_id=product_id,
                    category_id=category_id, quantity=qty, unit_price_minor=price)


def _cart(*lines: CartLine, visit: int = 1) -> Cart:
    return Cart(customer_id="CUST1", currency="USD",
                visit_count=visit, lines=tuple(lines))


class TestExpansion:
    def test_qty_1_produces_one_unit(self):
        units = _cart(_line("L1", "SHIRT", 1, 2000)).expand_units()
        assert len(units) == 1

    def test_qty_3_produces_three_units(self):
        units = _cart(_line("L1", "SHIRT", 3, 2000)).expand_units()
        assert len(units) == 3
        assert [u.unit_index for u in units] == [1, 2, 3]

    def test_two_lines_sum_to_correct_unit_count(self):
        units = _cart(
            _line("L1", "SHIRT", 2, 2000),
            _line("L2", "CAP", 1, 1000),
        ).expand_units()
        assert len(units) == 3

    def test_unit_labels_match_spec_format(self):
        # Spec trace shows "shirt#1", "shirt#2" — we use product_id#unit_index
        units = _cart(_line("L1", "SHIRT", 2, 2000)).expand_units()
        assert units[0].label == "SHIRT#1"
        assert units[1].label == "SHIRT#2"

    def test_all_units_carry_parent_line_data(self):
        units = _cart(_line("L1", "SHIRT", 2, 2000, "APPAREL")).expand_units()
        assert all(u.line_id == "L1" for u in units)
        assert all(u.category_id == "APPAREL" for u in units)
        assert all(u.unit_price_minor == 2000 for u in units)

    def test_units_are_immutable(self):
        unit = _cart(_line("L1", "X", 1, 100)).expand_units()[0]
        try:
            unit.unit_price_minor = 999  # type: ignore[misc]
            assert False, "should have raised"
        except (AttributeError, TypeError):
            pass   # frozen dataclass correctly prevents mutation


class TestSubtotal:
    def test_single_line_subtotal(self):
        # 2 shirts × $20 = $40 = 4000 minor units
        assert _cart(_line("L1", "SHIRT", 2, 2000)).subtotal_minor == 4000

    def test_greedy_wrong_cart_subtotal(self):
        # Spec example: 2 shirts @$20 + 1 cap @$10 → $50 = 5000
        cart = _cart(
            _line("L1", "SHIRT", 2, 2000),
            _line("L2", "CAP", 1, 1000),
        )
        assert cart.subtotal_minor == 5000

    def test_visit_count_stored(self):
        cart = _cart(_line("L1", "X", 1, 100), visit=5)
        assert cart.visit_count == 5
