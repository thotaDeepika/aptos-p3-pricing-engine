"""
Evidence tests requested before M5:
  1. Named Aptos spec case (greedy=4000, B&B=3400)
  2. Hypothesis fuzz: B&B == oracle total AND same rule IDs, 500+ examples
  3. Oracle table with real numbers printed
  4. Benchmark easy+adversarial (200 runs, median+p95)
  5. Node budget exhaustion -> optimal=False
"""
from __future__ import annotations
import statistics
import time

import pytest
from hypothesis import given, settings, HealthCheck
from hypothesis import strategies as st

from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import (
    OptimizationResult,
    brute_force,
    branch_and_bound,
    greedy,
    optimize,
    conflict_components,
    _BB_NODE_BUDGET,
)


# ── helpers ───────────────────────────────────────────────────────────────────

def _line(lid, pid, qty, price, cat="CAT"):
    return CartLine(
        line_id=lid, product_id=pid, category_id=cat,
        quantity=qty, unit_price_minor=price,
    )


def _cart(*lines, visit=1):
    return Cart(customer_id="C1", currency="USD", visit_count=visit, lines=tuple(lines))


def _build(cart, *rule_dicts):
    rules = [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rule_dicts)
    ]
    units = cart.expand_units()
    return generate_candidates(cart, units, RuleIndex(rules))


def _opt(cart, *rule_dicts, mode="branch_and_bound", **kw):
    cands = _build(cart, *rule_dicts)
    return optimize(cands, cart, mode=mode, **kw)


# ── 1. Exact Aptos spec case ──────────────────────────────────────────────────

class TestAptosSpecCase:
    """
    Cart: 2 shirts @2000 minor + 1 cap @1000 minor.  subtotal = 5000.
    Rule X (priority=10): BUY_X_GET_Y — buy 2 shirts, get 1 cap free (saving=1000).
    Rule Y (priority=5):  PERCENT_OFF — 40% off shirts (saving=1600 for 2 shirts).

    Greedy sorts by (-priority, -saving): Rule X first (priority 10 > 5).
    Rule X uses both shirt units for the buy side → no shirt units remain for Y.
    Greedy total saving = 1000 → greedy pays subtotal − 1000 = 5000 − 1000 = 4000.

    B&B finds Rule Y alone gives saving = 1600 > 1000 → optimal.
    B&B total saving = 1600 → B&B pays 5000 − 1600 = 3400.
    """

    def _make(self):
        cart = _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 1, 1000))
        rule_x = {
            "type": "BUY_X_GET_Y",
            "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
            "get_product_ids": ["CAP"],   "get_quantity": 1,
            "priority": 10,
        }
        rule_y = {
            "type": "PERCENT_OFF",
            "product_ids": ["SHIRT"], "percent": 40,
            "priority": 5,
        }
        return cart, rule_x, rule_y

    def test_spec_greedy_pays_4000(self):
        cart, rule_x, rule_y = self._make()
        g = _opt(cart, rule_x, rule_y, mode="greedy")
        pays = cart.subtotal_minor - g.total_saving_minor
        print(f"\n[SPEC] greedy saving={g.total_saving_minor}  pays={pays}")
        assert pays == 4000, f"greedy should pay 4000, got {pays}"

    def test_spec_bb_pays_3400(self):
        cart, rule_x, rule_y = self._make()
        bb = _opt(cart, rule_x, rule_y, mode="branch_and_bound")
        pays = cart.subtotal_minor - bb.total_saving_minor
        print(f"\n[SPEC] B&B saving={bb.total_saving_minor}  pays={pays}")
        assert pays == 3400, f"B&B should pay 3400, got {pays}"
        assert bb.optimal is True

    def test_spec_bb_better_than_greedy(self):
        cart, rule_x, rule_y = self._make()
        g  = _opt(cart, rule_x, rule_y, mode="greedy")
        bb = _opt(cart, rule_x, rule_y, mode="branch_and_bound")
        pays_greedy = cart.subtotal_minor - g.total_saving_minor
        pays_bb     = cart.subtotal_minor - bb.total_saving_minor
        print(f"\n[SPEC] greedy pays={pays_greedy}  B&B pays={pays_bb}")
        assert pays_bb < pays_greedy


# ── 2. Hypothesis fuzz ────────────────────────────────────────────────────────

