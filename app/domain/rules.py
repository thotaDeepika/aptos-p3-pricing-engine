"""Pydantic v2 rule schemas. All 7 rule types validated at creation time."""
from __future__ import annotations
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field, TypeAdapter, model_validator
from datetime import datetime


class _RuleBase(BaseModel):
    rule_id: str
    priority: int = 0
    exclusivity_group: str | None = None
    stackable: bool = False   # default: non-stackable (each unit used by at most one)
    enabled: bool = True
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class PercentOffRule(_RuleBase):
    """Percentage off matching items or category."""
    type: Literal["PERCENT_OFF"]
    percent: float
    product_ids: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)
    max_discount_minor: int | None = None   # per-unit cap

    @model_validator(mode="after")
    def _check(self) -> "PercentOffRule":
        if not self.product_ids and not self.category_ids:
            raise ValueError("PERCENT_OFF needs product_ids or category_ids")
        if not (0 < self.percent <= 100):
            raise ValueError("percent must be in (0, 100]")
        return self


class FixedOffRule(_RuleBase):
    """Fixed minor-unit discount off matching items or category."""
    type: Literal["FIXED_OFF"]
    amount_minor: int
    product_ids: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "FixedOffRule":
        if not self.product_ids and not self.category_ids:
            raise ValueError("FIXED_OFF needs product_ids or category_ids")
        if self.amount_minor <= 0:
            raise ValueError("amount_minor must be positive")
        return self


class BuyXGetYRule(_RuleBase):
    """Buy X qualifying items, get Y cheapest eligible items free."""
    type: Literal["BUY_X_GET_Y"]
    buy_product_ids: list[str] = Field(default_factory=list)
    buy_category_ids: list[str] = Field(default_factory=list)
    buy_quantity: int
    get_product_ids: list[str] = Field(default_factory=list)
    get_category_ids: list[str] = Field(default_factory=list)
    get_quantity: int = 1

    @model_validator(mode="after")
    def _check(self) -> "BuyXGetYRule":
        if not self.buy_product_ids and not self.buy_category_ids:
            raise ValueError("BUY_X_GET_Y needs buy_product_ids or buy_category_ids")
        if not self.get_product_ids and not self.get_category_ids:
            raise ValueError("BUY_X_GET_Y needs get_product_ids or get_category_ids")
        if self.buy_quantity < 1:
            raise ValueError("buy_quantity must be >= 1")
        if self.get_quantity < 1:
            raise ValueError("get_quantity must be >= 1")
        return self


class BundleItem(BaseModel):
    product_id: str
    quantity: int = 1


class BundleRule(_RuleBase):
    """All listed items together cost bundle_price_minor (fixed total)."""
    type: Literal["BUNDLE"]
    items: list[BundleItem]
    bundle_price_minor: int   # fixed total price for the bundle set

    @model_validator(mode="after")
    def _check(self) -> "BundleRule":
        if len(self.items) < 2:
            raise ValueError("BUNDLE requires at least 2 items")
        if self.bundle_price_minor < 0:
            raise ValueError("bundle_price_minor must be >= 0")
        return self


class OrderThresholdRule(_RuleBase):
    """
    Order-level discount applied when the subtotal AFTER item discounts
    reaches threshold_minor. Evaluated per full candidate combination —
    never treated as an independent fixed saving.
    """
    type: Literal["ORDER_THRESHOLD"]
    threshold_minor: int
    percent: float | None = None
    amount_minor: int | None = None

    @model_validator(mode="after")
    def _check(self) -> "OrderThresholdRule":
        if self.threshold_minor <= 0:
            raise ValueError("threshold_minor must be positive")
        has_pct = self.percent is not None
        has_amt = self.amount_minor is not None
        if has_pct == has_amt:   # both True or both False
            raise ValueError("ORDER_THRESHOLD needs exactly one of percent or amount_minor")
        if has_pct and not (0 < self.percent <= 100):
            raise ValueError("percent must be in (0, 100]")
        if has_amt and self.amount_minor <= 0:
            raise ValueError("amount_minor must be positive")
        return self


class NthVisitRule(_RuleBase):
    """Order-level discount applied exactly when visit_count == nth this month."""
    type: Literal["NTH_VISIT"]
    nth: int
    percent: float | None = None
    amount_minor: int | None = None

    @model_validator(mode="after")
    def _check(self) -> "NthVisitRule":
        if self.nth < 1:
            raise ValueError("nth must be >= 1")
        has_pct = self.percent is not None
        has_amt = self.amount_minor is not None
        if has_pct == has_amt:
            raise ValueError("NTH_VISIT needs exactly one of percent or amount_minor")
        if has_pct and not (0 < self.percent <= 100):
            raise ValueError("percent must be in (0, 100]")
        return self


class OncePer30DaysRule(_RuleBase):
    """
    Discount limited to once per customer per rolling 30 days.
    Can target specific products/categories (item-level) or the whole
    order (no product_ids / category_ids). Redemption state is tracked
    in redemption_claims with RESERVED/REDEEMED/RELEASED/EXPIRED lifecycle.
    """
    type: Literal["ONCE_PER_30_DAYS"]
    percent: float | None = None
    amount_minor: int | None = None
    product_ids: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "OncePer30DaysRule":
        has_pct = self.percent is not None
        has_amt = self.amount_minor is not None
        if has_pct == has_amt:
            raise ValueError("ONCE_PER_30_DAYS needs exactly one of percent or amount_minor")
        if has_pct and not (0 < self.percent <= 100):
            raise ValueError("percent must be in (0, 100]")
        if has_amt and self.amount_minor <= 0:
            raise ValueError("amount_minor must be positive")
        return self


# Discriminated union keyed on the "type" field.
PromotionRule = Annotated[
    Union[
        PercentOffRule,
        FixedOffRule,
        BuyXGetYRule,
        BundleRule,
        OrderThresholdRule,
        NthVisitRule,
        OncePer30DaysRule,
    ],
    Field(discriminator="type"),
]

_adapter: TypeAdapter[PromotionRule] = TypeAdapter(PromotionRule)  # built once at import


def parse_rule(data: dict) -> PromotionRule:
    """Validate and parse a rule dict. Raises pydantic.ValidationError on bad input."""
    return _adapter.validate_python(data)
