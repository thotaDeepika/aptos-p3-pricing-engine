"""API route handlers for the pricing engine."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_active_rules, get_db
from app.api.schemas import (
    LineAllocationOut, PromotionTraceOut, QuoteRequest, QuoteResponse,
)
from app.db.models import PromotionRule as PromotionRuleRow, Quote as QuoteRow
from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.candidates import generate_candidates
from app.engine.compiler import CompiledRule, compile_rule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import LineAllocation, PromotionTrace, Quote, price_cart
from app.services.commit_pricer import commit_price_cart

router = APIRouter()

# Per-process RuleIndex cache keyed by object identity of the rules list.
# When get_active_rules returns the cached snap.rules (same object every time
# the version hasn't changed), this check is O(1) and avoids rebuilding the
# inverted index for every request.
_cached_rules_id: int | None = None
_cached_index: RuleIndex | None = None


def _get_index(rules: list[CompiledRule]) -> RuleIndex:
    global _cached_rules_id, _cached_index
    rid = id(rules)
    if _cached_rules_id == rid and _cached_index is not None:
        return _cached_index
    idx = RuleIndex(rules)
    _cached_rules_id = rid
    _cached_index = idx
    return idx


# ── helpers ───────────────────────────────────────────────────────────────────

def _build_response(quote: Quote) -> QuoteResponse:
    return QuoteResponse(
        quote_id=quote.quote_id,
        customer_id=quote.customer_id,
        currency=quote.currency,
        subtotal_minor=quote.subtotal_minor,
        total_discount_minor=quote.total_discount_minor,
        total_minor=quote.total_minor,
        lines=[
            LineAllocationOut(
                line_id=la.line_id,
                original_minor=la.original_minor,
                discount_minor=la.discount_minor,
                final_minor=la.final_minor,
            )
            for la in quote.lines
        ],
        promotions=[
            PromotionTraceOut(
                rule_id=p.rule_id,
                rule_type=p.rule_type,
                saving_minor=p.saving_minor,
                affected_line_ids=list(p.affected_line_ids),
            )
            for p in quote.promotions
        ],
        optimal=quote.optimal,
    )


def _build_cart(req: QuoteRequest) -> Cart:
    return Cart(
        customer_id=req.customer_id,
        currency=req.currency,
        visit_count=req.visit_count,
        lines=tuple(
            CartLine(
                line_id=li.line_id,
                product_id=li.product_id,
                category_id=li.category_id,
                quantity=li.quantity,
                unit_price_minor=li.unit_price_minor,
            )
            for li in req.lines
        ),
    )


def _quote_row_to_domain(row: QuoteRow) -> Quote:
    return Quote(
        quote_id=row.quote_id,
        customer_id=row.customer_id,
        currency=row.currency,
        subtotal_minor=row.subtotal_minor,
        total_discount_minor=row.total_discount_minor,
        total_minor=row.total_minor,
        lines=tuple(
            LineAllocation(
                line_id=la["line_id"],
                original_minor=la["original_minor"],
                discount_minor=la["discount_minor"],
                final_minor=la["final_minor"],
            )
            for la in (row.line_allocations or [])
        ),
        promotions=tuple(
            PromotionTrace(
                rule_id=p["rule_id"],
                rule_type=p["rule_type"],
                saving_minor=p["saving_minor"],
                affected_line_ids=tuple(p.get("affected_line_ids", [])),
            )
            for p in (row.promotions or [])
        ),
        optimal=row.optimal,
    )


def _current_rule_version(db: Session) -> int:
    result = db.execute(
        select(func.max(PromotionRuleRow.rule_version))
    ).scalar()
    return result or 1


def _rules_at_version(db: Session, version: int) -> list[CompiledRule]:
    rows = db.execute(
        select(PromotionRuleRow).where(
            PromotionRuleRow.enabled.is_(True),
            PromotionRuleRow.rule_version == version,
        )
    ).scalars().all()
    rules = []
    for row in rows:
        try:
            data = {"rule_id": row.rule_id, "type": row.rule_type, **row.config}
            rules.append(compile_rule(parse_rule(data)))
        except Exception:
            pass
    return rules


# ── liveness / readiness ─────────────────────────────────────────────────────

@router.get("/health")
def health():
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)):
    """Readiness probe: confirms DB connection is live."""
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"DB unavailable: {exc}")


# ── quotes (read-only pricing) ────────────────────────────────────────────────

@router.post("/quotes", response_model=QuoteResponse)
def create_quote(
    req: QuoteRequest,
    rules: list[CompiledRule] = Depends(get_active_rules),
):
    """Price a cart without storing anything or reserving claims."""
    cart = _build_cart(req)
    units = cart.expand_units()
    cands = generate_candidates(cart, units, _get_index(rules))
    result = optimize(cands, cart)
    quote = price_cart(cart, units, result)
    return _build_response(quote)


# ── orders (commit-mode) ─────────────────────────────────────────────────────

@router.post("/orders", response_model=QuoteResponse, status_code=201)
def create_order(
    req: QuoteRequest,
    rules: list[CompiledRule] = Depends(get_active_rules),
    db: Session = Depends(get_db),
):
    """
    Commit pricing: reserve ONCE_PER_30_DAYS claims, store quote in DB.
    Re-optimizes if any claim is already redeemed.
    """
    cart = _build_cart(req)
    units = cart.expand_units()
    quote, result = commit_price_cart(cart, units, rules, db)
    rule_version = _current_rule_version(db)

    db.add(QuoteRow(
        quote_id=quote.quote_id,
        customer_id=quote.customer_id,
        currency=quote.currency,
        subtotal_minor=quote.subtotal_minor,
        total_discount_minor=quote.total_discount_minor,
        total_minor=quote.total_minor,
        line_allocations=[
            {
                "line_id": la.line_id,
                "original_minor": la.original_minor,
                "discount_minor": la.discount_minor,
                "final_minor": la.final_minor,
            }
            for la in quote.lines
        ],
        promotions=[
            {
                "rule_id": p.rule_id,
                "rule_type": p.rule_type,
                "saving_minor": p.saving_minor,
                "affected_line_ids": list(p.affected_line_ids),
            }
            for p in quote.promotions
        ],
        optimal=result.optimal,
        rule_version=rule_version,
        cart_snapshot=req.model_dump(),
    ))
    db.commit()
    return _build_response(quote)


# ── get / replay stored quote ─────────────────────────────────────────────────

@router.get("/quotes", response_model=list[QuoteResponse])
def list_quotes(
    offset: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """Paginate stored quotes (newest first). Used by invariant checker."""
    rows = db.execute(
        select(QuoteRow)
        .order_by(QuoteRow.created_at.desc())
        .offset(offset)
        .limit(min(limit, 200))
    ).scalars().all()
    return [_build_response(_quote_row_to_domain(row)) for row in rows]


@router.get("/quotes/{quote_id}", response_model=QuoteResponse)
def get_quote(quote_id: str, db: Session = Depends(get_db)):
    """Retrieve a previously committed quote by ID."""
    row = db.execute(
        select(QuoteRow).where(QuoteRow.quote_id == quote_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Quote not found")
    return _build_response(_quote_row_to_domain(row))


@router.get("/quotes/{quote_id}/replay", response_model=QuoteResponse)
def replay_quote(quote_id: str, db: Session = Depends(get_db)):
    """
    Re-price a stored quote using the same rule-version that was active
    when the quote was originally created.  The result must match the
    stored totals (determinism check).
    """
    row = db.execute(
        select(QuoteRow).where(QuoteRow.quote_id == quote_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Quote not found")

    snapshot = row.cart_snapshot
    if not snapshot:
        raise HTTPException(status_code=422, detail="Quote has no cart_snapshot; cannot replay")

    req = QuoteRequest(**snapshot)
    cart = _build_cart(req)
    units = cart.expand_units()
    rules = _rules_at_version(db, row.rule_version or _current_rule_version(db))
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    replayed = price_cart(cart, units, result, quote_id=row.quote_id)
    return _build_response(replayed)


# ── rule publishing ───────────────────────────────────────────────────────────

@router.post("/rules/publish", status_code=201)
def publish_rules(rules_payload: list[dict], db: Session = Depends(get_db)):
    """
    Atomically publish a new rule-set version.
    Inserts all rules at version = current_max + 1.
    Old versions remain queryable for replay.
    """
    new_version = _current_rule_version(db) + 1
    for rule_dict in rules_payload:
        rule_id = rule_dict.pop("rule_id", None)
        rule_type = rule_dict.pop("type", None)
        priority = rule_dict.pop("priority", 0)
        stackable = rule_dict.pop("stackable", False)
        exclusivity_group = rule_dict.pop("exclusivity_group", None)
        enabled = rule_dict.pop("enabled", True)
        db.add(PromotionRuleRow(
            rule_id=f"{rule_id}_v{new_version}" if rule_id else None,
            rule_type=rule_type,
            priority=priority,
            stackable=stackable,
            exclusivity_group=exclusivity_group,
            enabled=enabled,
            config=rule_dict,
            rule_version=new_version,
        ))
    db.commit()
    return {"rule_version": new_version, "rules_published": len(rules_payload)}
