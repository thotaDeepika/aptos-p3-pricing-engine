"""M5: LRM spread, audit trace, and refund calculation tests."""
import pytest
from app.domain.cart import Cart, CartLine
from app.domain.money import lrm_spread
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import OptimizationResult, optimize
from app.engine.pricer import LineAllocation, PromotionTrace, Quote, compute_refund, price_cart


# ── helpers ───────────────────────────────────────────────────────────────────

def _line(lid, pid, qty, price, cat="CAT"):
    return CartLine(line_id=lid, product_id=pid, category_id=cat,
                    quantity=qty, unit_price_minor=price)


def _cart(*lines, visit=1):
    return Cart(customer_id="C1", currency="USD", visit_count=visit, lines=tuple(lines))


def _quote(cart, *rule_dicts):
    rules = [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rule_dicts)
    ]
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    return price_cart(cart, units, result)


def _empty_quote(cart):
    units = cart.expand_units()
    result = OptimizationResult(
        selected=(), total_saving_minor=0, optimal=True,
        nodes_explored=0, nodes_pruned=0, nodes_memoized=0,
    )
    return price_cart(cart, units, result)


# ── LRM spread ────────────────────────────────────────────────────────────────

class TestLRMSpread:
    def test_sum_of_line_discounts_equals_total(self):
        """LRM invariant: sum(line.discount_minor) == total_discount_minor."""
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        assert sum(la.discount_minor for la in quote.lines) == quote.total_discount_minor

    def test_zero_discount_all_lines_zero(self):
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        quote = _quote(cart, {"type": "PERCENT_OFF", "product_ids": ["HAT"], "percent": 10})
        assert quote.total_discount_minor == 0
        assert all(la.discount_minor == 0 for la in quote.lines)
        assert quote.total_minor == quote.subtotal_minor

    def test_lrm_no_rounding_loss(self):
        """LRM spread of 1 minor unit across 3 equal lines sums to 1."""
        result = lrm_spread(1, [100, 100, 100])
        assert sum(result) == 1
        assert result.count(1) == 1
        assert result.count(0) == 2

    def test_lrm_proportional_allocation(self):
        """Line with larger subtotal receives larger discount share."""
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 100))
        quote = _quote(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10})
        l1 = next(la for la in quote.lines if la.line_id == "L1")
        l2 = next(la for la in quote.lines if la.line_id == "L2")
        # L1 subtotal 4000, L2 subtotal 100 — L1 gets almost all discount
        assert l1.discount_minor >= l2.discount_minor

    def test_single_line_gets_full_discount(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        quote = _quote(cart, {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 25})
        assert len(quote.lines) == 1
        la = quote.lines[0]
        assert la.discount_minor == quote.total_discount_minor

    def test_multiline_sum_invariant_with_odd_discount(self):
        """Odd total_discount distributes without loss across 3 lines."""
        cart = _cart(
            _line("L1", "P", 1, 300),
            _line("L2", "P", 1, 300),
            _line("L3", "P", 1, 300),
        )
        # NTH_VISIT gives 100 minor units order discount (100 is not divisible by 3)
        quote = _quote(cart,
            {"type": "NTH_VISIT", "nth": 1, "amount_minor": 100},
        )
        assert sum(la.discount_minor for la in quote.lines) == 100


# ── Quote fields ──────────────────────────────────────────────────────────────

class TestQuoteFields:
    def test_total_minor_equals_subtotal_minus_discount(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 25},
        )
        assert quote.total_minor == quote.subtotal_minor - quote.total_discount_minor

    def test_line_final_minor_equals_original_minus_discount(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        for la in quote.lines:
            assert la.final_minor == la.original_minor - la.discount_minor

    def test_quote_id_stable_when_provided(self):
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        rules = [compile_rule(parse_rule({
            "rule_id": "R0", "type": "PERCENT_OFF",
            "product_ids": ["SHIRT"], "percent": 10, "priority": 0,
        }))]
        units = cart.expand_units()
        cands = generate_candidates(cart, units, RuleIndex(rules))
        result = optimize(cands, cart)
        quote = price_cart(cart, units, result, quote_id="Q-TEST-123")
        assert quote.quote_id == "Q-TEST-123"

    def test_quote_id_auto_generated(self):
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        quote = _empty_quote(cart)
        assert quote.quote_id  # non-empty
        # Two calls give different IDs
        quote2 = _empty_quote(cart)
        assert quote.quote_id != quote2.quote_id

    def test_subtotal_minor_equals_cart_subtotal(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 500))
        quote = _empty_quote(cart)
        assert quote.subtotal_minor == cart.subtotal_minor
        assert quote.subtotal_minor == 4500


# ── Audit trace ───────────────────────────────────────────────────────────────

