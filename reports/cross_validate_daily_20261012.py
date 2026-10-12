"""Expanding yearly, train-only strategy selection over immutable dated caches.

Offline only. Run with the repo Python; no broker or trading ledger is imported.
Historical annual folds are reused diagnostics, never a fresh prospective claim.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from src.daily_research import RotationSpec, simulate_daily_rotation
from src.daily_validation import expanding_year_folds, select_training_winner, stitch_disjoint_curves
from src.strategies import ROTATION_UNIVERSE

STAMP = "20261012"
FOLDS = expanding_year_folds()
COSTS_BPS = (10, 25, 50)
CAPS = (1.0, .15)
CANDIDATES = tuple(RotationSpec(months, top_n) for months in (6, 12) for top_n in (1, 3))
FROZEN_PRIMARY = "rotation_6m_top3"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_rotation():
    cache = ROOT / "cache" / f"daily_rotation_{STAMP}"
    original = json.loads((ROOT / "reports" / f"daily-rotation-{STAMP}.json").read_text())
    frames, hashes = {}, {}
    for ticker in ROTATION_UNIVERSE:
        path = cache / f"{ticker}.csv"
        hashes[ticker] = sha(path)
        if hashes[ticker] != original["cache_coverage"][ticker]["sha256"]:
            raise RuntimeError(f"Original rotation cache changed: {ticker}")
        frame = pd.read_csv(path, index_col="Date", parse_dates=True)
        if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
            raise RuntimeError(f"Bad rotation calendar: {ticker}")
        if frames and not frame.index.equals(next(iter(frames.values())).index):
            raise RuntimeError(f"Incomplete rotation calendar: {ticker}")
        frames[ticker] = frame
    return (pd.DataFrame({t:f.Open for t,f in frames.items()}),
            pd.DataFrame({t:f.Close for t,f in frames.items()}), hashes)


def summarize_folds(folds, rule_names, benchmark_names):
    """Stitch every disclosed candidate and the separately train-selected path."""
    result = {}
    for bps in COSTS_BPS:
        key = str(bps)
        result[key] = {}
        for name in tuple(rule_names) + tuple(benchmark_names) + ("train_selected_walk_forward",):
            segments = [fold["test"][key][fold["selected_on_train"] if name == "train_selected_walk_forward" else name]
                        for fold in folds]
            row = stitch_disjoint_curves(segments)
            row["metrics"]["folds_beating_SPY"] = sum(
                segment["metrics"]["return_pct"] > fold["test"][key]["buy_hold_SPY"]["metrics"]["return_pct"]
                for segment,fold in zip(segments,folds))
            row["metrics"]["folds_beating_QQQ"] = sum(
                segment["metrics"]["return_pct"] > fold["test"][key]["buy_hold_QQQ"]["metrics"]["return_pct"]
                for segment,fold in zip(segments,folds))
            result[key][name] = row
    return result


def rotation_cv(opens, closes):
    output = {}
    names = tuple(spec.name for spec in CANDIDATES)
    for cap in CAPS:
        specs = {spec.name: RotationSpec(spec.lookback_months,spec.top_n,cap) for spec in CANDIDATES}
        folds = []
        for fold in FOLDS:
            # Select and record *before* evaluating any prices in the test year.
            train = {name:simulate_daily_rotation(opens,closes,start=fold.train_start,end=fold.train_end,
                                                  spec=spec,cost_rate=.001)["metrics"]
                     for name,spec in specs.items()}
            selected = select_training_winner(train)
            record = {"fold":fold.as_dict(),"training_10bps":train,"selected_on_train":selected,
                      "selection_recorded_before_test":True,"test":{}}
            for bps in COSTS_BPS:
                rows = {name:simulate_daily_rotation(opens,closes,start=fold.test_start,end=fold.test_end,
                                                     spec=spec,cost_rate=bps/10000)
                        for name,spec in specs.items()}
                for ticker in ("SPY","QQQ"):
                    rows[f"buy_hold_{ticker}"] = simulate_daily_rotation(
                        opens,closes,start=fold.test_start,end=fold.test_end,
                        spec=RotationSpec(max_position_weight=cap),cost_rate=bps/10000,
                        fixed_weights={ticker:1})
                rows["cash"] = simulate_daily_rotation(
                    opens,closes,start=fold.test_start,end=fold.test_end,
                    cost_rate=bps/10000,fixed_weights={})
                record["test"][str(bps)] = rows
            folds.append(record)
            print(f"ETF cap={cap:g} test={fold.test_start[:4]} train-selected={selected}",flush=True)
        latest_train = {name:simulate_daily_rotation(opens,closes,start="2016-01-01",end="2026-10-09",
                                                    spec=spec,cost_rate=.001)["metrics"]
                        for name,spec in specs.items()}
        output[str(cap)] = {"folds":folds,"selection_counts":dict(Counter(f["selected_on_train"] for f in folds)),
                            "stitched":summarize_folds(folds,names,("buy_hold_SPY","buy_hold_QQQ","cash")),
                            "latest_expanding_train":latest_train,
                            "latest_expanding_train_winner":select_training_winner(latest_train),
                            "latest_winner_is_retrospective":True}
    return output


def load_stock_adapter():
    path = ROOT / "reports" / f"research_daily_stocks_{STAMP}.py"
    spec = importlib.util.spec_from_file_location("frozen_stock_research_cv",path)
    stock = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = stock
    spec.loader.exec_module(stock)
    original_metrics = stock.metrics

    def capture_curve(curve,trades,first,last,initial=10000.0,exposure=None):
        metrics = original_metrics(curve,trades,first,last,initial=initial,exposure=exposure)
        dates = frames["SPY"].loc[first:last].index
        if len(dates) != len(curve):
            raise AssertionError("Stock daily curve/date mismatch")
        metrics["_curve"] = [{"date":day.date().isoformat(),"equity":float(value)}
                             for day,value in zip(dates,curve)]
        metrics["starting_equity"] = initial
        metrics["ending_equity"] = metrics["end_equity"]
        return metrics

    frames,manifest = stock.load_data()
    stock.metrics = capture_curve
    return stock,frames,manifest


def stock_cv(opens,closes):
    stock,frames,manifest = load_stock_adapter()

    def simulate(rule,start,end,bps):
        metrics = stock.simulate(frames,rule,start,end,slippage=bps/10000)
        curve = metrics.pop("_curve")
        return {"metrics":metrics,"equity_curve":curve}

    names = tuple(rule.name for rule in stock.RULES)
    folds = []
    for fold in FOLDS:
        train = {rule.name:simulate(rule,fold.train_start,fold.train_end,10)["metrics"] for rule in stock.RULES}
        selected = select_training_winner(train)
        record = {"fold":fold.as_dict(),"training_10bps":train,"selected_on_train":selected,
                  "selection_recorded_before_test":True,"test":{}}
        for bps in COSTS_BPS:
            rows = {rule.name:simulate(rule,fold.test_start,fold.test_end,bps) for rule in stock.RULES}
            for ticker in ("SPY","QQQ"):
                rows[f"buy_hold_{ticker}"] = simulate_daily_rotation(
                    opens,closes,start=fold.test_start,end=fold.test_end,
                    cost_rate=bps/10000,fixed_weights={ticker:1})
            rows["cash"] = simulate_daily_rotation(opens,closes,start=fold.test_start,
                                                  end=fold.test_end,cost_rate=bps/10000,fixed_weights={})
            record["test"][str(bps)] = rows
        folds.append(record)
        print(f"Stocks test={fold.test_start[:4]} train-selected={selected}",flush=True)
    return {"rules":[asdict(rule) for rule in stock.RULES],"parameters":stock.PARAMS,"manifest":manifest,
            "folds":folds,"selection_counts":dict(Counter(f["selected_on_train"] for f in folds)),
            "stitched":summarize_folds(folds,names,("buy_hold_SPY","buy_hold_QQQ","cash")),
            "benchmark_note":"Full-allocation ETF cash-account benchmarks use 10/25/50bps bundled cost per side. Stock rules use same adverse-fill bps plus fixed sell regulatory fees and preserved risk budgets; exposures differ."}


def report_markdown(report):
    lines = ["# Daily strategy cross-validation — October 12, 2026\n",
             "Eight chronological folds train on expanding history beginning January 2016 and test the following year, "
             "2019–2026 (2026 ends October 9). Each fold's training winner is frozen before computing its test. "
             "All four ETF and six stock candidates are disclosed. The selector always uses 10 bps training costs; "
             "25/50 bps test stress does not reselect. These prices were already examined: this is retrospective stability testing, not untouched validation.\n",
             "Each annual account starts flat, fills from preceding completed signals, and pays terminal liquidation costs. "
             "The nonoverlapping test curves are compounded; positions do not carry between annual accounts. Cash earns zero.\n"]
    for cap, block in report["etf"].items():
        lines += [f"## ETF per-position cap {float(cap)*100:g}%\n",
                  f"Training selection counts: `{json.dumps(block['selection_counts'],sort_keys=True)}`.\n",
                  "| Rule / benchmark | Cost per side | Compounded net return | CAGR | Drawdown | Positive folds | Beats SPY / QQQ folds |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for bps, rows in block["stitched"].items():
            for name, row in rows.items():
                m = row["metrics"]
                lines.append(f"| {name} | {bps} bp | {m['return_pct']:+.2f}% | {m['cagr_pct']:.2f}% | "
                             f"{m['max_drawdown_pct']:.2f}% | {m['positive_folds']}/8 | {m['folds_beating_SPY']} / {m['folds_beating_QQQ']} |")
        lines += ["\n| Test year | Train-only selected rule | Selected return | SPY | QQQ |",
                  "|---|---|---:|---:|---:|"]
        for fold in block["folds"]:
            rows = fold["test"]["10"]
            lines.append(f"| {fold['fold']['test_start'][:4]} | {fold['selected_on_train']} | "
                         f"{rows[fold['selected_on_train']]['metrics']['return_pct']:+.2f}% | "
                         f"{rows['buy_hold_SPY']['metrics']['return_pct']:+.2f}% | {rows['buy_hold_QQQ']['metrics']['return_pct']:+.2f}% |")
    stocks = report["stocks"]
    lines += ["\n## Daily stock pullbacks\n",
              "Preserved 10% notional maximum, 0.5% initial trade-risk cap, 2.5% aggregate initial risk, eight slots, "
              "and risk-aware quantity reductions. Entry/exit next-open fills, gap stops, adverse-fill costs plus sell regulatory fees. "
              "Fractional adjusted units; no intraday momentum or earnings filter.\n",
              f"Training selection counts: `{json.dumps(stocks['selection_counts'],sort_keys=True)}`.\n",
              "| Rule / benchmark | Cost per side | Compounded net return | CAGR | Drawdown | Positive folds |",
              "|---|---:|---:|---:|---:|---:|"]
    for bps,rows in stocks["stitched"].items():
        for name,row in rows.items():
            m = row["metrics"]
            lines.append(f"| {name} | {bps} bp | {m['return_pct']:+.2f}% | {m['cagr_pct']:.2f}% | "
                         f"{m['max_drawdown_pct']:.2f}% | {m['positive_folds']}/8 |")
    lines += ["\n## Paper deployment interpretation\n",
              "A retrospective aggregate winner is not a newly validated strategy. Retain the previously frozen "
              "six-month/top-three ETF profile for the authorized paper experiment, with a $10,000 unlevered sleeve and at most one-third per ETF. "
              "This full-allocation paper profile increases the old 15% position limit; the 15% case remains a separate sensitivity. "
              "Whole-share limit fills and a cash buffer can leave slightly less invested than the fractional research model. "
              "A top-three capped portfolio invests at most 45% at rebalance; a single capped passive benchmark starts at 15%, so raw returns compare different exposure. "
              "These ETF simulations have no stop losses and do not replay the executable bot's initial-risk or trailing-stop rules. "
              "Activation of a modified stop-based runtime is a distinct prospective experiment.\n",
              "Cross-validation does not establish consistently superior highest-net-return performance against both broad equity benchmarks, "
              "nor statistical significance. Stock returns are sensitive to transaction friction. Future paper results must be tracked separately from these old prices.\n",
              "## Limits and reproducibility\n"]
    lines += [f"- {item}" for item in report["limitations"]]
    lines += ["\nRun `.venv/Scripts/python.exe reports/cross_validate_daily_20261012.py`; no downloads, orders or trading-ledger writes occur. "
              "The JSON records original data hashes, source hashes before/after, every training score, test curve, monthly rebalance and cost case.\n",
              "[Bailey et al., The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf) "
              "motivates disclosing trials and selection uncertainty; this annual walk-forward diagnostic does not calculate their CSCV probability. "
              "[Alpaca paper-trading documentation](https://docs.alpaca.markets/us/docs/paper-trading) describes simulation limitations.\n"]
    return "\n".join(lines)


def main():
    sources = [Path(__file__),ROOT/"src/daily_validation.py",ROOT/"src/daily_research.py",
               ROOT/"src/strategies.py",ROOT/"reports/research_daily_stocks_20261012.py"]
    before = {str(path.relative_to(ROOT)):sha(path) for path in sources}
    opens,closes,hashes = load_rotation()
    report = {"created_at_utc":datetime.now(timezone.utc).isoformat(),
              "protocol":{"training_start":"2016-01-01","folds":[fold.as_dict() for fold in FOLDS],
                          "selection":"Highest 10bps training net return, lexical name tie-break, before test simulation",
                          "etf_candidates":[asdict(spec) for spec in CANDIDATES],"etf_caps":CAPS,
                          "costs_per_side_bps":COSTS_BPS,"previously_frozen_primary":FROZEN_PRIMARY,
                          "data_already_inspected":True,"leverage":1,"starting_capital":10000},
              "rotation_cache_sha256":hashes,"source_sha256_before":before,
              "versions":{"python":platform.python_version(),"numpy":np.__version__,"pandas":pd.__version__},
              "etf":rotation_cv(opens,closes),"stocks":stock_cv(opens,closes),
              "limitations":[
                  "All history is already inspected/reused; annual chronological tests reduce temporal leakage but do not undo research-selection bias.",
                  "Train-selected policies are evaluated only after their training endpoint. All candidate test rows are diagnostics, never an excuse to select the retrospective best.",
                  "Fixed surviving stock and ETF universes omit delisted failures and earlier opportunity sets; stock survivorship bias is particularly severe.",
                  "Yahoo adjusted OHLC model synthetic total-return units; dividend cash, exact share rounding, settlement and date-specific fees are not reconstructed.",
                  "ETF cap applies at monthly rebalance; weights drift afterward. Passive cap applies at initial purchase. No ETF stops, take-profit or initial-risk budget replay.",
                  "Annual accounts liquidate at terminal close and start flat in January. Stitched compounding preserves those costs but is not one uninterrupted holdings account.",
                  "Daily-close drawdown omits intraday losses; gaps and live execution can exceed modeled risk. Cash earns zero; taxes, FX, borrowing, queues and impact excluded.",
                  "Eight yearly folds are few and correlated with macro regimes. No p-value, independent-significance claim, confidence bound or guarantee is reported.",
                  "Paper activation is authorized experimentation, not proof of returns. Alpaca paper trading does not fully reproduce real execution."
              ]}
    report["source_sha256_after"] = {str(path.relative_to(ROOT)):sha(path) for path in sources}
    report["source_files_unchanged_during_run"] = before == report["source_sha256_after"]
    if not report["source_files_unchanged_during_run"]:
        raise RuntimeError("Research source changed during run")
    path = ROOT / "reports" / f"daily-cross-validation-{STAMP}.json"
    def encode(value):
        if isinstance(value,np.generic):
            return value.item()
        raise TypeError(f"Cannot serialize {type(value).__name__}")
    path.write_text(json.dumps(report,indent=2,allow_nan=False,default=encode)+"\n",encoding="utf-8")
    path.with_suffix(".md").write_text(report_markdown(report),encoding="utf-8")
    print(f"Saved {path}",flush=True)


if __name__ == "__main__":
    main()
