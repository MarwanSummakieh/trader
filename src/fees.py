"""
Shared estimated equity regulatory fees and simulated crypto commissions.

Alpaca charges $0 commission on US stocks/ETFs. The real costs are:
  1. the bid/ask spread on market orders — modeled per side by
     config.FEE_SLIPPAGE_PCT in the fill price (entry higher, exit lower);
  2. small regulatory pass-through fees on SELLS only — SEC fee (a fraction
     of proceeds) plus FINRA TAF (per share, capped). Buys carry neither.

Both the live/paper close path and historical simulator use this model. The
crypto instance is simulated: its configurable commission is a venue benchmark,
not actual broker settlement. Other account charges and market impact may exist.
"""

from __future__ import annotations

import config
import math


def crypto_trading_fee(price: float, qty: float, rate: float | None = None) -> float:
    """Simulated taker commission per fill, separate from spread/slippage.

    The default is a conservative venue benchmark, not an actual Alpaca charge:
    the bot's crypto instance uses SimBroker. Persist the entry's rate for exits
    so later configuration changes do not rewrite that trade's cost assumptions.
    """
    rate = config.CRYPTO_TAKER_FEE_PCT if rate is None else rate
    if not all(math.isfinite(value) for value in (price, qty, rate)) or not 0 <= rate < 1:
        raise ValueError("Crypto fee inputs must be finite and rate in [0,1)")
    return max(0.0, price) * max(0.0, qty) * rate


def sell_regulatory_fee(
    price: float,
    qty: float,
    sec_rate: float | None = None,
    taf_per_share: float | None = None,
    taf_cap: float | None = None,
) -> float:
    """Total SEC + FINRA TAF charged when selling `qty` shares at `price`.

    Rates default to config; the backtest passes them explicitly so a sweep
    is self-contained and tests can pin them.
    """
    if qty <= 0 or price <= 0:
        return 0.0
    sec_rate = config.ALPACA_SEC_FEE_RATE if sec_rate is None else sec_rate
    taf_per_share = config.ALPACA_FINRA_TAF_PER_SHARE if taf_per_share is None else taf_per_share
    taf_cap = config.ALPACA_FINRA_TAF_CAP if taf_cap is None else taf_cap

    sec = price * qty * sec_rate
    taf = min(qty * taf_per_share, taf_cap)
    return sec + taf
