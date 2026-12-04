# EXPLAIN — Design Decisions by Milestone

---

## M1 — Domain Layer  
*Commit: ad29d09*

1. **Integer-only money** — All prices and discounts are stored in minor currency units (cents). `percent_off` uses `Decimal` with `ROUND_HALF_UP` to avoid float imprecision; the result is immediately cast to `int`. This eliminates an entire class of rounding bugs that surface in production when totals don't add up.

2. **Largest Remainder Method** — When spreading an order-level discount across lines, `lrm_spread` uses pure integer arithmetic: each line gets `floor(value/total × discount)`, and the leftover pennies go to whichever lines have the largest fractional remainders. Ties break toward the **last** (highest-index) line, ensuring deterministic allocation regardless of line order.

3. **Frozen dataclasses for Cart** — `Cart`, `CartLine`, and `CartUnit` are `@dataclass(frozen=True)`. Immutability means the optimizer can safely pass carts across threads and memoize combinations without defensive copying.

4. **Pydantic v2 discriminated union** — All 7 rule types share a `TypeAdapter[PromotionRule]` built once at import time (not rebuilt per request). The `type` field is the discriminator; each subclass runs its own `@model_validator(mode="after")` so invalid rules are caught at ingestion time, never at quote time.

5. **Unit expansion as tuple** — `Cart.expand_units()` returns a `tuple[CartUnit, ...]` rather than a list. The fixed-length tuple paired with integer bitmasks (bit *i* = unit *i*) is the foundation for the M3 branch-and-bound optimizer: checking whether two candidates overlap is a single `mask_a & mask_b != 0` test.

---

## M2 — Candidate Generation  
*Commit: 49a414f*

1. **CompiledRule frozen dataclass** — Pydantic models are rich but slow to access via attribute chains. `compile_rule()` flattens each rule into a single `CompiledRule` with `frozenset` fields for O(1) membership tests. This pay-once-at-load cost means every quote evaluation works with plain dataclass field reads.

2. **Inverted index for O(units) lookup** — `RuleIndex` builds `_by_product` and `_by_category` dicts at construction. `applicable_rules(units)` visits only the products/categories actually in the cart instead of scanning all 500 rules. Order-level rules (ORDER_THRESHOLD, NTH_VISIT, ONCE_PER_30_DAYS with no targets) are always returned from a separate list.

3. **BXGY cap at 100 combinations** — `C(30,2) = 435` buy-combo choices for a 30-unit cart; with 500 BXGY rules that would generate 217,500 candidates before the optimizer even starts. The `_BXGY_COMBO_LIMIT = 100` cap keeps the worst case at **500 × 100 = 50,000 candidates**, which is the answer to the max-candidate-count question.

4. **ORDER_THRESHOLD saving = 0** — Order-threshold candidates carry `saving_minor=0` and populate `threshold_minor`, `threshold_percent`, and `threshold_amount` instead. The optimizer (M3) recomputes the actual saving at combination-evaluation time using the post-item-discount subtotal. Storing 0 makes it explicit that this candidate's value is context-dependent.

5. **`ineligible_promo_ids` parameter** — `generate_candidates()` accepts a `frozenset[str]` of rule IDs to skip. This is a no-op in M2 but wires in the M7 commit-mode re-optimization path: when a `pg_advisory_xact_lock` claim fails, the engine re-runs the full optimizer with that rule excluded rather than accepting a suboptimal selection.
