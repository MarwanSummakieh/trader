#!/usr/bin/env python3
"""Create and observe a future-only ETF rotation shadow journal.

This CLI reads adjusted daily CSV prices by default. Only ``update --refresh``
downloads prices. It never connects to a broker or a trading ledger.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytz

from src.strategies import ROTATION_UNIVERSE


ET = pytz.timezone("America/New_York")
DEFAULT_STATE = Path("cache/rotation-shadow/state.json")
DEFAULT_DATA_DIR = Path("cache/daily_rotation_20261012")
REFRESH_DATA_DIR = Path("cache/rotation-shadow/prices")


def state_path(value: str | Path) -> Path:
    """Keep journal commands away from legacy SQLite files and aliases."""
    path = Path(value).expanduser()
    if path.suffix.lower() != ".json" or path.resolve().suffix.lower() != ".json":
        raise ValueError("Shadow state must be a separate .json file, never a trading .db or SQLite file")
    return path


def load_price_panels(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the frozen universe without forward filling missing observations."""
    opens, closes = {}, {}
    for ticker in ROTATION_UNIVERSE:
        path = data_dir / f"{ticker}.csv"
        if not path.is_file():
            raise ValueError(f"Missing adjusted daily price file: {path}")
        frame = pd.read_csv(path)
        missing = {"Date", "Open", "Close"} - set(frame.columns)
        if missing:
            raise ValueError(f"{path}: required columns missing: {', '.join(sorted(missing))}")
        if frame.empty:
            raise ValueError(f"{path}: no daily prices")
        # Daily date labels retain their written session date, including UTC
        # midnight labels. Converting those instants to ET would move a day.
        try:
            stamps = [pd.Timestamp(value) for value in frame["Date"]]
            if any(pd.isna(stamp) for stamp in stamps):
                raise ValueError("missing date")
            dates = pd.DatetimeIndex([stamp.date() for stamp in stamps], name="Date")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{path}: invalid daily session date") from exc
        if dates.has_duplicates or not dates.is_monotonic_increasing:
            raise ValueError(f"{path}: daily session dates must be unique and increasing")
        try:
            prices = frame[["Open", "Close"]].apply(pd.to_numeric, errors="raise").to_numpy(dtype=float)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{path}: invalid Open or Close price") from exc
        if not np.isfinite(prices).all() or (prices <= 0).any():
            raise ValueError(f"{path}: Open and Close prices must be finite and positive")
        opens[ticker] = pd.Series(prices[:, 0], index=dates)
        closes[ticker] = pd.Series(prices[:, 1], index=dates)
    open_panel = pd.DataFrame(opens).sort_index()
    close_panel = pd.DataFrame(closes).sort_index()
    if open_panel.isna().any().any() or close_panel.isna().any().any():
        raise ValueError("Frozen universe has mismatched daily sessions; missing prices cannot be filled")
    return open_panel, close_panel


def refresh_prices(data_dir: Path, *, history_start: str) -> None:
    """Fetch adjusted prices from the journal's fixed history start."""
    import yfinance as yf

    downloaded = {}
    for ticker in ROTATION_UNIVERSE:
        frame = yf.download(
            ticker, start=history_start, interval="1d", auto_adjust=True,
            progress=False, threads=False, multi_level_index=False,
        )
        if isinstance(frame.columns, pd.MultiIndex):
            frame = frame.droplevel(level=1, axis=1)
        if frame.empty or not {"Open", "Close"}.issubset(frame.columns):
            raise ValueError(f"No adjusted daily prices downloaded for {ticker}")
        frame = frame.dropna(subset=["Open", "Close"]).copy()
        if frame.empty:
            raise ValueError(f"No complete daily prices downloaded for {ticker}")
        values = frame[["Open", "Close"]].to_numpy(dtype=float)
        if not np.isfinite(values).all() or (values <= 0).any():
            raise ValueError(f"Invalid adjusted daily prices downloaded for {ticker}")
        frame.index = pd.DatetimeIndex([stamp.date() for stamp in frame.index], name="Date")
        if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
            raise ValueError(f"Invalid daily session dates downloaded for {ticker}")
        downloaded[ticker] = frame
    # Validate all files before replacing the existing cache. Daily universes
    # share a US session calendar; a partial download must not splice histories.
    reference = downloaded[ROTATION_UNIVERSE[0]].index
    if any(not frame.index.equals(reference) for frame in downloaded.values()):
        raise ValueError("Downloaded universe has mismatched daily sessions; retry when data is complete")
    data_dir.mkdir(parents=True, exist_ok=True)
    for ticker, frame in downloaded.items():
        path = data_dir / f"{ticker}.csv"
        temporary = path.with_suffix(".csv.tmp")
        frame.to_csv(temporary, index_label="Date")
        temporary.replace(path)


