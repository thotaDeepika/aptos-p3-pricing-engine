"""API route handlers for the pricing engine."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_active_rules, get_db
from app.api.schemas import (
    LineAllocationOut, PromotionTraceOut, QuoteRequest, QuoteResponse,
)
from app.db.models import Quote as QuoteRow
from app.domain.cart import Cart, CartLine
from app.engine.candidates import generate_candidates
from app.engine.compiler import CompiledRule
from app.engine.index import RuleIndex
from app.engine.optimizer import optimize
from app.engine.pricer import price_cart
from app.services.commit_pricer import commit_price_cart

router = APIRouter()


def _build_response(quote) -> QuoteResponse:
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


@router.get("/health")
def health():
    """Liveness probe."""
    return {"status": "ok"}


@router.post("/quotes", response_model=QuoteResponse)
def create_quote(
    req: QuoteRequest,
    rules: list[CompiledRule] = Depends(get_active_rules),
):
    """
    Price a cart without storing anything or reserving claims.
    Safe to call multiple times; has no side effects.
    """
    cart = _build_cart(req)
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    result = optimize(cands, cart)
    quote = price_cart(cart, units, result)
    return _build_response(quote)


@router.post("/orders", response_model=QuoteResponse, status_code=201)
def create_order(
    req: QuoteRequest,
    rules: list[CompiledRule] = Depends(get_active_rules),
    db: Session = Depends(get_db),
):
    """
    Commit pricing: reserve ONCE_PER_30_DAYS claims, store quote in DB.
    Re-optimizes automatically if any claim is already redeemed.
    """
    cart = _build_cart(req)
    units = cart.expand_units()
    quote, result = commit_price_cart(cart, units, rules, db)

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
    ))
    db.commit()
    return _build_response(quote)


@router.get("/quotes/{quote_id}", response_model=QuoteResponse)
def get_quote(
    quote_id: str,
    db: Session = Depends(get_db),
):
    """Retrieve a previously committed quote by ID."""
    row = db.execute(
        select(QuoteRow).where(QuoteRow.quote_id == quote_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Quote not found")

    from app.engine.pricer import LineAllocation, PromotionTrace, Quote
    quote = Quote(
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
    return _build_response(quote)
