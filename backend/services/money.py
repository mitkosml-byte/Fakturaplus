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

_CENT = Decimal("0.01")


def cents(value: float) -> float:
    """The amount to the cent; half a cent is rounded away from zero."""
    return float(Decimal(f"{float(value):.9f}").quantize(_CENT, rounding=ROUND_HALF_UP))
