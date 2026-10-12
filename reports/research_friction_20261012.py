"""Offline friction sensitivity on previously researched trusted September bars.

This is a diagnostic, not a new holdout or a strategy-selection procedure.
Imports no broker/ledger and never downloads prices or changes runtime settings.
"""
from dataclasses import asdict, replace
from datetime import datetime, time, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import config

# Freeze the already researched signal definition independently of local .env.
SIGNALS = {
    "STOP_LOSS_PCT": 0.02, "ATR_GATE_MULT": 0.7,
    "RSI_PERIOD": 14, "EMA_FAST": 9, "EMA_MID": 21, "EMA_SLOW": 50,
    "ATR_PERIOD": 14, "ADX_PERIOD": 14, "MACD_FAST": 12, "MACD_SLOW": 26,
    "MACD_SIGNAL_PERIOD": 9, "BB_PERIOD": 20, "BB_STD": 2.0,
    "VOLUME_LOOKBACK": 20, "MIN_PRICE": 5.0, "MIN_AVG_DAILY_VOLUME": 500000,
    "MAX_DATA_AGE_MINUTES": 15, "CRYPTO_BREAKOUT_BARS": 96,
    "MARKET_OPEN": time(9, 30), "MARKET_CLOSE": time(16),
    "EOD_CLOSE_TIME": time(15, 45),
}
for name, value in SIGNALS.items():
    setattr(config, name, value)

from src.backtest import SimParams, build_signal_frame, compute_metrics, simulate, slice_frames
from src.universe import CRYPTO, STOCKS
from src.validation import json_safe

BASELINE = SimParams(
    entry_rsi_min=55.0, entry_rsi_max=70.0, entry_adx_min=30.0,
    require_uptrend=True, require_atr_stop=True, stock_entry_cutoff=time(12),
    eod_close_stocks=False, swing_enabled=True, swing_rsi2_max=5.0,
    swing_stop_pct=0.1, swing_max_hold_days=10, swing_entry_bars=6,
    swing_position_size_pct=0.1, swing_exit_mode="eod",
    crypto_min_vol_ratio=1.2, crypto_require_btc_uptrend=True,
    take_profit_r_mult=3.0, trail_trigger_r=1.5, trail_distance_r=1.5,
    position_size_pct=0.15, max_positions=8, risk_per_trade_pct=0.005,
    max_portfolio_risk_pct=0.025, crypto_max_capital_pct=0.3,
    fee_slippage_pct=0.001, crypto_taker_fee_pct=0.0, sec_fee_rate=0.0000278,
    finra_taf_per_share=0.000166, finra_taf_cap=8.3,
    starting_capital=10000.0, max_hold_bars=None, leverage=1.0,
    margin_call_loss=0.9,
)


def source_hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("reports/research_friction_20261012.py", "src/backtest.py",
                         "src/analyzer.py", "src/indicators.py", "src/risk.py",
                         "src/fees.py", "src/validation.py", "src/universe.py")}


def main():
    stamp = "20260903"
    source_before = source_hashes()
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "cache_date": stamp,
        "purpose": "Friction sensitivity only; no optimization, promotion, or new holdout",
        "method": "Fixed historical rules; last half of ET dates; one terminal liquidation",
        "signal_config": SIGNALS,
        "baseline_params": asdict(BASELINE),
        "python_version": sys.version,
        "pandas_version": pd.__version__, "numpy_version": np.__version__,
        "source_sha256_before": source_before,
        "markets": {},
        "limitations": [
            "September 3 caches have already been inspected and used for strategy research.",
            "This is not an independent prospective validation and does not establish alpha.",
            "Per-side friction changes fill prices, stop geometry, sizing and subsequent trades.",
            "35 bps is an approximate adverse-fill proxy for 10 bps spread/slippage plus a "
            "25 bps taker fee; actual fees are not modeled as explicit broker cash/asset debits.",
            "Not a historical Alpaca fee reconstruction; current published fees inform the stress.",
            "Static survivorship-biased universe, missing historical earnings exclusions, "
            "partial final session, no market-impact/queue model, and correlated trades.",
            "Stock regulatory fees retain the old report assumptions for comparability; "
            "not a date-specific fee schedule.",
            "Crypto uses a separate $1000 instance with 100% crypto capital allowance.",
        ],
    }
    for asset, symbols, frictions in (
        ("stock", STOCKS, (0.001, 0.0025, 0.005)),
        ("crypto", CRYPTO, (0.001, 0.0025, 0.0035, 0.005)),
    ):
        frames, coverage = {}, {}
        for ticker in symbols:
            path = ROOT / "cache" / f"{ticker}_59d_{stamp}.pkl"
            if not path.exists():
                continue
            intra, daily = pd.read_pickle(path)
            frame = build_signal_frame(ticker, asset, intra, daily)
            if frame is None:
                continue
            frames[ticker] = frame
            coverage[ticker] = {
                "bars": len(frame.ts), "first_bar": str(frame.ts[0]),
                "last_bar": str(frame.ts[-1]), "daily_bars": len(daily),
                "cache_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        if not frames:
            raise RuntimeError(f"No trusted {asset} cache available")
        dates = sorted({date for frame in frames.values() for date in frame.date})
        cutoff = dates[len(dates) // 2]
        testing = slice_frames(frames, start=cutoff)
        params = (BASELINE if asset == "stock" else
                  replace(BASELINE, starting_capital=1000.0, crypto_max_capital_pct=1.0))
        targets = (3.0, 1.0) if asset == "stock" else (3.0,)
        rows = []
        for target in targets:
            for friction in frictions:
                fixed = replace(params, take_profit_r_mult=target, fee_slippage_pct=friction)
                result = simulate(testing, fixed)
                metrics = compute_metrics(result)
                rows.append({"target_r": target, "friction_bps_per_side": friction * 10000,
                             "params": asdict(fixed), "metrics": metrics,
                             "busted": bool(result.busted)})
                print(f"{asset} {target:g}R {friction * 10000:g}bps/side: "
                      f"{metrics['trades']} trades, return {metrics['return_pct']:+.2f}%, "
                      f"win {metrics['win_rate']:.2f}%, PF {metrics['profit_factor']:.2f}, "
                      f"DD {metrics['max_dd_pct']:.2f}%", flush=True)
        report["markets"][asset] = {
            "requested_symbols": list(symbols), "missing_symbols": sorted(set(symbols) - set(frames)),
            "data_coverage": coverage, "test_start": str(cutoff),
            "test_last_date_inclusive": str(dates[-1]), "results": rows,
        }
    report["source_sha256_after"] = source_hashes()
    report["source_files_unchanged_during_run"] = source_before == report["source_sha256_after"]
    path = ROOT / "reports" / "friction-sensitivity-20261012.json"
    path.write_text(json.dumps(json_safe(report), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Saved {path}", flush=True)


if __name__ == "__main__":
    main()
