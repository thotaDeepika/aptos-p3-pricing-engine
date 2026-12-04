"""FastAPI request/response models for the pricing engine API."""
from __future__ import annotations
from pydantic import BaseModel, Field


class CartLineIn(BaseModel):
    line_id: str
    product_id: str
    category_id: str
    quantity: int = Field(ge=1)
    unit_price_minor: int = Field(ge=0)


class QuoteRequest(BaseModel):
    customer_id: str
    currency: str = "USD"
    visit_count: int = Field(default=1, ge=1)
    lines: list[CartLineIn] = Field(min_length=1)


class LineAllocationOut(BaseModel):
    line_id: str
    original_minor: int
    discount_minor: int
    final_minor: int


class PromotionTraceOut(BaseModel):
    rule_id: str
    rule_type: str
    saving_minor: int
    affected_line_ids: list[str]


class QuoteResponse(BaseModel):
    quote_id: str
    customer_id: str
    currency: str
    subtotal_minor: int
    total_discount_minor: int
    total_minor: int
    lines: list[LineAllocationOut]
    promotions: list[PromotionTraceOut]
    optimal: bool
