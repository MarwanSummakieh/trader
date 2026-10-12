"""Frozen four-candidate monthly ETF rotation diagnostic, no broker access.

Run: .venv/Scripts/python.exe reports/research_daily_rotation_20261012.py
The ignored dated CSV cache is reused exactly; delete it only to fetch new data.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import yfinance as yf

from src.daily_research import RotationSpec, simulate_daily_rotation
from src.strategies import monthly_rotation_targets

# Frozen before acquisition. No ETF added or removed based on results.
UNIVERSE = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC")
CANDIDATES = tuple(RotationSpec(months, top_n) for months in (6, 12) for top_n in (1, 3))
SEGMENTS = {"training": ("2016-01-01", "2021-12-31"),
            "validation": ("2022-01-01", "2023-12-31"),
            "test": ("2024-01-01", "2026-10-09")}
CACHE = ROOT / "cache" / "daily_rotation_20261012"
FETCH_START, FETCH_END_EXCLUSIVE = "2014-01-01", "2026-10-10"
SOURCES = [
    {"title": "Time Series Momentum — Moskowitz, Ooi, Pedersen (2012)",
     "url": "https://spinup-000d1a-wp-offload-media.s3.amazonaws.com/faculty/wp-content/uploads/sites/3/2019/09/TimeSeriesMomentum.pdf",
     "use": "Past-return persistence across assets motivates a trend hypothesis; futures-paper returns are not ETF return forecasts."},
    {"title": "Gary Antonacci original research papers",
     "url": "https://www.optimalmomentum.com/research-papers/",
     "use": "Relative momentum ranks assets; absolute momentum controls eligibility. This experiment is a distinct implementation, not a replication of GEM."},
    {"title": "Yahoo Finance historical data (SPY example)",
     "url": "https://finance.yahoo.com/quote/SPY/history/",
     "use": "Split/dividend-adjusted daily OHLC, obtained through yfinance; indicative vendor data, not broker execution records."},
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def acquire(ticker):
    path = CACHE / f"{ticker}.csv"
    if not path.exists():
        frame = yf.download(ticker, start=FETCH_START, end=FETCH_END_EXCLUSIVE,
                            interval="1d", auto_adjust=True, progress=False,
                            multi_level_index=False, threads=False)
        if frame.empty:
            raise RuntimeError(f"No data returned for frozen symbol {ticker}")
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.droplevel(1)
        frame.index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
        frame = frame[["Open", "High", "Low", "Close", "Volume"]]
        frame.to_csv(path, float_format="%.12g", index_label="Date")
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
        raise ValueError(f"Invalid dates: {ticker}")
    if (frame.index < pd.Timestamp(FETCH_START)).any() or (frame.index >= pd.Timestamp(FETCH_END_EXCLUSIVE)).any():
        raise ValueError(f"Out-of-range cached prices: {ticker}")
    if not np.isfinite(frame.to_numpy()).all() or (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError(f"Invalid prices: {ticker}")
    if not (frame["Low"] <= frame[["Open", "Close"]].min(axis=1) + 1e-8).all():
        raise ValueError(f"Low inconsistent: {ticker}")
    if not (frame["High"] >= frame[["Open", "Close"]].max(axis=1) - 1e-8).all():
        raise ValueError(f"High inconsistent: {ticker}")
    return ticker, frame, {"path": str(path.relative_to(ROOT)), "sha256": sha(path),
                           "rows": len(frame), "first": str(frame.index[0].date()),
                           "last": str(frame.index[-1].date())}


def table(rows, title):
    out = [f"\n## {title}\n", "| Strategy | Net return | CAGR | Max drawdown | Exposure | Costs |",
           "|---|---:|---:|---:|---:|---:|"]
    for name, row in rows.items():
        m = row["metrics"]
        out.append(f"| {name} | {m['return_pct']:+.2f}% | {m['cagr_pct']:.2f}% | "
                   f"{m['max_drawdown_pct']:.2f}% | {m['mean_exposure_pct']:.1f}% | ${m['total_cost']:.2f} |")
    return out


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    frozen = {"universe": UNIVERSE, "candidates": [asdict(spec) for spec in CANDIDATES],
              "segments": SEGMENTS, "download_start": FETCH_START,
              "download_end_exclusive": FETCH_END_EXCLUSIVE,
              "selection": "Highest training net return; validation gate beats SPY AND cash net return. Test never selects or retunes.",
              "per_side_costs_bps": [10, 25, 50],
              "position_caps": [1.0, 0.15], "leverage": 1,
              "frozen_at_utc": datetime.now(timezone.utc).isoformat()}
    # Preserving the first manifest records the rules before price acquisition.
    plan_path = CACHE / "frozen-plan.json"
    if not plan_path.exists():
        plan_path.write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=3) as pool:
        fetched = list(pool.map(acquire, UNIVERSE))
    frames = {ticker: frame for ticker, frame, metadata in fetched}
    # Never silently drop a symbol/session to make performance look cleaner.
    calendar = frames[UNIVERSE[0]].index
    for ticker, frame in frames.items():
        if not frame.index.equals(calendar):
            raise ValueError(f"Incomplete shared calendar for {ticker}; inspect before proceeding")
    opens = pd.DataFrame({ticker: frames[ticker]["Open"] for ticker in UNIVERSE})
    closes = pd.DataFrame({ticker: frames[ticker]["Close"] for ticker in UNIVERSE})
    coverage = {ticker: metadata for ticker, frame, metadata in fetched}
    source_paths = (Path(__file__), ROOT / "src/daily_research.py", ROOT / "src/strategies.py")
    before = {str(path.relative_to(ROOT)): sha(path) for path in source_paths}
    results = {}
    selected = None
    for phase, (start, end) in SEGMENTS.items():
        rows = {}
        for spec in CANDIDATES:
            rows[spec.name] = simulate_daily_rotation(opens, closes, start=start, end=end, spec=spec)
        for ticker in ("SPY", "QQQ"):
            rows[f"buy_hold_{ticker}"] = simulate_daily_rotation(
                opens, closes, start=start, end=end, fixed_weights={ticker: 1.0})
            rows[f"buy_hold_{ticker}_cap15pct"] = simulate_daily_rotation(
                opens, closes, start=start, end=end, spec=RotationSpec(max_position_weight=.15),
                fixed_weights={ticker: 1.0})
        for cap in (1.0, .15):
            rows[f"buy_hold_equal_weight_ETFs_cap{cap:g}"] = simulate_daily_rotation(
                opens, closes, start=start, end=end, spec=RotationSpec(max_position_weight=cap),
                fixed_weights={ticker: 1 / len(UNIVERSE) for ticker in UNIVERSE})
        rows["cash_0pct_interest"] = simulate_daily_rotation(
            opens, closes, start=start, end=end, fixed_weights={})
        results[phase] = rows
        if phase == "training":
            selected = max(CANDIDATES, key=lambda spec: rows[spec.name]["metrics"]["return_pct"])
            # Rule was frozen before downloads; serialize its selection before
            # later-phase computation on every run. The first diagnostic already
            # inspected these historical phases; reruns are never new holdouts.
            selection = {"selected": asdict(selected), "name": selected.name,
                         "rule": frozen["selection"],
                         "created_at_utc": datetime.now(timezone.utc).isoformat(),
                         "historical_data_already_inspected": True}
            (CACHE / "training-selection.json").write_text(json.dumps(selection, indent=2) + "\n", encoding="utf-8")
        print(phase, [(name, round(row['metrics']['return_pct'], 2),
                       round(row['metrics']['max_drawdown_pct'], 2)) for name, row in rows.items()], flush=True)
    winner_validation = results["validation"][selected.name]["metrics"]
    validation_passed = winner_validation["return_pct"] > max(
        results["validation"]["buy_hold_SPY"]["metrics"]["return_pct"], 0)
    beats_qqq_validation = winner_validation["return_pct"] > results["validation"]["buy_hold_QQQ"]["metrics"]["return_pct"]
    stress = {}
    for cap in (1.0, 0.15):
        for bps in (10, 25, 50):
            name = f"selected_cap{cap:g}_{bps}bps"
            spec = RotationSpec(selected.lookback_months, selected.top_n, cap)
            stress[name] = {phase: simulate_daily_rotation(
                opens, closes, start=start, end=end, spec=spec, cost_rate=bps / 10000)
                for phase, (start, end) in SEGMENTS.items()}
    latest = monthly_rotation_targets(closes, as_of=pd.Timestamp("2026-10-12"),
                                      lookback_months=selected.lookback_months, top_n=selected.top_n)
    report = {"created_at_utc": datetime.now(timezone.utc).isoformat(), "frozen_plan": json.loads(plan_path.read_text()),
              "cache_coverage": coverage, "source_sha256_before": before,
              "source_sha256_after": {str(path.relative_to(ROOT)): sha(path) for path in source_paths},
              "versions": {"python": platform.python_version(), "pandas": pd.__version__,
                           "numpy": np.__version__, "yfinance": yf.__version__},
              "sources": SOURCES, "results": results, "selected_on_training": asdict(selected),
              "validation_passed": validation_passed, "cost_and_existing_position_cap_stress": stress,
              "validation_beats_QQQ": beats_qqq_validation,
              "training_selection_sha256": sha(CACHE / "training-selection.json"),
              "promotion_recommended": False,
              "selection_chronology": "Four candidates and highest-training-return rule frozen before acquisition. First diagnostic computed and printed all historical phases before writing selection; no rules were changed. Reruns explicitly serialize selection before later phases. These historical periods are now inspected/reused, not a fresh holdout.",
              "benchmark_chronology": "SPY, QQQ and cash were frozen initially. Equal-weight and 15% capped passive benchmarks were requested after first results; they are diagnostics, not selection tuning.",
              "latest_hypothetical_decision": {"signal_date": str(latest.signal_date),
                                                "target_weights": latest.target_weights,
                                                "momentum": latest.momentum, "ready": latest.ready},
              "limitations": [
                  "Historical diagnostic, not independent prospective validation. Recent history has been inspected elsewhere in this project.",
                  "Fixed surviving ETF universe excludes delisted funds and changing opportunity sets. Selection and publication biases remain.",
                  "Yahoo adjusted OHLC provide synthetic total-return units with fractional sizing; actual dividends, share rounding and broker settlement are not reconstructed.",
                  "Zero-interest cash is conservative against cash-interest strategies and may favor risky assets when ranking by return; cash yield/tax/FX excluded.",
                  "Monthly signal at prior completed close, next-session adjusted open; terminal close liquidation has costs. Overnight gaps remain.",
                  "10 bps per side bundles spread, slippage and fees; 25/50 bps stress. No queue, impact, borrow, tax, currency or fee-schedule reconstruction.",
                  "Full-investment diagnostic allows 100% in one ETF. Existing 15% per-position cap is separately tested and greatly reduces exposure. Caps apply at rebalances; weights drift between rebalances. Passive benchmark caps apply at initial purchase only.",
                  "Existing stop-loss and portfolio-risk limits are not replayed; capped results are not exact live-bot performance estimates.",
                  "Each segment independently starts flat and ends liquidated, with prior-period signal warmup. Curves are not one uninterrupted account.",
                  "Simple positive-total-return absolute gate differs from excess-return-over-T-bills definitions and from the published GEM strategy.",
                  "No statistical significance or future profitability claim; all four candidate test results are disclosed without retuning."]}
    report["source_files_unchanged_during_run"] = report["source_sha256_before"] == report["source_sha256_after"]
    out = ROOT / "reports/daily-rotation-20261012.json"
    out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    winner_test = results["test"][selected.name]["metrics"]
    lines = ["# Monthly ETF rotation diagnostic — October 12, 2026\n",
             f"Training selected **{selected.name}** from four frozen candidates. The predefined validation gate "
             f"**{'passed' if validation_passed else 'failed'}**: selected strategy must beat both SPY buy-and-hold and zero-interest cash "
             "on net return in 2022–2023. No rule was changed after inspecting validation or test prices.\n",
             f"The selected strategy **{'beat' if beats_qqq_validation else 'did not beat'} QQQ** on validation net return. "
             "It also trailed both SPY and QQQ during training and the 2024–2026 diagnostic. "
             "The user's highest-net-return objective therefore does not justify promoting this rotation strategy. "
             "Lower historical drawdown is a tradeoff, not evidence of a superior return opportunity.\n",
             f"Its 2024–October 9, 2026 historical test returned **{winner_test['return_pct']:+.2f}%**, "
             f"CAGR **{winner_test['cagr_pct']:.2f}%**, maximum daily-close drawdown **{winner_test['max_drawdown_pct']:.2f}%**. "
             "These are simulated results, with 10 bps modeled cost on each transaction side.\n",
             "The nine-symbol universe was frozen before downloading: SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC. "
             "Rank trailing 6 or 12 completed calendar-month adjusted returns; select top 1 or 3 with strictly positive return. "
             "Each top-three slot receives one third; failed slots remain cash. Last-session close signals fill at the following session open. "
             "Every segment starts flat with historical signal warmup and pays for terminal liquidation. Fractional adjusted units and zero-interest cash are used.\n",
             "The full-exposure hypothesis allows 100% in one ETF, exceeding the bot's existing 15% position limit. "
             "The separate 15%-cap sensitivity is the relevant comparison for preserved position limits, and still does not reconstruct the bot's stop-loss rules.\n"]
    for phase in SEGMENTS:
        lines.extend(table(results[phase], phase.capitalize()))
    stress_rows = {name: phases["test"] for name, phases in stress.items()}
    lines.extend(table(stress_rows, "Selected strategy: test cost and position-cap sensitivity"))
    lines.extend(["\n## Research basis\n"] + [f"- [{source['title']}]({source['url']}): {source['use']}" for source in SOURCES])
    lines.extend(["\n## Limits and reproducibility\n"] + [f"- {item}" for item in report["limitations"]])
    lines.extend([f"\n{report['selection_chronology']}\n", f"{report['benchmark_chronology']}\n"])
    lines.extend(["\nRe-run `.venv/Scripts/python.exe reports/research_daily_rotation_20261012.py`. "
                  "Ignored dated cache CSVs and their SHA-256 hashes are recorded in the JSON alongside source hashes, "
                  "full daily curves, rebalance records and package versions. No broker orders or runtime database changes occur.\n"])
    (ROOT / "reports/daily-rotation-20261012.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Selected {selected.name}; validation_passed={validation_passed}; saved {out}", flush=True)


if __name__ == "__main__":
    main()
