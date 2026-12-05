"""
SQLAlchemy ORM models for the pricing engine.

Tables:
  promotion_rules  — promotion rule definitions (config stored as JSON)
  quotes           — computed quotes with LRM-spread line allocations
  redemption_claims — ONCE_PER_30_DAYS claim lifecycle (M7)
"""
from __future__ import annotations
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, DateTime, Index, Integer, JSON, String, text
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class PromotionRule(Base):
    __tablename__ = "promotion_rules"

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stackable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    exclusivity_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1,
                                               server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=_now, server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=_now, server_default=text("now()"),
    )


class Quote(Base):
    __tablename__ = "quotes"

    quote_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4()),
    )
    customer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    total_discount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    # Serialized LineAllocation list
    line_allocations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    promotions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    optimal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1,
                                               server_default=text("1"))
    cart_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=_now, server_default=text("now()"),
    )

    __table_args__ = (
        Index("ix_quotes_customer_created", "customer_id", "created_at"),
    )


class RedemptionClaim(Base):
    __tablename__ = "redemption_claims"

    claim_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4()),
    )
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    quote_id: Mapped[str] = mapped_column(String(36), nullable=False)
    # RESERVED → REDEEMED | RELEASED | EXPIRED
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # Fast lookup for active claims per customer+rule (used in M7 claim check).
        Index("ix_claims_customer_rule_status", "customer_id", "rule_id", "status"),
        # Expiry sweep index (background job in M7).
        Index("ix_claims_expires_at", "expires_at"),
    )