class TestAuditTrace:
    def test_percent_off_trace(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        assert len(quote.promotions) == 1
        p = quote.promotions[0]
        assert p.rule_id == "R000"
        assert p.rule_type == "PERCENT_OFF"
        assert p.saving_minor == 400  # 20% of 2000
        assert "L1" in p.affected_line_ids

    def test_bxgy_trace_covers_buy_and_get_lines(self):
        cart = _cart(
            _line("L1", "SHIRT", 2, 2000),
            _line("L2", "CAP", 1, 1000),
        )
        quote = _quote(cart, {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"], "get_quantity": 1,
        })
        assert len(quote.promotions) == 1
        p = quote.promotions[0]
        assert p.saving_minor == 1000
        assert "L1" in p.affected_line_ids
        assert "L2" in p.affected_line_ids

    def test_order_threshold_trace(self):
        cart = _cart(_line("L1", "SHIRT", 1, 6000))
        quote = _quote(cart,
            {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10},
        )
        assert len(quote.promotions) == 1
        p = quote.promotions[0]
        assert p.rule_type == "ORDER_THRESHOLD"
        assert p.saving_minor == 600  # 10% of 6000

    def test_order_level_trace_attributes_to_all_lines(self):
        """NTH_VISIT (mask=0) should attribute to all lines."""
        cart = _cart(
            _line("L1", "SHIRT", 1, 1000),
            _line("L2", "CAP", 1, 500),
            visit=2,
        )
        quote = _quote(cart, {"type": "NTH_VISIT", "nth": 2, "amount_minor": 200})
        assert len(quote.promotions) == 1
        p = quote.promotions[0]
        assert "L1" in p.affected_line_ids
        assert "L2" in p.affected_line_ids

    def test_no_promotions_when_threshold_not_met(self):
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        quote = _quote(cart,
            {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10},
        )
        assert len(quote.promotions) == 0
        assert quote.total_discount_minor == 0

    def test_multiple_promotions_all_traced(self):
        cart = _cart(_line("L1", "SHIRT", 1, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(
            cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10, "stackable": True},
            {"type": "PERCENT_OFF", "product_ids": ["CAP"], "percent": 10, "stackable": True},
        )
        # Both rules are stackable so both should fire
        assert len(quote.promotions) == 2
        rule_ids = {p.rule_id for p in quote.promotions}
        assert "R000" in rule_ids
        assert "R001" in rule_ids


# ── Refund calculation ────────────────────────────────────────────────────────

class TestRefund:
    def test_full_return_refunds_total_minor(self):
        """Returning all lines refunds exactly total_minor."""
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        returned = frozenset(la.line_id for la in quote.lines)
        assert compute_refund(quote, returned) == quote.total_minor

    def test_partial_return_refunds_line_final_minor(self):
        """Returning one line refunds that line's final_minor."""
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        l2 = next(la for la in quote.lines if la.line_id == "L2")
        refund = compute_refund(quote, frozenset(["L2"]))
        assert refund == l2.final_minor

    def test_no_lines_returned_refund_zero(self):
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        quote = _empty_quote(cart)
        assert compute_refund(quote, frozenset()) == 0

    def test_refund_no_discount_equals_original_price(self):
        """With no discount, refund of a line = its original price."""
        cart = _cart(_line("L1", "SHIRT", 1, 1000), _line("L2", "CAP", 1, 500))
        quote = _empty_quote(cart)
        refund_l1 = compute_refund(quote, frozenset(["L1"]))
        assert refund_l1 == 1000

    def test_refund_with_lrm_discount(self):
        """
        Shirt line: 4000 original. CAP: 1000. 20% off shirts → 800 discount.
        LRM: shirts get 800×4000/5000 = 640, cap gets 160.
        Returning SHIRT: refund = 4000-640 = 3360.
        Returning CAP: refund = 1000-160 = 840.
        Total both: 3360+840 = 4200 = total_minor.
        """
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        # Verify the total discount
        assert quote.total_discount_minor == 800  # 2×200=400? No: 20% of 4000=800
        refund_shirt = compute_refund(quote, frozenset(["L1"]))
        refund_cap = compute_refund(quote, frozenset(["L2"]))
        assert refund_shirt + refund_cap == quote.total_minor

    def test_refund_unknown_line_id_ignored(self):
        """Returning a line_id not in the cart contributes 0."""
        cart = _cart(_line("L1", "SHIRT", 1, 1000))
        quote = _empty_quote(cart)
        refund = compute_refund(quote, frozenset(["L1", "L999"]))
        assert refund == 1000  # only L1 exists


# ── Aptos spec case end-to-end ────────────────────────────────────────────────

class TestAptosSpecCaseE2E:
    """
    Spec: 2 shirts @2000 + 1 cap @1000.
    Rule X (BXGY priority=10): buy 2 shirts → cap free.
    Rule Y (PERCENT_OFF priority=5): 40% off shirts.
    B&B picks Rule Y: total discount 1600, final total 3400.
    """

    def test_quote_total_minor(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(
            cart,
            {"type": "BUY_X_GET_Y", "priority": 10,
             "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
             "get_product_ids": ["CAP"], "get_quantity": 1},
            {"type": "PERCENT_OFF", "priority": 5,
             "product_ids": ["SHIRT"], "percent": 40},
        )
        assert quote.total_discount_minor == 1600
        assert quote.total_minor == 3400

    def test_quote_lrm_sum_invariant(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(
            cart,
            {"type": "BUY_X_GET_Y", "priority": 10,
             "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
             "get_product_ids": ["CAP"], "get_quantity": 1},
            {"type": "PERCENT_OFF", "priority": 5,
             "product_ids": ["SHIRT"], "percent": 40},
        )
        assert sum(la.discount_minor for la in quote.lines) == 1600

    def test_full_refund_equals_total_minor(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        quote = _quote(
            cart,
            {"type": "BUY_X_GET_Y", "priority": 10,
             "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
             "get_product_ids": ["CAP"], "get_quantity": 1},
            {"type": "PERCENT_OFF", "priority": 5,
             "product_ids": ["SHIRT"], "percent": 40},
        )
        refund = compute_refund(quote, frozenset(["L1", "L2"]))
        assert refund == quote.total_minor  # 3400
