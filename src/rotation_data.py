"""Completed-month ETF signal data for the executable paper rotation.

Orders use fresh broker quotes. Adjusted daily closes here are used only to
rank ETFs; they are never interpreted as executable prices or share counts.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile

import exchange_calendars
import numpy as np
import pandas as pd

from .strategies import ROTATION_UNIVERSE


def _check(closes: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    if (not isinstance(closes.index, pd.DatetimeIndex) or closes.index.tz is not None
            or not closes.index.is_unique or not closes.index.is_monotonic_increasing
            or closes.index.hasnans or not closes.index.equals(closes.index.normalize())):
        raise ValueError("invalid ETF daily session labels")
    if list(closes.columns) != list(ROTATION_UNIVERSE):
        raise ValueError("all frozen ETF constituents are required in order")
    calendar = exchange_calendars.get_calendar("XNYS", start=start - pd.Timedelta(days=10),
                                              end=end + pd.Timedelta(days=10))
    expected = calendar.sessions_in_range(start, end - pd.Timedelta(days=1))
    if not closes.index.equals(expected):
        raise ValueError("incomplete completed-month ETF session calendar")
    if not np.isfinite(closes.to_numpy(dtype=float)).all() or (closes <= 0).any().any():
        raise ValueError("missing or invalid completed-month ETF price")
    return closes


def get_rotation_closes(as_of, cache_dir: Path, *, downloader=None) -> pd.DataFrame:
    """Reuse an audited monthly cache, otherwise fetch a complete fixed panel.

    The exclusive download end is the execution month's first day, so even a
    daily candle changing during the current session cannot change a signal.
    """
    end = pd.Timestamp(pd.Timestamp(as_of).date()).replace(day=1)
    start = end - pd.DateOffset(months=14)
    destination = Path(cache_dir) / end.strftime("%Y-%m")
    prices_path, manifest_path = destination / "closes.csv", destination / "manifest.json"
    if prices_path.exists() or manifest_path.exists():
        if not prices_path.exists() or not manifest_path.exists():
            raise ValueError("incomplete monthly signal cache; preserve and inspect it")
        raw = prices_path.read_bytes()
        metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (metadata.get("sha256") != hashlib.sha256(raw).hexdigest()
                or metadata.get("start") != start.date().isoformat()
                or metadata.get("end_exclusive") != end.date().isoformat()
                or metadata.get("universe") != list(ROTATION_UNIVERSE)):
            raise ValueError("monthly signal cache hash or protocol changed")
        return _check(pd.read_csv(prices_path, index_col="Date", parse_dates=True), start, end)
    if downloader is None:
        import yfinance as yf
        downloader = yf.download

    def fetch(symbol):
        frame = downloader(symbol, start=start.date().isoformat(), end=end.date().isoformat(),
                           interval="1d", auto_adjust=True, progress=False, threads=False,
                           multi_level_index=False)
        if frame is None or frame.empty:
            raise ValueError(f"ETF signal data unavailable: {symbol}")
        if isinstance(frame.columns, pd.MultiIndex):
            frame = frame.droplevel(1, axis=1)
        dates = pd.DatetimeIndex([pd.Timestamp(stamp).date() for stamp in frame.index], name="Date")
        return symbol, pd.Series(frame["Close"].to_numpy(dtype=float), index=dates)

    with ThreadPoolExecutor(max_workers=3) as pool:
        fetched = dict(pool.map(fetch, ROTATION_UNIVERSE))
    closes = _check(pd.DataFrame({symbol: fetched[symbol] for symbol in ROTATION_UNIVERSE}), start, end)
    destination.mkdir(parents=True, exist_ok=True)
    # Both files are published from a fully validated panel. A crash between
    # replacements leaves an incomplete cache, which fails closed above.
    with tempfile.TemporaryDirectory(prefix="publish-", dir=destination) as temporary:
        csv = Path(temporary) / "closes.csv"
        csv.write_text(closes.to_csv(index_label="Date", float_format="%.12g"), encoding="utf-8")
        metadata = {"universe": list(ROTATION_UNIVERSE), "start": start.date().isoformat(),
                    "end_exclusive": end.date().isoformat(), "auto_adjust": True,
                    "provider": "Yahoo Finance via yfinance",
                    "sha256": hashlib.sha256(csv.read_bytes()).hexdigest()}
        manifest = Path(temporary) / "manifest.json"
        manifest.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        csv.replace(prices_path)
        manifest.replace(manifest_path)
    return _check(pd.read_csv(prices_path, index_col="Date", parse_dates=True), start, end)
