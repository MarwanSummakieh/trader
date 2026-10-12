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