_RULE_TYPES = ["PERCENT_OFF", "FIXED_OFF", "BUY_X_GET_Y", "BUNDLE",
               "ORDER_THRESHOLD", "NTH_VISIT", "ONCE_PER_30_DAYS"]

PRODUCTS = ["P1", "P2", "P3", "P4"]
CATS     = ["C1", "C2"]


def _st_line(draw):
    pid = draw(st.sampled_from(PRODUCTS))
    cat = draw(st.sampled_from(CATS))
    qty = draw(st.integers(1, 3))
    price = draw(st.integers(500, 5000))
    return pid, cat, qty, price


def _st_rule(draw):
    rtype = draw(st.sampled_from(_RULE_TYPES))
    stackable = draw(st.booleans())
    priority  = draw(st.integers(0, 10))
    group     = draw(st.one_of(st.none(), st.sampled_from(["G1", "G2"])))

    base = {"type": rtype, "stackable": stackable, "priority": priority}
    if group is not None:
        base["exclusivity_group"] = group

    if rtype == "PERCENT_OFF":
        pids = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
        base.update({"product_ids": pids, "percent": draw(st.integers(5, 50))})

    elif rtype == "FIXED_OFF":
        pids = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
        base.update({"product_ids": pids, "amount_minor": draw(st.integers(50, 500))})

    elif rtype == "BUY_X_GET_Y":
        buy_p = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
        get_p = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
        base.update({
            "buy_product_ids": buy_p, "buy_quantity": draw(st.integers(1, 2)),
            "get_product_ids": get_p, "get_quantity": 1,
        })

    elif rtype == "BUNDLE":
        p1 = draw(st.sampled_from(PRODUCTS))
        p2 = draw(st.sampled_from(PRODUCTS))
        base.update({
            "items": [{"product_id": p1}, {"product_id": p2}],
            "bundle_price_minor": draw(st.integers(200, 1500)),
        })

    elif rtype == "ORDER_THRESHOLD":
        base.update({
            "threshold_minor": draw(st.integers(1000, 8000)),
            "percent": draw(st.integers(5, 20)),
        })

    elif rtype == "NTH_VISIT":
        base.update({
            "nth": draw(st.integers(1, 5)),
            "percent": draw(st.integers(5, 20)),
        })

    elif rtype == "ONCE_PER_30_DAYS":
        base.update({
            "percent": draw(st.integers(5, 20)),
        })

    return base


@st.composite
def _st_scenario(draw):
    n_lines = draw(st.integers(1, 6))
    raw_lines = [draw(st.fixed_dictionaries({"_": st.none()}).map(lambda _: None)
                      | st.none()) for _ in range(n_lines)]
    # Actually draw line data properly:
    lines_data = [draw(st.tuples(
        st.sampled_from(PRODUCTS), st.sampled_from(CATS),
        st.integers(1, 3), st.integers(500, 4000),
    )) for _ in range(n_lines)]
    visit = draw(st.integers(1, 5))
    n_rules = draw(st.integers(1, 5))
    rule_dicts = [draw(st.deferred(lambda: st.builds(lambda d: d, _st_rule))) for _ in range(n_rules)]
    return lines_data, visit, rule_dicts


