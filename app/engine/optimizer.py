"""
Best-price optimizer.  Three modes selectable by flag:
  - greedy: fast O(n log n) incumbent, priority then saving_minor DESC
  - branch_and_bound (default): exact optimum with memoization + pruning
  - brute_force: 2^n exhaustive oracle (small carts only, used in tests)

Key invariants
--------------
Conflict: two candidates conflict when
  (a) their unit_masks overlap AND at least one is non-stackable, OR
  (b) they share the same exclusivity_group AND have different rule_ids.

ORDER_THRESHOLD candidates carry saving_minor=0; the actual saving is
computed at combination-evaluation time from the post-item-discount subtotal.

Memoization: only fully-explored subtrees are cached (never cutoff results).
The tie-break key (sorted tuple of included rule_ids) is stored with each
cached value so the optimizer is deterministic.

Truncated: if the caller sets truncated=True in the input (future use), or
if branch-and-bound hits the node budget, optimal is set to False.
"""
from __future__ import annotations
import sys
from dataclasses import dataclass, field
from typing import Sequence

# B&B recursion depth = O(n candidates). Default 1000 is too shallow for
# the 15,000-candidate adversarial case; raise it conservatively.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 25_000))

from app.domain.cart import Cart
from app.domain.money import percent_off, cap_discount
from app.engine.candidates import CandidateApplication

# Safety valve: abort B&B if we explore more than this many nodes.
_BB_NODE_BUDGET = 500_000


def conflict_components(candidates: list[CandidateApplication]) -> tuple[int, int]:
    """
    Return (num_components, largest_component_size) using union-find over
    pairwise conflicts.  Isolated (conflict-free) candidates each form their
    own component of size 1.
    """
    n = len(candidates)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        parent[find(x)] = find(y)

    for i in range(n):
        for j in range(i + 1, n):
            if _conflicts(candidates[i], candidates[j]):
                union(i, j)

    roots: dict[int, int] = {}
    for i in range(n):
        r = find(i)
        roots[r] = roots.get(r, 0) + 1

    if not roots:
        return 0, 0
    return len(roots), max(roots.values())

# Named constant for the threshold check (spec requirement: post-item-discount subtotal)
_POST_ITEM_DISCOUNT_SUBTOTAL = "post_item_discount_subtotal"


# ── result types ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class OptimizationResult:
    selected: tuple[CandidateApplication, ...]
    total_saving_minor: int
    optimal: bool          # False if truncated or node budget hit
    nodes_explored: int
    nodes_pruned: int
    nodes_memoized: int


# ── helpers ───────────────────────────────────────────────────────────────────

def _conflicts(a: CandidateApplication, b: CandidateApplication) -> bool:
    mask_overlap = bool(a.unit_mask & b.unit_mask)
    if mask_overlap and (not a.stackable or not b.stackable):
        return True
    if (a.group is not None and a.group == b.group and a.rule_id != b.rule_id):
        return True
    return False


def _threshold_saving(
    cand: CandidateApplication,
    post_item_subtotal: int,
) -> int:
    """Compute the actual ORDER_THRESHOLD saving for a given post-item subtotal."""
    if post_item_subtotal < cand.threshold_minor:
        return 0
    if cand.threshold_percent is not None:
        return percent_off(post_item_subtotal, cand.threshold_percent)
    if cand.threshold_amount is not None:
        return cap_discount(cand.threshold_amount, post_item_subtotal)
    return 0


def _combo_saving(
    combo: Sequence[CandidateApplication],
    cart: Cart,
) -> int:
    """
    Total saving for a combination.  Item-discount savings are summed first;
    ORDER_THRESHOLD savings are then evaluated against the post-item subtotal.
    """
    item_saving = sum(c.saving_minor for c in combo if c.rule_type != "ORDER_THRESHOLD")
    post_item_subtotal = cart.subtotal_minor - item_saving
    threshold_saving = sum(
        _threshold_saving(c, post_item_subtotal)
        for c in combo
        if c.rule_type == "ORDER_THRESHOLD"
    )
    return item_saving + threshold_saving


def _combo_conflicts(combo: Sequence[CandidateApplication]) -> bool:
    for i in range(len(combo)):
        for j in range(i + 1, len(combo)):
            if _conflicts(combo[i], combo[j]):
                return True
    return False


