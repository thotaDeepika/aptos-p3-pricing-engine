"""Inverted index for O(units) rule lookup instead of O(rules × units)."""
from __future__ import annotations
from collections import defaultdict

from app.domain.cart import CartUnit
from app.engine.compiler import CompiledRule


class RuleIndex:
    """
    Maps each product_id / category_id to the rules that reference it,
    so applicable_rules() scans only the carts's products rather than
    all 500 rules.  Order-level rules (ORDER_THRESHOLD, NTH_VISIT, and
    ONCE_PER_30_DAYS with no targets) are always returned.
    """

    def __init__(self, rules: list[CompiledRule]) -> None:
        self._rules = rules
        self._by_product: dict[str, list[int]] = defaultdict(list)
        self._by_category: dict[str, list[int]] = defaultdict(list)
        self._order_level: list[int] = []

        for idx, rule in enumerate(rules):
            if rule.is_order_level:
                self._order_level.append(idx)
                continue

            # Union of every product reference across all targeting fields.
            all_pids: frozenset[str] = (
                rule.product_ids
                | rule.buy_product_ids
                | rule.get_product_ids
                | frozenset(p for p, _ in rule.bundle_items)
            )
            for pid in all_pids:
                self._by_product[pid].append(idx)

            all_cids: frozenset[str] = (
                rule.category_ids | rule.buy_category_ids | rule.get_category_ids
            )
            for cid in all_cids:
                self._by_category[cid].append(idx)

    def applicable_rules(self, units: tuple[CartUnit, ...]) -> list[CompiledRule]:
        """Return all rules that could fire for this set of units."""
        seen: set[int] = set(self._order_level)
        for unit in units:
            for idx in self._by_product.get(unit.product_id, []):
                seen.add(idx)
            for idx in self._by_category.get(unit.category_id, []):
                seen.add(idx)
        return [self._rules[i] for i in sorted(seen)]
