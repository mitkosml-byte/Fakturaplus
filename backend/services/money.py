"""Money to the cent, worked out once - the one rule behind every amount the
program works out from a product: hours times a rate, a base times a VAT
rate, a gross pay times an insurance rate.

round(x, 2) is not used for these. It rounds half a cent to the even cent
and reads the number as binary, so round(2.675, 2) is 2.67 and round(0.495,
2) is 0.49 - a cent less than anyone works out on paper. cents() rounds half
a cent up, as on paper. The number is first read to nine decimals: far
below a cent, and far above the noise a binary sum of products carries
(5 h 10 min is 5.1666... h, never exactly that in binary)."""
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, List

_CENT = Decimal("0.01")


def cents(value: float) -> float:
    """The amount to the cent; half a cent is rounded away from zero."""
    return float(Decimal(f"{float(value):.9f}").quantize(_CENT, rounding=ROUND_HALF_UP))


def cents_that_add_up(parts: Iterable[float]) -> List[float]:
    """Parts to the cent that add up exactly to their total, rounded once:
    each part is what the running total grows by - the rounded sum so far
    less the rounded sum before it - so none is a cent further from its own
    exact amount than it must be. Rounded each on its own, three shifts of
    5 h 10 min at 4 € were 20,67 € each, 62,01 € added up, against the
    62,00 € of their 15 h 30 min; now they are 20,67 + 20,66 + 20,67. The
    app splits a schedule's days the same way (utils/money centsThatAddUp)."""
    shares: List[float] = []
    total = before = 0.0
    for part in parts:
        total += part
        upto = cents(total)
        shares.append(cents(upto - before))
        before = upto
    return shares