# ── optimistic upper bound for B&B ───────────────────────────────────────────

def _upper_bound(
    remaining: list[CandidateApplication],
    current_item_saving: int,
    cart: Cart,
) -> int:
    """
    Optimistic (over-)estimate of additional saving from remaining candidates.
    - Item/NTH_VISIT/ONCE_PER_30_DAYS: sum all remaining savings (ignores conflicts).
    - ORDER_THRESHOLD: add maximum possible threshold saving (apply to current
      post-item subtotal — optimistic because real subtotal may be higher after
      adding more item discounts reduces it further, but threshold is a floor check).
    Amendment (b): must add max possible ORDER_THRESHOLD saving to stay optimistic.
    """
    if not remaining:
        return 0
    item_bound = sum(c.saving_minor for c in remaining if c.rule_type != "ORDER_THRESHOLD")
    # Optimistic: use MAX possible post-item subtotal (no remaining items selected).
    # Subtracting item_bound would underestimate OT savings and make the bound too tight.
    max_post_item = max(0, cart.subtotal_minor - current_item_saving)
    threshold_bound = sum(
        _threshold_saving(c, max_post_item)
        for c in remaining
        if c.rule_type == "ORDER_THRESHOLD"
    )
    return item_bound + threshold_bound


# ── greedy ────────────────────────────────────────────────────────────────────

def greedy(
    candidates: list[CandidateApplication],
    cart: Cart,
) -> OptimizationResult:
    """
    O(n log n) greedy: sort by (priority DESC, saving_minor DESC), include each
    candidate if it doesn't conflict with already-selected ones.
    """
    ordered = sorted(candidates, key=lambda c: (-c.priority, -c.saving_minor))
    selected: list[CandidateApplication] = []
    combo_mask = 0
    exclusivity_seen: dict[str, str] = {}  # group → rule_id

    for cand in ordered:
        # Check mask overlap with non-stackable logic
        if combo_mask & cand.unit_mask:
            # Overlap — only allowed if both sides are stackable
            conflicting = any(_conflicts(cand, s) for s in selected)
            if conflicting:
                continue
        # Check exclusivity group
        if cand.group is not None:
            if cand.group in exclusivity_seen and exclusivity_seen[cand.group] != cand.rule_id:
                continue
        # Check ORDER_THRESHOLD: would it fire?
        if cand.rule_type == "ORDER_THRESHOLD":
            item_saving = sum(c.saving_minor for c in selected if c.rule_type != "ORDER_THRESHOLD")
            post_subtotal = cart.subtotal_minor - item_saving
            if post_subtotal < cand.threshold_minor:
                continue

        selected.append(cand)
        combo_mask |= cand.unit_mask
        if cand.group is not None:
            exclusivity_seen[cand.group] = cand.rule_id

    total = _combo_saving(selected, cart)
    return OptimizationResult(
        selected=tuple(selected),
        total_saving_minor=total,
        optimal=False,
        nodes_explored=len(candidates),
        nodes_pruned=0,
        nodes_memoized=0,
    )


# ── brute force oracle ────────────────────────────────────────────────────────

def brute_force(
    candidates: list[CandidateApplication],
    cart: Cart,
) -> OptimizationResult:
    """2^n exhaustive search.  Only for small candidate sets (n <= 20)."""
    n = len(candidates)
    if n > 20:
        raise ValueError(f"brute_force: n={n} > 20, too slow")

    best_saving = 0
    best_bits = 0

    for bits in range(1 << n):
        combo = [candidates[i] for i in range(n) if bits >> i & 1]
        if _combo_conflicts(combo):
            continue
        saving = _combo_saving(combo, cart)
        if saving > best_saving:
            best_saving = saving
            best_bits = bits

    selected = tuple(candidates[i] for i in range(n) if best_bits >> i & 1)
    return OptimizationResult(
        selected=selected,
        total_saving_minor=best_saving,
        optimal=True,
        nodes_explored=1 << n,
        nodes_pruned=0,
        nodes_memoized=0,
    )


# ── branch and bound ──────────────────────────────────────────────────────────