def print_status(state: dict) -> None:
    """Show independent full-allocation and capped shadow tracks separately."""
    print("Prospective ETF rotation shadow journal — simulated research tracks")
    print(f"Start: {state.get('start', state.get('start_date', 'unknown'))}")
    if state.get("as_of"):
        print(f"Last completed session: {state['as_of']}")
    tracks = state.get("tracks", {})
    if isinstance(tracks, list):
        tracks = {track.get("name", str(index)): track for index, track in enumerate(tracks)}
    for name, track in tracks.items():
        metrics = track.get("metrics", track)
        result = metrics.get("return_pct", metrics.get("net_return_pct", 0.0))
        drawdown = metrics.get("max_drawdown_pct", 0.0)
        exposure = metrics.get("mean_exposure_pct", 0.0)
        equity = metrics.get("ending_equity", metrics.get("equity", 10_000.0))
        print(f"  {name}: equity ${equity:,.2f}; net mark-to-market return {result:+.2f}%; "
              f"closing drawdown {drawdown:.2f}%; mean exposure {exposure:.2f}%")
    message = state.get("message", state.get("status", ""))
    if message:
        print(f"Status: {message}")
    if not state.get("as_of"):
        print("Waiting for a completed eligible session; no historical returns have been credited.")
    print("Full-allocation and 15% per-asset capped tracks are separate comparisons, not order instructions.")
    print("Adjusted prices and holdings represent synthetic total-return units.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a frozen future-only journal; existing files are never overwritten")
    init.add_argument("--state", type=Path, default=DEFAULT_STATE)
    init.add_argument("--start", help="First eligible ET session date (default: tomorrow ET)")
    update = commands.add_parser("update", help="Observe new completed sessions from adjusted daily prices")
    update.add_argument("--state", type=Path, default=DEFAULT_STATE)
    update.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    update.add_argument("--refresh", action="store_true", help="Download adjusted prices from the journal's fixed history start into cache/rotation-shadow/prices")
    status = commands.add_parser("status", help="Read the journal without downloads or trading connections")
    status.add_argument("--state", type=Path, default=DEFAULT_STATE)
    for command in (init, update, status):
        command.add_argument("--json", action="store_true", help="Print the complete state as JSON")
    args = parser.parse_args(argv)
    try:
        path = state_path(args.state)
        from src.shadow import create_shadow, read_shadow, update_shadow

        if args.command == "init":
            now = datetime.now(ET)
            start = args.start or (now.date() + timedelta(days=1)).isoformat()
            state = create_shadow(path, start=start, created_at=now)
        elif args.command == "update":
            # Read first: a nonexistent/corrupt journal must fail before optional
            # downloads or cache mutations, and update never implicitly creates it.
            journal = read_shadow(path)
            data_dir = args.data_dir
            if args.refresh:
                data_dir = REFRESH_DATA_DIR
                refresh_prices(data_dir, history_start=journal["history_start"])
            opens, closes = load_price_panels(data_dir)
            state = update_shadow(path, opens=opens, closes=closes)
        else:
            state = read_shadow(path)
        if args.json:
            print(json.dumps(state, indent=2, allow_nan=False))
        else:
            print_status(state)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Shadow journal: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
