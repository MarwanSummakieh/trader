"""Frozen-rule forward diagnostic on new data after the September 3 research.

No strategy search, broker imports, orders, ledger access, or runtime changes.
Prices download to a separate dated trusted local cache only.
"""
from dataclasses import asdict, replace
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "reports"))

import numpy as np
import pandas as pd
from research_friction_20261012 import BASELINE, SIGNALS
from src.backtest import ET, build_signal_frame, compute_metrics, fetch_universe, simulate, slice_frames
from src.universe import CRYPTO, STOCKS
from src.validation import json_safe


def source_hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("reports/research_forward_20261012.py",
                         "reports/research_friction_20261012.py", "src/backtest.py",
                         "src/analyzer.py", "src/indicators.py", "src/risk.py",
                         "src/fees.py", "src/universe.py")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true",
                        help="Explicitly acquire new prices; allowed only on October 12, 2026 ET")
    args = parser.parse_args()
    source_before = source_hashes()
    start, end = date(2026, 9, 4), date(2026, 10, 12)
    stamp = "20261012"
    if args.refresh:
        if datetime.now(ET).strftime("%Y%m%d") != stamp:
            parser.error("This experiment's refresh is limited to its frozen October 12, 2026 date")
        fetch_universe(STOCKS, CRYPTO, 59, refresh=True, max_workers=6)
    raw = {}
    for asset, symbols in (("stock", STOCKS), ("crypto", CRYPTO)):
        for ticker in symbols:
            path = ROOT / "cache" / f"{ticker}_59d_{stamp}.pkl"
            if not path.exists():
                raise RuntimeError(f"Missing frozen cache: {path}; cannot mix acquisition dates")
            intra, daily = pd.read_pickle(path)
            raw[ticker] = asset, intra, daily
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "cache_date": stamp, "signal_config": SIGNALS,
        "source_sha256_before": source_before,
        "test_start_inclusive": str(start), "test_end_exclusive": str(end),
        "method": "Fixed preexisting rules on previously unexamined post-September-3 prices; "
                  "flat start, one terminal liquidation, no selection or parameter search",
        "python_version": sys.version,
        "pandas_version": pd.__version__, "numpy_version": np.__version__,
        "markets": {},
        "limitations": [
            "Short forward historical diagnostic; not a live prospective execution test.",
            "Present-day static universe introduces survivorship/selection bias.",
            "Yahoo OHLCV is not the broker's execution/quote feed.",
            "No historical earnings exclusions, actual bid/ask history, order queues or market impact.",
            "Current partial October 12 ET session excluded; exits forced at final completed bar.",
            "Current low-volume Alpaca taker reference is a conservative simulated commission; "
            "crypto trades are not routed to Alpaca and historical fee tiers are not reconstructed.",
            "Stock regulatory rates retain prior report assumptions for comparability.",
            "No search after examining this window; any later strategy changes need later fresh data.",
        ],
    }
    for asset, symbols in (("stock", STOCKS), ("crypto", CRYPTO)):
        frames, coverage = {}, {}
        for ticker in symbols:
            if ticker not in raw:
                continue
            _, intra, daily = raw[ticker]
            frame = build_signal_frame(ticker, asset, intra, daily)
            if frame is None:
                continue
            frames[ticker] = frame
            path = ROOT / "cache" / f"{ticker}_59d_{stamp}.pkl"
            coverage[ticker] = {
                "bars": len(frame.ts), "first_bar": str(frame.ts[0]),
                "last_bar": str(frame.ts[-1]), "daily_bars": len(daily),
                "cache_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        testing = slice_frames(frames, start=start, end=end)
        params = (BASELINE if asset == "stock" else
                  replace(BASELINE, starting_capital=1000.0, crypto_max_capital_pct=1))
        variants = (("existing_3R", params), ("previously_selected_1R", replace(params, take_profit_r_mult=1)))
        if asset == "crypto":
            variants = (("legacy_omitted_commission", params),
                        ("explicit_25bps_taker_commission", replace(params, crypto_taker_fee_pct=0.0025)))
        results = []
        for label, fixed in variants:
            result = simulate(testing, fixed)
            metrics = compute_metrics(result)
            row = {"name": label, "params": asdict(fixed), "metrics": metrics,
                   "busted": bool(result.busted),
                   "explicit_entry_fees": sum(t.entry_fee for t in result.trades),
                   "explicit_total_fees": sum(t.fees for t in result.trades)}
            results.append(row)
            print(f"{asset} {label}: {metrics['trades']} trades, "
                  f"return {metrics['return_pct']:+.2f}%, win {metrics['win_rate']:.2f}%, "
                  f"PF {metrics['profit_factor']:.2f}, DD {metrics['max_dd_pct']:.2f}%", flush=True)
        actual_ts = sorted({t for f in testing.values() for t in f.ts})
        report["markets"][asset] = {
            "requested_symbols": list(symbols), "missing_symbols": sorted(set(symbols) - set(frames)),
            "source_data_coverage": coverage, "test_symbols": len(testing),
            "test_first_bar": str(actual_ts[0]) if actual_ts else None,
            "test_last_bar": str(actual_ts[-1]) if actual_ts else None,
            "results": results,
        }
    report["source_sha256_after"] = source_hashes()
    report["source_files_unchanged_during_run"] = source_before == report["source_sha256_after"]
    path = ROOT / "reports" / "forward-diagnostic-20261012.json"
    path.write_text(json.dumps(json_safe(report), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Saved {path}", flush=True)


if __name__ == "__main__":
    main()
