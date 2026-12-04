"""
Quote generation: LRM discount spread, audit trace, refund.

price_cart() wraps an OptimizationResult into a Quote by:
  1. Recomputing per-candidate actual savings (OT candidates need post-item subtotal).
  2. Building a PromotionTrace for each applied promotion.
  3. Spreading total_discount across lines proportionally via LRM.
"""
from __future__ import annotations
import uuid
from dataclasses import dataclass

from app.domain.cart import Cart, CartUnit
from app.domain.money import lrm_spread, percent_off, cap_discount
from app.engine.candidates import CandidateApplication
from app.engine.optimizer import OptimizationResult


@dataclass(frozen=True)
class PromotionTrace:
    rule_id: str
    rule_type: str
    saving_minor: int
    affected_line_ids: tuple[str, ...]  # lines where this promotion saved money


@dataclass(frozen=True)
class LineAllocation:
    line_id: str
    original_minor: int   # line subtotal (qty × unit_price)
    discount_minor: int   # LRM share of total_discount_minor
    final_minor: int      # original_minor - discount_minor


@dataclass(frozen=True)
class Quote:
    quote_id: str
    customer_id: str
    currency: str
    subtotal_minor: int
    total_discount_minor: int
    total_minor: int
    lines: tuple[LineAllocation, ...]
    promotions: tuple[PromotionTrace, ...]
    optimal: bool = True


def _ot_saving(cand: CandidateApplication, post_item_subtotal: int) -> int:
    """Actual ORDER_THRESHOLD saving given the post-item-discount subtotal."""
    if post_item_subtotal < cand.threshold_minor:
        return 0
    if cand.threshold_percent is not None:
        return percent_off(post_item_subtotal, cand.threshold_percent)
    if cand.threshold_amount is not None:
        return cap_discount(cand.threshold_amount, post_item_subtotal)
    return 0


def _build_trace(
    cand: CandidateApplication,
    units: tuple[CartUnit, ...],
    actual_saving: int,
) -> PromotionTrace:
    affected: list[str] = []
    for i, unit in enumerate(units):
        if cand.unit_mask >> i & 1:
            if unit.line_id not in affected:
                affected.append(unit.line_id)
    # Candidates with mask=0 (ORDER_THRESHOLD, NTH_VISIT, order-level ONCE_PER_30_DAYS)
    # affect the whole order; attribute them to all lines.
    if not affected:
        affected = list(dict.fromkeys(u.line_id for u in units))
    return PromotionTrace(
        rule_id=cand.rule_id,
        rule_type=cand.rule_type,
        saving_minor=actual_saving,
        affected_line_ids=tuple(affected),
    )


def price_cart(
    cart: Cart,
    units: tuple[CartUnit, ...],
    result: OptimizationResult,
    *,
    quote_id: str | None = None,
) -> Quote:
    """
    Build a Quote from an OptimizationResult.

    Discount spread: total_discount_minor is allocated to lines proportionally
    to their subtotals via LRM, so the allocation is deterministic and lossless.
    """
    if quote_id is None:
        quote_id = str(uuid.uuid4())

    # Per-candidate actual savings (ORDER_THRESHOLD needs post-item subtotal).
    item_saving = sum(
        c.saving_minor for c in result.selected
        if c.rule_type != "ORDER_THRESHOLD"
    )
    post_item_subtotal = cart.subtotal_minor - item_saving

    promotions: list[PromotionTrace] = []
    for cand in result.selected:
        actual = (
            _ot_saving(cand, post_item_subtotal)
            if cand.rule_type == "ORDER_THRESHOLD"
            else cand.saving_minor
        )
        if actual > 0:
            promotions.append(_build_trace(cand, units, actual))

    # LRM spread: total discount across lines proportional to subtotals.
    total_discount = result.total_saving_minor
    line_values = [line.subtotal_minor for line in cart.lines]
    discounts = lrm_spread(total_discount, line_values)

    lines = tuple(
        LineAllocation(
            line_id=line.line_id,
            original_minor=line.subtotal_minor,
            discount_minor=d,
            final_minor=line.subtotal_minor - d,
        )
        for line, d in zip(cart.lines, discounts)
    )

    return Quote(
        quote_id=quote_id,
        customer_id=cart.customer_id,
        currency=cart.currency,
        subtotal_minor=cart.subtotal_minor,
        total_discount_minor=total_discount,
        total_minor=cart.subtotal_minor - total_discount,
        lines=lines,
        promotions=tuple(promotions),
        optimal=result.optimal,
    )


def compute_refund(quote: Quote, returned_line_ids: frozenset[str]) -> int:
    """
    Refund amount for returning the given lines.
    Each returned line's refund = final_minor (original price minus its LRM discount share).
    """
    return sum(
        la.final_minor for la in quote.lines
        if la.line_id in returned_line_ids
    )
