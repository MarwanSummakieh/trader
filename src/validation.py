"""Expanding-window strategy selection; later bars never select earlier trades."""
from dataclasses import asdict, replace
from datetime import timedelta
import math

import numpy as np
import pandas as pd

from .backtest import SimResult, compute_metrics, simulate, slice_frames


def _policy_metrics(result):
    """Add descriptive Wilson intervals using wins after simulated trading costs.

    The 95% binomial interval assumes independent trades. Trades can be clustered
    by session, symbol and regime, so this is not a calibrated probability of
    future success or a correction for searching many strategies.
    """
    metrics = compute_metrics(result)
    count = len(result.trades)
    wins = sum(trade.pnl > 0 for trade in result.trades)
    if count:
        z = 1.959963984540054
        rate = wins / count
        denominator = 1 + z * z / count
        center = (rate + z * z / (2 * count)) / denominator
        radius = z * math.sqrt(rate * (1 - rate) / count + z * z / (4 * count * count)) / denominator
        lower, upper = max(0.0, center - radius), min(1.0, center + radius)
    else:
        lower, upper = 0.0, 1.0
    metrics.update(wins=int(wins), win_rate_ci95_low_pct=lower * 100,
                   win_rate_ci95_high_pct=upper * 100)
    return metrics


def walk_forward(frames, candidates, baseline, *, folds=3, min_trades=20,
                 max_drawdown_pct=10.0, objective="return", min_profit_factor=1.0,
                 min_win_rate=0.0, progress=None):
    """Use first half to train; test successive non-overlapping blocks thereafter.

    Pick the highest-ranked eligible train candidate. The return objective ranks
    by net return; win_rate ranks by the descriptive 95% Wilson lower bound.
    Both require sufficient trades, positive net PnL and acceptable drawdown,
    plus the requested profit-factor and observed-win-rate thresholds. Otherwise
    hold cash for the entire next block. Each decision is frozen before that
    block is inspected. This is a
    research comparison, never an automatic change to running bot settings.
    All paths liquidate at fold boundaries; costs are charged and cash compounds.
    """
    if (folds < 1 or min_trades < 1 or not math.isfinite(max_drawdown_pct)
            or not 0 < max_drawdown_pct < 100 or not candidates):
        raise ValueError("Require folds >= 1, min_trades >= 1, drawdown in (0,100), and candidates")
    if objective not in {"return", "win_rate"}:
        raise ValueError("objective must be 'return' or 'win_rate'")
    if not math.isfinite(min_profit_factor) or min_profit_factor < 1:
        raise ValueError("min_profit_factor must be finite and >= 1")
    if not math.isfinite(min_win_rate) or not 0 <= min_win_rate <= 100:
        raise ValueError("min_win_rate must be finite and in [0,100]")
    ranking = (["return_pct", "max_dd_pct"] if objective == "return" else
               ["win_rate_ci95_low_pct", "win_rate", "return_pct", "max_dd_pct"])
    dates = sorted({d for f in frames.values() for d in f.date})
    split = len(dates) // 2
    if split < 2 or len(dates) - split < folds:
        raise ValueError("Not enough dates for training and non-empty test folds")
    for candidate in candidates:
        if candidate.starting_capital != baseline.starting_capital:
            raise ValueError("Candidates must use the same starting capital")
    blocks = np.array_split(np.array(dates[split:], dtype=object), folds)
    names = ("selected", "baseline", "fixed_size")
    capital = {name: baseline.starting_capital for name in names}
    histories = {name: [] for name in names}
    trades = {name: [] for name in names}
    busted = {name: False for name in names}
    reports = []
    for number, block in enumerate(blocks, 1):
        start, end = block[0], block[-1] + timedelta(days=1)
        training = slice_frames(frames, end=start)
        ranked = []
        candidate_reports = []
        for index, params in enumerate(candidates):
            if progress:
                progress(f"Fold {number}/{folds}: train candidate {index + 1}/{len(candidates)}")
            result = simulate(training, params)
            metrics = _policy_metrics(result)
            rejected = []
            if result.busted:
                rejected.append("account_busted")
            if not all(math.isfinite(metrics[key]) for key in
                       ("total_pnl", "return_pct", "max_dd_pct", "win_rate")):
                rejected.append("invalid_metrics")
            if metrics["trades"] < min_trades:
                rejected.append("insufficient_trades")
            if not metrics["total_pnl"] > 0:
                rejected.append("nonpositive_net_pnl")
            if not metrics["max_dd_pct"] >= -max_drawdown_pct:
                rejected.append("max_drawdown_exceeded")
            if not metrics["profit_factor"] >= min_profit_factor:
                rejected.append("profit_factor_below_minimum")
            if not metrics["win_rate"] >= min_win_rate:
                rejected.append("win_rate_below_minimum")
            candidate_reports.append({"candidate_index": index, "params": asdict(params),
                                      "metrics": metrics, "eligible": not rejected,
                                      "rejection_reasons": rejected, "rank": None})
            if not rejected:
                ranked.append((index, params, metrics))
        ranked.sort(key=lambda item: tuple(item[2][key] for key in ranking), reverse=True)
        for rank, (index, _, _) in enumerate(ranked, 1):
            candidate_reports[index]["rank"] = rank
        _, selected, train_metrics = ranked[0] if ranked else (None, None, None)
        # Do not touch the test slice until selection is final.
        testing = slice_frames(frames, start=start, end=end)
        fold = {"fold": number, "train_start": str(dates[0]), "train_end_exclusive": str(start),
                "test_start": str(start), "test_end_exclusive": str(end),
                "eligible_candidates": len(ranked),
                "candidate_train_results": candidate_reports,
                "selected_params": asdict(selected) if selected else None,
                "selected_train_metrics": train_metrics}
        paths = {"selected": selected, "baseline": baseline,
                 "fixed_size": replace(baseline, risk_per_trade_pct=0.0,
                                       max_portfolio_risk_pct=0.0)}
        for name, params in paths.items():
            run_params = replace(params or baseline, starting_capital=max(capital[name], 1e-9))
            if params is None or busted[name]:
                ts = sorted({t for f in testing.values() for t in f.ts})
                result = SimResult(run_params, [], pd.Series(capital[name], index=pd.DatetimeIndex(ts)))
            else:
                result = simulate(testing, run_params)
            fold[name] = _policy_metrics(result)
            if len(result.equity):
                capital[name] = float(result.equity.iloc[-1])
            histories[name].append(result.equity)
            trades[name].extend(result.trades)
            busted[name] |= result.busted
        reports.append(fold)
    totals = {name: _policy_metrics(SimResult(baseline, trades[name], pd.concat(histories[name]), busted[name]))
              for name in names}
    return {"method": "expanding train / next-block test; flat at fold boundaries",
            "candidate_count": len(candidates), "min_train_trades": min_trades,
            "objective": objective,
            "ranking": {"metrics_descending": ranking, "final_tie_break": "candidate_input_order"},
            "selection_constraints": {"min_train_trades": min_trades, "net_pnl_strictly_positive": True,
                                      "max_train_drawdown_pct": max_drawdown_pct,
                                      "min_train_profit_factor": min_profit_factor,
                                      "min_train_win_rate_pct": min_win_rate,
                                      "account_must_not_be_busted": True,
                                      "finite_pnl_return_drawdown_win_rate_required": True},
            "win_rate_interval": {"method": "Wilson score", "confidence_level": 0.95,
                                  "unit": "percent", "win_definition": "net trade PnL > 0",
                                  "breakeven_is_win": False,
                                  "independence_assumed": True},
            "baseline_params": asdict(baseline),
            "candidate_params": [asdict(params) for params in candidates],
            "max_train_drawdown_pct": max_drawdown_pct,
            "folds": reports, "out_of_sample": totals,
            "notes": ["Selection ranks training candidates by " + ", then ".join(ranking) +
                      " (descending), subject to the exact stated selection constraints.",
                      "Win-rate intervals are descriptive per-trade binomial intervals assuming independence; "
                      "correlated trades and strategy search can overstate confidence. They do not predict future win rates.",
                      "A cash fold means insufficient positive training evidence, not a proven edge.",
                      "fixed_size uses the same corrected simulator with both risk caps disabled.",
                      "Static present-day universe; survivorship bias is not eliminated.",
                      "Historical earnings exclusions are not replayed from OHLCV caches.",
                      "Slippage and configured crypto commissions are modeled; actual venue fee settlement, "
                      "historical fee tiers, funding and market impact are not.",
                      "Short, previously researched histories do not prove future profitability."]}


def json_safe(value):
    """Portable JSON: preserve explicit infinity labels instead of invalid NaN tokens."""
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return "infinity" if value == math.inf else None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value
