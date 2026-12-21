"""Exact fixed-point financial arithmetic conventions.

All monetary balances, NAVs, and share counts in Torrance use Python Decimal
and PostgreSQL NUMERIC to eliminate IEEE-754 floating-point drift.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import PlainSerializer

MONEY_QUANT = Decimal("0.0001")
CENTS_QUANT = Decimal("0.01")


def quantize_money(value: Decimal | str | int) -> Decimal:
    """Normalize a financial figure to 4 decimal places (NUMERIC(20, 4))."""
    return Decimal(str(value)).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def quantize_cents(value: Decimal | str | int) -> Decimal:
    """Round a financial figure to 2 decimal places using standard half-up rounding."""
    return Decimal(str(value)).quantize(CENTS_QUANT, rounding=ROUND_HALF_UP)


# Serializes as an exact decimal string in JSON / OpenAPI so browsers never suffer float loss.
ExactDecimal = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(quantize_money(v), "f"), return_type=str, when_used="json"),
]