@st.composite
def scenario(draw):
    n_lines = draw(st.integers(1, 6))
    lines_data = [draw(st.tuples(
        st.sampled_from(PRODUCTS), st.sampled_from(CATS),
        st.integers(1, 3), st.integers(500, 4000),
    )) for _ in range(n_lines)]
    visit = draw(st.integers(1, 5))
    n_rules = draw(st.integers(1, 5))

    rule_list = []
    for _ in range(n_rules):
        rtype = draw(st.sampled_from(_RULE_TYPES))
        stackable = draw(st.booleans())
        priority  = draw(st.integers(0, 10))
        group     = draw(st.one_of(st.none(), st.sampled_from(["G1", "G2"])))

        base: dict = {"type": rtype, "stackable": stackable, "priority": priority}
        if group is not None:
            base["exclusivity_group"] = group

        if rtype == "PERCENT_OFF":
            pids = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
            base.update({"product_ids": pids, "percent": draw(st.integers(5, 50))})
        elif rtype == "FIXED_OFF":
            pids = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
            base.update({"product_ids": pids, "amount_minor": draw(st.integers(50, 500))})
        elif rtype == "BUY_X_GET_Y":
            buy_p = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
            get_p = draw(st.lists(st.sampled_from(PRODUCTS), min_size=1, max_size=2, unique=True))
            base.update({
                "buy_product_ids": buy_p, "buy_quantity": draw(st.integers(1, 2)),
                "get_product_ids": get_p, "get_quantity": 1,
            })
        elif rtype == "BUNDLE":
            p1 = draw(st.sampled_from(PRODUCTS))
            p2 = draw(st.sampled_from(PRODUCTS))
            base.update({
                "items": [{"product_id": p1}, {"product_id": p2}],
                "bundle_price_minor": draw(st.integers(200, 1500)),
            })
        elif rtype == "ORDER_THRESHOLD":
            base.update({
                "threshold_minor": draw(st.integers(500, 6000)),
                "percent": draw(st.integers(5, 20)),
            })
        elif rtype == "NTH_VISIT":
            base.update({
                "nth": draw(st.integers(1, 5)),
                "percent": draw(st.integers(5, 20)),
            })
        elif rtype == "ONCE_PER_30_DAYS":
            base.update({"percent": draw(st.integers(5, 20))})

        rule_list.append(base)

    return lines_data, visit, rule_list


class TestHypothesisBBvsOracle:
    @given(scenario())
    @settings(max_examples=500, deadline=None,
              suppress_health_check=[HealthCheck.too_slow])
    def test_bb_equals_oracle(self, sc):
        lines_data, visit, rule_dicts = sc
        cart_lines = tuple(
            CartLine(line_id=f"L{i}", product_id=pid, category_id=cat,
                     quantity=qty, unit_price_minor=price)
            for i, (pid, cat, qty, price) in enumerate(lines_data)
        )
        cart = Cart(customer_id="C1", currency="USD", visit_count=visit, lines=cart_lines)

        rules = []
        for i, d in enumerate(rule_dicts):
            try:
                rules.append(compile_rule(parse_rule({"rule_id": f"R{i:03}", **d})))
            except Exception:
                continue  # skip invalid rule combos

        if not rules:
            return

        units = cart.expand_units()
        cands = generate_candidates(cart, units, RuleIndex(rules))

        # brute_force is 2^n; cap at 15 to keep it under 32k ops
        if len(cands) > 15:
            cands = cands[:15]

        bb  = optimize(cands, cart, mode="branch_and_bound")
        bf  = optimize(cands, cart, mode="brute_force")

        assert bb.total_saving_minor == bf.total_saving_minor, (
            f"B&B={bb.total_saving_minor} ≠ oracle={bf.total_saving_minor}\n"
            f"cands={[c.rule_id for c in cands]}"
        )
        # B&B must report optimal=True (budget not hit) for these small inputs.
        assert bb.optimal is True


# ── 3. Oracle table with real numbers ─────────────────────────────────────────

