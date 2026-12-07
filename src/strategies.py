"""Causal strategy definitions shared by research and runtime code.

Daily inputs must be split/dividend-adjusted closes. Monthly rotation uses
only completed calendar months, then trades in the following month. This
module performs no downloads, order submissions, or ledger writes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import math

import pandas as pd


ROTATION_UNIVERSE = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC")

# Fixed-weight income sleeves (researched 2026-11-15, see
# reports/income-allocation-20261115.md). Weights are held, not forecast:
#   SGOV  0-3 month US Treasury bills   - the stable core, pays monthly
#   JPST  ultra-short investment-grade  - slightly above bills, pays monthly
#   JEPI  covered-call equity income    - highest payout, carries stock risk
#   SCHD  dividend-growth equities      - quarterly, carries stock risk
# "steady" keeps 70% in bill-like funds so a stock bear market moves the
# sleeve by single digits; "cash" removes stock risk; "yield" trades more
# drawdown for more income.
INCOME_PROFILES = {
    "cash": {"SGOV": 1.0},
    "steady": {"SGOV": 0.50, "JPST": 0.20, "JEPI": 0.15, "SCHD": 0.15},
    "yield": {"SGOV": 0.30, "JPST": 0.20, "JEPI": 0.30, "SCHD": 0.20},
}
INCOME_UNIVERSE = ("SGOV", "JPST", "JEPI", "SCHD")
# Aggressive regime sleeve (researched 2026-11-15, see
# reports/tactical-regimes-20261115.md). Leverage -> (long fund, inverse fund):
# QLD/TQQQ are 2x/3x daily Nasdaq-100, PSQ/SQQQ are -1x/-3x.
TACTICAL_FUNDS = {2: ("QLD", "PSQ"), 3: ("TQQQ", "SQQQ")}
TACTICAL_UNIVERSE = ("QLD", "TQQQ", "PSQ", "SQQQ", "SGOV", "GLD", "DBC")
# Every symbol any sleeve strategy may own. A book that switches strategy
# still has to price and sell what the previous strategy bought.
SLEEVE_SYMBOLS = tuple(dict.fromkeys(ROTATION_UNIVERSE + INCOME_UNIVERSE + TACTICAL_UNIVERSE))


def tactical_target_weights(*, trend_up: bool, stress: bool, inflation: bool,
                            leverage: int = 2, allow_short: bool = False) -> dict[str, float]:
    """Map the weekly market regime to an allocation.

    Rising trend: the leveraged Nasdaq-100 fund, halved in favour of gold and
    commodities while inflation is high and accelerating. Falling trend:
    Treasury bills. The inverse fund is used only when ``allow_short`` is set
    and the falling trend comes with volatility stress; in testing every
    shorting rule earned less than simply holding bills.
    """
    try:
        long_fund, inverse_fund = TACTICAL_FUNDS[leverage]
    except KeyError:
        raise ValueError("Tactical leverage must be 2 or 3") from None
    if trend_up:
        return {long_fund: 0.5, "GLD": 0.25, "DBC": 0.25} if inflation else {long_fund: 1.0}
    if allow_short and stress:
        return {inverse_fund: 1.0}
    return {"SGOV": 1.0}


def income_target_weights(profile: str) -> dict[str, float]:
    """Return a copy of a named fixed-weight income allocation."""
    try:
        weights = dict(INCOME_PROFILES[profile])
    except KeyError:
        raise ValueError(f"Unknown income profile {profile!r}; choose one of {sorted(INCOME_PROFILES)}") from None
    if abs(sum(weights.values()) - 1.0) > 1e-9 or any(w <= 0 for w in weights.values()):
        raise ValueError("Income profile weights must be positive and sum to one")
    return weights


@dataclass(frozen=True)
class RotationDecision:
    """A completed month signal; absent target slots remain in cash.

    ``ready=False`` means an unavailable decision, rather than a cash signal:
    consumers must retain existing holdings instead of liquidating them.
    A ready decision with no target weights intentionally selects all cash.
    """

    execution_month: str
    signal_date: date | None = None
    momentum: dict[str, float] = field(default_factory=dict)
    target_weights: dict[str, float] = field(default_factory=dict)
    ready: bool = False
    reason: str = ""


def monthly_rotation_targets(
    closes: pd.DataFrame,
    as_of: date | pd.Timestamp,
    lookback_months: int = 6,
    top_n: int = 3,
) -> RotationDecision:
    """Rank a fixed universe using completed month-end total returns.

    For an October execution, the signal is September's final observed
    session, compared with March's final observed session for a six-month
    lookback. Ties break by ticker. Each positive selected symbol receives
    ``1 / top_n`` weight, with unfilled slots held in cash. Current/future
    month bars are ignored, even if supplied in a full research dataframe.

    All columns constitute the intended universe. Missing/invalid month-end
    prices fail the *whole* decision closed, so data outages cannot silently
    change the universe or turn a missing signal into an all-cash exit.
    The latest signal row must fall within four calendar days of month end;
    callers still need an exchange calendar and fresh quotes before orders.
    """
    if not isinstance(lookback_months, int) or isinstance(lookback_months, bool) or lookback_months < 1:
        raise ValueError("lookback_months must be a positive integer")
    if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
        raise ValueError("top_n must be a positive integer")
    timestamp = pd.Timestamp(as_of)
    if pd.isna(timestamp):
        raise ValueError("as_of must be a valid session date")
    execution_period = pd.Period(timestamp.date(), freq="M")
    execution_month = str(execution_period)

    def unavailable(reason: str) -> RotationDecision:
        return RotationDecision(execution_month=execution_month, reason=reason)

    if closes is None or closes.empty or not len(closes.columns):
        return unavailable("missing daily closes")
    if closes.columns.has_duplicates or any(not isinstance(ticker, str) for ticker in closes.columns):
        raise ValueError("close columns must contain unique ticker strings")
    if not isinstance(closes.index, pd.DatetimeIndex):
        raise ValueError("closes must have a DatetimeIndex of session dates")
    if closes.index.hasnans:
        return unavailable("invalid session date")

    # Daily dates are session labels, not instants. Keep the written date
    # rather than shifting a UTC midnight label into the preceding ET day.
    session_dates = pd.DatetimeIndex([stamp.date() for stamp in closes.index])
    if session_dates.has_duplicates or not session_dates.is_monotonic_increasing:
        raise ValueError("close session dates must be unique and increasing")
    periods = session_dates.to_period("M")
    signal_period = execution_period - 1
    horizon_period = signal_period - lookback_months
    signal_rows = closes.loc[periods == signal_period]
    horizon_rows = closes.loc[periods == horizon_period]
    if signal_rows.empty or horizon_rows.empty:
        return unavailable("insufficient completed monthly history")
    signal_date = pd.Timestamp(signal_rows.index[-1]).date()
    horizon_date = pd.Timestamp(horizon_rows.index[-1]).date()
    if (signal_period.end_time.date() - signal_date).days > 4:
        return unavailable("stale completed month signal")
    if (horizon_period.end_time.date() - horizon_date).days > 4:
        return unavailable("missing horizon month-end close")

    momentum: dict[str, float] = {}
    for ticker in closes.columns:
        try:
            latest = float(signal_rows[ticker].iloc[-1])
            previous = float(horizon_rows[ticker].iloc[-1])
        except (TypeError, ValueError):
            return unavailable(f"invalid month-end close: {ticker}")
        if not (math.isfinite(latest) and math.isfinite(previous) and latest > 0 and previous > 0):
            return unavailable(f"missing or invalid month-end close: {ticker}")
        momentum[ticker] = latest / previous - 1.0

    selected = sorted(momentum, key=lambda ticker: (-momentum[ticker], ticker))[:top_n]
    weights = {ticker: 1.0 / top_n for ticker in selected if momentum[ticker] > 0}
    return RotationDecision(
        execution_month=execution_month,
        signal_date=signal_date,
        momentum=momentum,
        target_weights=weights,
        ready=True,
    )
