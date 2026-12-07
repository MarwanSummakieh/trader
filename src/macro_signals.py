"""Market-regime signals shared by research and the tactical sleeve.

Pure functions over price and CPI series: no downloads, orders or ledger
writes. Each signal uses only information that was public on its date.
"""
from __future__ import annotations

from datetime import date, timedelta
import math

import pandas as pd

TREND_DAYS = 200
INFLATION_THRESHOLD = 0.03
# CPI for month M is published around the middle of month M+1.
CPI_PUBLICATION_LAG_DAYS = 45


def weekly_regimes(equity: pd.Series, vix: pd.Series, vix_3m: pd.Series) -> pd.DataFrame:
    """Trend and downturn stress at the last session of each week.

    ``trend_up`` is the equity close above its 200-session average.
    ``stress`` is the VIX above the three-month VIX: traders paying more for
    protection now than later, which has accompanied sharp selloffs.
    """
    frame = pd.DataFrame({"close": equity, "vix": vix, "vix_3m": vix_3m}).dropna(subset=["close"])
    frame["average"] = frame["close"].rolling(TREND_DAYS).mean()
    frame = frame.dropna(subset=["average"])
    frame["trend_up"] = frame["close"] > frame["average"]
    frame["stress"] = (frame["vix"] > frame["vix_3m"]).fillna(False)
    last = frame.groupby(frame.index.to_period("W-FRI")).tail(1)
    return last[["close", "average", "trend_up", "stress", "vix", "vix_3m"]]


def inflation_regime(cpi: pd.Series, as_of: date) -> dict:
    """Is consumer-price inflation high and accelerating, as known on ``as_of``?

    Uses the latest CPI month already published on that date. Active when the
    index is at least 3% above a year earlier and that rate is higher than it
    was six months before.
    """
    result = {"active": False, "yoy_pct": None, "yoy_6m_ago_pct": None, "data_month": None}
    if cpi is None or len(cpi) < 20:
        return result
    cutoff = pd.Timestamp(as_of - timedelta(days=CPI_PUBLICATION_LAG_DAYS))
    known = cpi.loc[cpi.index <= cutoff].dropna()
    if len(known) < 19:
        return result
    latest, year_ago, half_year_ago, earlier = known.iloc[-1], known.iloc[-13], known.iloc[-7], known.iloc[-19]
    if not all(math.isfinite(value) and value > 0 for value in (latest, year_ago, half_year_ago, earlier)):
        return result
    yoy, previous = latest / year_ago - 1, half_year_ago / earlier - 1
    return {"active": bool(yoy >= INFLATION_THRESHOLD and yoy > previous), "yoy_pct": yoy * 100,
            "yoy_6m_ago_pct": previous * 100, "data_month": known.index[-1].strftime("%Y-%m")}