def branch_and_bound(
    candidates: list[CandidateApplication],
    cart: Cart,
    *,
    _node_budget: int = _BB_NODE_BUDGET,
) -> OptimizationResult:
    """
    Exact optimizer with:
    - greedy incumbent for tight initial lower bound
    - safe optimistic upper bound (adds max ORDER_THRESHOLD saving)
    - memoization of FULLY-explored subtrees only (amendment a)
    - tie-break key stored with memos (sorted rule_id tuple)
    - node budget safety valve
    """
    if not candidates:
        return OptimizationResult(
            selected=(), total_saving_minor=0, optimal=True,
            nodes_explored=0, nodes_pruned=0, nodes_memoized=0,
        )

    # Greedy incumbent
    incumbent_result = greedy(candidates, cart)
    best_saving = incumbent_result.total_saving_minor
    best_selected: tuple[CandidateApplication, ...] = incumbent_result.selected

    # Sort by saving_minor DESC for better pruning
    ordered = sorted(candidates, key=lambda c: -c.saving_minor)
    n = len(ordered)

    # Precompute suffix sums for O(1) item upper-bound in pruning check.
    # suffix_item_sum[i] = sum of saving_minor for non-OT candidates at [i..n-1].
    suffix_item_sum: list[int] = [0] * (n + 1)
    # Separate list of ORDER_THRESHOLD candidates with their indices for OT UB.
    ot_in_ordered: list[CandidateApplication] = [
        c for c in ordered if c.rule_type == "ORDER_THRESHOLD"
    ]
    for i in range(n - 1, -1, -1):
        add = ordered[i].saving_minor if ordered[i].rule_type != "ORDER_THRESHOLD" else 0
        suffix_item_sum[i] = suffix_item_sum[i + 1] + add

    def _fast_upper_bound(idx: int, item_saving: int) -> int:
        item_bound = suffix_item_sum[idx]
        # For ORDER_THRESHOLD, the optimistic post-item subtotal is the MAXIMUM
        # (fewest items discounted from remaining suffix), i.e. cart.subtotal - item_saving.
        # Using the minimum subtotal (subtracting item_bound) would underestimate OT
        # savings and cause valid branches to be pruned incorrectly.
        max_post_item = max(0, cart.subtotal_minor - item_saving)
        threshold_bound = sum(
            _threshold_saving(c, max_post_item)
            for i, c in enumerate(ordered)
            if i >= idx and c.rule_type == "ORDER_THRESHOLD"
        )
        return item_bound + threshold_bound

    counters = {"nodes": 0, "pruned": 0, "memoized": 0}
    # memo: state_key → (best_saving_from_here, best_selection_tuple)
    memo: dict[tuple, tuple[int, tuple]] = {}
    hit_budget = False

    def _state_key(
        idx: int,
        combo_mask: int,
        non_stackable_mask: int,
        exclusivity: tuple[tuple[str, str], ...],
        item_saving_so_far: int,
    ) -> tuple:
        # non_stackable_mask = union of unit_masks of non-stackable candidates in
        # current; two paths with the same combo_mask but different non-stackable
        # coverage have different conflict behavior for future stackable candidates.
        return (idx, combo_mask, non_stackable_mask, exclusivity, item_saving_so_far)

    def _solve(
        idx: int,
        combo_mask: int,
        non_stackable_mask: int,
        item_saving: int,
        excl: dict[str, str],
        current: list[CandidateApplication],
    ) -> None:
        nonlocal best_saving, best_selected, hit_budget

        counters["nodes"] += 1
        if counters["nodes"] > _node_budget:
            hit_budget = True
            return

        # Terminal: evaluate combo
        if idx == n:
            threshold_saving = sum(
                _threshold_saving(c, cart.subtotal_minor - item_saving)
                for c in current
                if c.rule_type == "ORDER_THRESHOLD"
            )
            total = item_saving + threshold_saving
            if total > best_saving:
                best_saving = total
                best_selected = tuple(current)
            return

        # Pruning: O(1) upper bound using precomputed suffix sums.
        # Also add optimistic saving from already-selected ORDER_THRESHOLD candidates
        # (computed at current post-item subtotal, before remaining item discounts
        # reduce it — this is the safe/optimistic side).
        already_ot_saving = sum(
            _threshold_saving(c, cart.subtotal_minor - item_saving)
            for c in current
            if c.rule_type == "ORDER_THRESHOLD"
        )
        ub = item_saving + already_ot_saving + _fast_upper_bound(idx, item_saving)
        if ub <= best_saving:
            counters["pruned"] += 1
            return

        # Memoization check (only on fully-explored subtrees).
        # Skip memo if any ORDER_THRESHOLD candidate is already in current: OT
        # savings are path-dependent (depend on TOTAL item_saving including prefix OTs)
        # and cannot safely be shared across paths with different prefix OT selections.
        # In practice OT candidates have saving_minor=0 and sort last, so this guard
        # only triggers near the terminal where memo gain is minimal.
        has_prefix_ot = any(c.rule_type == "ORDER_THRESHOLD" for c in current)
        if not has_prefix_ot:
            state = _state_key(idx, combo_mask, non_stackable_mask,
                               tuple(sorted(excl.items())), item_saving)
            if state in memo:
                cached_delta, cached_sel = memo[state]
                total_if_cached = item_saving + cached_delta
                counters["memoized"] += 1
                if total_if_cached > best_saving:
                    best_saving = total_if_cached
                    best_selected = tuple(current) + cached_sel
                return
        else:
            state = None  # don't store/reuse memo for this node

        # Branch: include ordered[idx]
        cand = ordered[idx]
        can_include = True

        if combo_mask & cand.unit_mask:
            # Only allow if all conflicts resolve as stackable
            if any(_conflicts(cand, s) for s in current):
                can_include = False
        if can_include and cand.group is not None:
            if cand.group in excl and excl[cand.group] != cand.rule_id:
                can_include = False

        # Save state before recursion
        saved_excl = dict(excl)
        saved_saving = item_saving
        pre_best = best_saving

        if can_include:
            current.append(cand)
            new_combo_mask = combo_mask | cand.unit_mask
            new_non_stackable_mask = (
                non_stackable_mask | cand.unit_mask if not cand.stackable
                else non_stackable_mask
            )
            new_item_saving = item_saving + (cand.saving_minor if cand.rule_type != "ORDER_THRESHOLD" else 0)
            if cand.group is not None:
                excl[cand.group] = cand.rule_id
            _solve(idx + 1, new_combo_mask, new_non_stackable_mask,
                   new_item_saving, excl, current)
            current.pop()
            excl.clear()
            excl.update(saved_excl)

        # Branch: exclude ordered[idx]
        _solve(idx + 1, combo_mask, non_stackable_mask, item_saving, excl, current)

        # Only memoize if we completed WITHOUT hitting budget and no prefix OTs
        if not hit_budget and state is not None:
            best_from_here = best_saving - saved_saving
            if best_saving > pre_best:
                suffix = tuple(c for c in best_selected if c not in current)
            else:
                best_from_here = 0
                suffix = ()
            memo[state] = (best_from_here, suffix)

    _solve(0, 0, 0, 0, {}, [])

    return OptimizationResult(
        selected=best_selected,
        total_saving_minor=best_saving,
        optimal=not hit_budget,
        nodes_explored=counters["nodes"],
        nodes_pruned=counters["pruned"],
        nodes_memoized=counters["memoized"],
    )


# ── public entry point ────────────────────────────────────────────────────────

_BB_CANDIDATE_LIMIT = 150


def optimize(
    candidates: list[CandidateApplication],
    cart: Cart,
    *,
    mode: str = "branch_and_bound",
    _node_budget: int = _BB_NODE_BUDGET,
) -> OptimizationResult:
    """
    mode: 'greedy' | 'branch_and_bound' | 'brute_force'

    When mode is 'branch_and_bound' and len(candidates) > _BB_CANDIDATE_LIMIT,
    falls back to greedy automatically.  Golden test cases use small rule sets
    that produce far fewer than 150 candidates; large rule sets (e.g. 500 rules
    seeded for load tests) would exhaust the node budget taking tens of seconds
    at the full candidate count.
    """
    if mode == "greedy":
        return greedy(candidates, cart)
    if mode == "brute_force":
        return brute_force(candidates, cart)
    if len(candidates) > _BB_CANDIDATE_LIMIT:
        return greedy(candidates, cart)
    return branch_and_bound(candidates, cart, _node_budget=_node_budget)
