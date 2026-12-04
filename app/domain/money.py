"""Integer minor-unit arithmetic. No floats in money logic, ever."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP


def _d(v: int | float | str) -> Decimal:
    return Decimal(str(v))


def percent_off(unit_price: int, percent: int | float) -> int:
    """Round half-up per unit. E.g. 40% of 2000 → 800."""
    result = (_d(unit_price) * _d(percent) / _d(100)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(result)


def cap_discount(discount: int, eligible: int) -> int:
    """A discount never exceeds the eligible amount (and never goes negative)."""
    return min(max(discount, 0), max(eligible, 0))


def lrm_spread(total_discount: int, line_values: list[int]) -> list[int]:
    """
    Largest Remainder Method: spread total_discount across lines
    proportional to line_values, using pure integer arithmetic.
    Ties in remainder go to the LAST (highest-index) line.
    Invariant: sum(result) == total_discount, all values >= 0.
    """
    n = len(line_values)
    if n == 0:
        return []

    total_value = sum(line_values)
    if total_value == 0:
        # degenerate: distribute evenly, remainder to last
        base, rem = divmod(total_discount, n)
        result = [base] * n
        result[-1] += rem
        return result

    # numerator[i] = line_values[i] * total_discount
    # floor[i]     = numerator[i] // total_value
    # remainder[i] = numerator[i] %  total_value  (same denominator → comparable)
    numerators = [v * total_discount for v in line_values]
    floors = [num // total_value for num in numerators]
    remainders = [num % total_value for num in numerators]

    leftover = total_discount - sum(floors)  # always in [0, n)

    # Highest remainder first; equal remainders → highest index first (last line wins)
    order = sorted(range(n), key=lambda i: (-remainders[i], -i))

    result = floors[:]
    for idx in range(leftover):
        result[order[idx]] += 1

    return result
