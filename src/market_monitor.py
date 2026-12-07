"""Market monitor: trend, downturn stress, inflation, the news and social pulses in one reading.

The tactical sleeve trades from the weekly part of this reading; every
strategy shows it on the dashboard. Reads public data only (Yahoo prices,
FRED CPI, RSS headlines, social posts). It never raises and never places orders.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import io
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .macro_signals import inflation_regime, weekly_regimes

ET = ZoneInfo("America/New_York")
FRED_CPI_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL"
SYMBOLS = {"QQQ": "QQQ", "VIX": "^VIX", "VIX3M": "^VIX3M"}
MAX_WEEK_AGE_DAYS = 10
RETRY = timedelta(minutes=15)


def read_market_closes(today: date, *, ticker_factory=None) -> pd.DataFrame:
    """Completed daily closes for the Nasdaq-100 fund and both VIX horizons."""
    if ticker_factory is None:
        import yfinance as yf
        ticker_factory = yf.Ticker
    columns = {}
    for name, symbol in SYMBOLS.items():
        frame = ticker_factory(symbol).history(period="2y", auto_adjust=True)
        if frame is None or frame.empty:
            if name == "QQQ":
                raise ValueError("Equity price history is unavailable")
            continue  # a missing VIX horizon only disables the stress reading
        columns[name] = pd.Series(frame["Close"].to_numpy(dtype=float),
                                  index=pd.DatetimeIndex([stamp.date() for stamp in frame.index]))
    closes = pd.DataFrame(columns).reindex(columns=list(SYMBOLS))
    # Today's bar is still forming during the session; signals use closed days.
    return closes.loc[closes.index < pd.Timestamp(today)]


def read_cpi(*, session=None) -> pd.Series:
    """US consumer price index (seasonally adjusted, all items) from FRED."""
    response = (session or requests).get(FRED_CPI_URL, timeout=20)
    if response.status_code != 200 or len(response.content) > 2_000_000:
        raise ValueError(f"CPI download failed (HTTP {response.status_code})")
    frame = pd.read_csv(io.StringIO(response.text), index_col=0, parse_dates=True)
    series = pd.to_numeric(frame.iloc[:, 0], errors="coerce").dropna()
    if len(series) < 24:
        raise ValueError("CPI history is too short")
    return series


class MarketMonitor:
    def __init__(self, *, price_reader=read_market_closes, cpi_reader=read_cpi, pulse=None, social=None):
        self.price_reader, self.cpi_reader, self.pulse, self.social = price_reader, cpi_reader, pulse, social
        self._closes = self._cpi = None
        self._closes_day = self._cpi_day = None
        self._retry_after = None
        self._error = None

    def _refresh(self, now: datetime, today: date):
        if self._retry_after and now < self._retry_after:
            return
        try:
            if self._closes_day != today:
                self._closes, self._closes_day = self.price_reader(today), today
            if self._cpi_day != today:
                self._cpi, self._cpi_day = self.cpi_reader(), today
            self._error = self._retry_after = None
        except Exception as exc:
            # Keep the last good data; the age check below decides if it is usable.
            self._error = f"Market data refresh failed ({type(exc).__name__})"
            self._retry_after = now + RETRY

    def read(self, now: datetime, headlines=()) -> dict:
        now = now.astimezone(timezone.utc)
        today = now.astimezone(ET).date()
        self._refresh(now, today)
        reading = {"available": False, "error": self._error, "checked_at": now.isoformat(), "news": None}
        if self.pulse is not None:
            try:
                reading["news"] = self.pulse.read(now, headlines)
            except Exception as exc:
                reading["news"] = {"error": f"News pulse unavailable ({type(exc).__name__})"}
        if self.social is not None:
            try:
                reading["social"] = self.social.read(now)
            except Exception as exc:
                reading["social"] = {"available": False, "error": f"Social pulse unavailable ({type(exc).__name__})"}
        try:
            if self._closes is None or self._closes.empty:
                raise ValueError(self._error or "Market data has not loaded yet")
            closes = self._closes.loc[self._closes.index < pd.Timestamp(today)]
            regimes = weekly_regimes(closes["QQQ"], closes["VIX"], closes["VIX3M"])
            # Weeks run Saturday to Friday; one is complete from its Saturday on.
            saturday = pd.Timestamp(today - timedelta(days=(today.weekday() - 5) % 7))
            week = regimes.loc[regimes.index < saturday]
            if week.empty or regimes.empty:
                raise ValueError("Not enough price history for a 200-day trend")
            last, latest = week.iloc[-1], regimes.iloc[-1]
            week_ending = week.index[-1].date()
            if (today - week_ending).days > MAX_WEEK_AGE_DAYS:
                raise ValueError(f"Latest completed week ends {week_ending}; market data is stale")
            inflation = inflation_regime(self._cpi, today)

            def numbers(row):
                value = {"trend_up": bool(row["trend_up"]), "stress": bool(row["stress"]),
                         "close": float(row["close"]), "average_200d": float(row["average"]),
                         "distance_pct": float(row["close"] / row["average"] - 1) * 100}
                for key in ("vix", "vix_3m"):
                    value[key] = float(row[key]) if pd.notna(row[key]) else None
                return value

            reading.update(available=True, week_ending=week_ending.isoformat(), **numbers(last),
                           downturn=bool(not last["trend_up"] and last["stress"]), inflation=inflation,
                           latest={"as_of": regimes.index[-1].date().isoformat(), **numbers(latest)})
        except Exception as exc:
            reading["error"] = str(exc) if isinstance(exc, ValueError) else f"Market signals failed ({type(exc).__name__})"
        return reading