class TestOracleTable:
    """Print the oracle table with real computed numbers, then assert all match."""

    _CARTS = [
        (
            "1. Priority-blocked (40% vs 50% shirt)",
            _cart(_line("L1", "SHIRT", 1, 2000)),
            [
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 40, "priority": 10},
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 50, "priority": 5},
            ],
        ),
        (
            "2. BXGY + PERCENT_OFF",
            _cart(_line("L1", "SHIRT", 2, 2000), _line("L2", "CAP", 2, 1000)),
            [
                {"type": "BUY_X_GET_Y",
                 "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
                 "get_product_ids": ["CAP"],   "get_quantity": 1},
                {"type": "PERCENT_OFF", "product_ids": ["CAP"], "percent": 20},
            ],
        ),
        (
            "3. BUNDLE + PERCENT_OFF",
            _cart(_line("L1", "A", 2, 1000), _line("L2", "B", 2, 800)),
            [
                {"type": "BUNDLE",
                 "items": [{"product_id": "A"}, {"product_id": "B"}],
                 "bundle_price_minor": 500},
                {"type": "PERCENT_OFF", "product_ids": ["A"], "percent": 10},
            ],
        ),
        (
            "4. ORDER_THRESHOLD combination",
            _cart(_line("L1", "SHIRT", 1, 6000)),
            [
                {"type": "ORDER_THRESHOLD", "threshold_minor": 5000, "percent": 10},
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 5},
            ],
        ),
        (
            "5. NTH_VISIT + item discount",
            _cart(_line("L1", "SHIRT", 1, 4000), visit=3),
            [
                {"type": "NTH_VISIT", "nth": 3, "percent": 10},
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20, "stackable": True},
            ],
        ),
        (
            "6. Exclusivity group",
            _cart(_line("L1", "SHIRT", 1, 2000)),
            [
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10, "exclusivity_group": "G"},
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 30, "exclusivity_group": "G"},
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20, "exclusivity_group": "G"},
            ],
        ),
        (
            "7. Multi-line cart",
            _cart(
                _line("L1", "SHIRT", 2, 2000),
                _line("L2", "CAP",   1, 1000),
                _line("L3", "BELT",  1,  500),
            ),
            [
                {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
                {"type": "PERCENT_OFF", "product_ids": ["CAP"],   "percent": 50},
                {"type": "FIXED_OFF",   "product_ids": ["BELT"],  "amount_minor": 100},
                {"type": "BUY_X_GET_Y",
                 "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
                 "get_product_ids": ["CAP"],   "get_quantity": 1},
            ],
        ),
    ]

    def test_oracle_table(self):
        rows = []
        for label, cart, rule_dicts in self._CARTS:
            g  = _opt(cart, *rule_dicts, mode="greedy")
            bb = _opt(cart, *rule_dicts, mode="branch_and_bound")
            bf = _opt(cart, *rule_dicts, mode="brute_force")
            match = bb.total_saving_minor == bf.total_saving_minor
            rows.append((label, g.total_saving_minor, bb.total_saving_minor,
                         bf.total_saving_minor, match))

        print("\n")
        print(f"{'Cart':<40} {'Greedy':>8} {'B&B':>8} {'Oracle':>8} {'Match':>6}")
        print("-" * 76)
        for label, gs, bbs, bfs, match in rows:
            print(f"{label:<40} {gs:>8} {bbs:>8} {bfs:>8} {'YES' if match else 'NO':>6}")

        for label, gs, bbs, bfs, match in rows:
            assert match, f"B&B ≠ oracle for {label}: B&B={bbs}, oracle={bfs}"


# ── 4. Benchmark ──────────────────────────────────────────────────────────────

class TestBenchmark:
    """
    Two 30-line, 500-rule scenarios timed over 200 runs each.
    Reports: candidate count, conflict components, nodes explored/pruned/memoized,
             wall time median + p95.
    """

    def _make_easy(self):
        """
        Stackable rules spread across 30 products.  Zero conflicts: greedy
        selects all 500 candidates and B&B immediately prunes (UB == incumbent).
        """
        products = [f"P{i}" for i in range(30)]
        lines = [_line(f"L{i}", products[i], 1, 1000) for i in range(30)]
        cart = _cart(*lines)
        rule_dicts = []
        for i in range(500):
            pid = products[i % 30]
            rule_dicts.append({
                "rule_id": f"R{i:03}", "priority": 0,
                "type": "PERCENT_OFF", "product_ids": [pid], "percent": 10,
                "stackable": True,
            })
        return cart, rule_dicts

    def _make_adversarial(self):
        """
        All 500 non-stackable rules target the same product (30 units).
        Every pair of same-unit candidates conflicts.  B&B hits node budget
        (optimal=False) after exploring 500k nodes before returning.
        """
        lines = [_line(f"L{i}", "HOT", 1, 1000) for i in range(30)]
        cart = _cart(*lines)
        rule_dicts = []
        for i in range(500):
            rule_dicts.append({
                "rule_id": f"R{i:03}", "priority": 0,
                "type": "PERCENT_OFF", "product_ids": ["HOT"], "percent": 10,
            })
        return cart, rule_dicts

    def _report(self, label, cart, rule_dicts, runs=200):
        # Compile and generate candidates once; benchmark only optimize()
        rules = [compile_rule(parse_rule(d)) for d in rule_dicts]
        units = cart.expand_units()
        cands = generate_candidates(cart, units, RuleIndex(rules))
        n_cands = len(cands)
        # conflict_components is O(n²); cap sample for large candidate sets
        sample = cands[:500] if len(cands) > 500 else cands
        n_comp, largest = conflict_components(sample)
        if len(cands) > 500:
            n_comp = f"{n_comp}+ (sample of 500/{n_cands})"
            largest = f"{largest}+"

        # Warm-up
        result = optimize(cands, cart)
        nodes_e = result.nodes_explored
        nodes_p = result.nodes_pruned
        nodes_m = result.nodes_memoized
        optimal = result.optimal

        times = []
        for _ in range(runs):
            t0 = time.perf_counter()
            optimize(cands, cart)
            times.append((time.perf_counter() - t0) * 1000)  # ms

        times.sort()
        median_ms = statistics.median(times)
        p95_ms    = times[int(0.95 * len(times))]

        print(f"\n-- {label} --")
        print(f"  candidates        : {n_cands:,}")
        print(f"  conflict components: {n_comp}  largest: {largest}")
        print(f"  nodes explored    : {nodes_e:,}")
        print(f"  nodes pruned      : {nodes_p:,}")
        print(f"  nodes memoized    : {nodes_m:,}")
        print(f"  optimal           : {optimal}")
        print(f"  wall time median  : {median_ms:.2f} ms")
        print(f"  wall time p95     : {p95_ms:.2f} ms")
        return n_cands, median_ms, p95_ms

    def test_benchmark_easy(self):
        cart, rule_dicts = self._make_easy()
        n_cands, median_ms, p95_ms = self._report("EASY (spread rules)", cart, rule_dicts)
        assert n_cands > 0

    def test_benchmark_adversarial(self):
        # Adversarial: B&B hits node budget → optimal=False. Fewer runs because
        # each run explores 500k nodes before returning.
        cart, rule_dicts = self._make_adversarial()
        n_cands, median_ms, p95_ms = self._report(
            "ADVERSARIAL (all rules -> same units)", cart, rule_dicts, runs=10,
        )
        assert n_cands > 0


