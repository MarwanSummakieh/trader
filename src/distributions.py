"""Published cash distributions for sleeve ETFs.

Alpaca paper accounts do not pay dividends, so an income sleeve on paper would
show ex-dividend price drops without the matching cash. The runtime reads
published per-share rates here and credits them to the sleeve as simulated
income. Nothing in this module places orders or touches a ledger.
"""
from __future__ import annotations

from datetime import date, timedelta

LOOKBACK_DAYS = 400


def read_distributions(symbols, *, today: date | None = None, ticker_factory=None) -> dict[str, list[tuple[date, float]]]:
    """Return ``{symbol: [(ex_date, cash_per_share), ...]}`` for roughly the last 13 months."""
    if ticker_factory is None:
        import yfinance as yf
        ticker_factory = yf.Ticker
    today = today or date.today()
    cutoff = today - timedelta(days=LOOKBACK_DAYS)
    result = {}
    for symbol in symbols:
        series = ticker_factory(symbol).dividends
        rows = []
        for stamp, rate in series.items():
            ex_date = stamp.date() if hasattr(stamp, "date") else date.fromisoformat(str(stamp)[:10])
            rate = float(rate)
            if cutoff <= ex_date <= today and rate > 0:
                rows.append((ex_date, rate))
        result[symbol] = sorted(rows)
    return result


def trailing_rates(history: dict[str, list[tuple[date, float]]], *, today: date) -> dict[str, dict]:
    """Summarize the last twelve months of payments per share for each symbol."""
    cutoff = today - timedelta(days=365)
    summary = {}
    for symbol, rows in history.items():
        recent = [(ex_date, rate) for ex_date, rate in rows if cutoff < ex_date <= today]
        summary[symbol] = {
            "per_share_12m": sum(rate for _, rate in recent),
            "payments_12m": len(recent),
            "last_ex_date": recent[-1][0].isoformat() if recent else None,
            "last_rate": recent[-1][1] if recent else None,
        }
    return summary
