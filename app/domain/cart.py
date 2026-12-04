"""Immutable cart domain model. Units are expanded from lines for the optimizer."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class CartUnit:
    line_id: str
    unit_index: int            # 1-based within its line
    product_id: str
    category_id: str
    unit_price_minor: int

    @property
    def label(self) -> str:
        """Stable label used in traces, e.g. 'SHIRT#1'."""
        return f"{self.product_id}#{self.unit_index}"


@dataclass(frozen=True)
class CartLine:
    line_id: str
    product_id: str
    category_id: str
    quantity: int
    unit_price_minor: int

    @property
    def subtotal_minor(self) -> int:
        return self.quantity * self.unit_price_minor


@dataclass(frozen=True)
class Cart:
    customer_id: str
    currency: str
    visit_count: int           # caller-supplied: visits this month
    lines: tuple[CartLine, ...]

    @property
    def subtotal_minor(self) -> int:
        return sum(line.subtotal_minor for line in self.lines)

    def expand_units(self) -> tuple[CartUnit, ...]:
        """Each unit in a line gets a 1-based index. Order follows line order."""
        units: list[CartUnit] = []
        for line in self.lines:
            for i in range(1, line.quantity + 1):
                units.append(CartUnit(
                    line_id=line.line_id,
                    unit_index=i,
                    product_id=line.product_id,
                    category_id=line.category_id,
                    unit_price_minor=line.unit_price_minor,
                ))
        return tuple(units)