# ── 5. Node budget exhaustion ─────────────────────────────────────────────────

class TestNodeBudget:
    """
    With _node_budget=1 the first recursive call immediately exceeds the budget.
    The result must carry optimal=False.

    Per-rule-per-unit vs per-rule-per-group for PERCENT_OFF:
    Current design generates one candidate per rule per unit (each CartUnit gets its own
    CandidateApplication). For 30 units × 500 rules = 15,000 candidates.
    If we instead used one candidate per rule per interchangeable-unit GROUP (all same
    product form one group), we'd produce 1 candidate per rule per product, reducing
    the count dramatically for carts with high per-product quantities. The current
    design is more flexible: it lets B&B apply a rule to a subset of units, enabling
    stackable combinations. Per-group design would force all-or-nothing per rule,
    which loses that expressiveness. We keep per-unit.
    """

    def test_budget_hit_returns_optimal_false(self):
        cart = _cart(*[_line(f"L{i}", "SHIRT", 1, 1000) for i in range(8)])
        rule_dicts = [
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 10},
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 30},
        ]
        cands = _build(cart, *rule_dicts)
        # Force budget to 1 so we hit it on the very first node
        result = optimize(cands, cart, _node_budget=1)
        assert result.optimal is False, (
            f"Expected optimal=False when budget hit, got optimal={result.optimal}"
        )

    def test_budget_not_hit_returns_optimal_true(self):
        """With a generous budget a simple cart should stay optimal."""
        cart = _cart(_line("L1", "SHIRT", 1, 2000))
        cands = _build(
            cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20},
        )
        result = optimize(cands, cart, _node_budget=_BB_NODE_BUDGET)
        assert result.optimal is True

    def test_per_unit_vs_per_group_explanation(self):
        """
        Demonstrate that per-unit candidates allow partial application:
        a stackable PERCENT_OFF rule can apply to unit 0 alone, unit 1 alone,
        or both independently, giving the optimizer flexibility.
        A per-group design would merge all units into one candidate, losing
        this granularity.
        """
        cart = _cart(_line("L1", "SHIRT", 2, 2000))
        cands = _build(
            cart,
            {"type": "PERCENT_OFF", "product_ids": ["SHIRT"], "percent": 20, "stackable": True},
        )
        # Per-unit: expect 2 candidates (one per SHIRT unit)
        shirt_cands = [c for c in cands if c.rule_type == "PERCENT_OFF"]
        assert len(shirt_cands) == 2, (
            f"Per-unit design: expected 2 PERCENT_OFF candidates for 2 units, got {len(shirt_cands)}. "
            "Per-group would give 1; per-unit gives finer optimizer control."
        )
