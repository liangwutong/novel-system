"""Simulation of Google Cloud Standard, global, text, USD per million tokens."""

from decimal import ROUND_CEILING, Decimal

from .rates import Price


def global_price(cny_per_usd: Decimal) -> Price:
    """Conservative per-token conversion; never reads or authorizes a live account."""
    if not isinstance(cny_per_usd, Decimal) or not cny_per_usd.is_finite() or cny_per_usd <= 0:
        raise ValueError("exchange_rate")

    def nano(usd_per_million):
        return int(
            (cny_per_usd * 1000 * Decimal(usd_per_million)).to_integral_value(
                rounding=ROUND_CEILING
            )
        )

    return Price(input=nano("4"), output=nano("20"), cached=nano("0.20"))
