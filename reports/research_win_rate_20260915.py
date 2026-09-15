"""LEGACY intraday-only research, not the deployed overnight/swing policy.

Pins EOD liquidation, swing disabled, and the original 1.0 ATR gate.
Never imports a broker or ledger.
"""
from dataclasses import asdict, replace
from datetime import time
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import config
# This experiment predates discovery of the deployed overnight/swing policy.
# Preserve the original signal geometry even after newer defaults are loaded.
config.ATR_GATE_MULT = 1.0
config.STOP_LOSS_PCT = 0.02
from src.backtest import SimParams, build_signal_frame, compute_metrics, simulate, slice_frames
from src.universe import STOCKS
from src.validation import json_safe


def wilson(metrics):
    n = metrics['trades']
    if not n:
        return 0.0
    p = metrics['win_rate'] / 100
    z = 1.96
    return 100 * (p + z*z/(2*n) - z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1+z*z/n)


def run(frame, params):
    result = simulate(frame, params)
    metrics = compute_metrics(result)
    metrics['win_rate_wilson_lower_95_pct'] = wilson(metrics)
    metrics['busted'] = result.busted
    return metrics


def main():
    stamp = sys.argv[1] if len(sys.argv) > 1 else '20260903'
    frames = {}
    for ticker in STOCKS:
        path = ROOT / 'cache' / f'{ticker}_59d_{stamp}.pkl'
        if path.exists():
            intra, daily = pd.read_pickle(path)
            frame = build_signal_frame(ticker, 'stock', intra, daily)
            if frame is not None:
                frames[ticker] = frame
    dates = sorted({d for f in frames.values() for d in f.date})
    cutoff = dates[len(dates) // 2]
    training = slice_frames(frames, end=cutoff)
    baseline = SimParams(eod_close_stocks=True, swing_enabled=False)
    candidates = [replace(baseline, require_atr_stop=gate, take_profit_r_mult=tp)
                  for gate in (True, False) for tp in (0.5, 1.0, 1.5, 2.0, 3.0)]
    rows = []
    for index, params in enumerate(candidates):
        metrics = run(training, params)
        eligible = (metrics['trades'] >= 20 and metrics['total_pnl'] > 0
                    and metrics['avg_r'] > 0 and metrics['profit_factor'] > 1
                    and metrics['max_dd_pct'] >= -10 and not metrics['busted'])
        rows.append({'candidate': index, 'params': asdict(params), 'train': metrics,
                     'eligible_from_training': bool(eligible)})
        print(f'Train {index + 1}/{len(candidates)} ATR={params.require_atr_stop} TP={params.take_profit_r_mult}: '
              f"{metrics['trades']} trades, WR={metrics['win_rate']:.2f}%, return={metrics['return_pct']:.2f}%, "
              f"PF={metrics['profit_factor']:.2f}, DD={metrics['max_dd_pct']:.2f}% eligible={eligible}", flush=True)
    ranked = sorted((r for r in rows if r['eligible_from_training']),
                    key=lambda r: (r['train']['win_rate_wilson_lower_95_pct'],
                                   r['train']['return_pct'], r['train']['max_dd_pct']), reverse=True)
    selected = ranked[0]['candidate'] if ranked else None
    print(f'Training-frozen selected candidate: {selected}', flush=True)
    testing = slice_frames(frames, start=cutoff)
    for row, params in zip(rows, candidates):
        metrics = run(testing, params)
        row['holdout'] = metrics
        print(f"Holdout {row['candidate'] + 1}/{len(candidates)} ATR={params.require_atr_stop} TP={params.take_profit_r_mult}: "
              f"{metrics['trades']} trades, WR={metrics['win_rate']:.2f}%, return={metrics['return_pct']:.2f}%, "
              f"PF={metrics['profit_factor']:.2f}, DD={metrics['max_dd_pct']:.2f}%", flush=True)
    gate_counts = {}
    for label, subset in [('train', training), ('holdout', testing)]:
        totals = {k: 0 for k in ['usable_bars', 'before_noon', 'ema_aligned', 'adx_over_30', 'rsi_55_70', 'daily_uptrend', 'atr_binding']}
        for f in subset.values():
            mask = f.score >= 0
            totals['usable_bars'] += int(mask.sum())
            for key, condition in [('before_noon', np.array([t.time() < time(12) for t in f.ts])),
                                   ('ema_aligned', f.ema_aligned), ('adx_over_30', f.adx > 30),
                                   ('rsi_55_70', (f.rsi >= 55) & (f.rsi < 70)),
                                   ('daily_uptrend', f.regime_ok), ('atr_binding', f.atr_ok)]:
                mask &= condition
                totals[key] += int(mask.sum())
        gate_counts[label] = totals
    report = {'scope': 'LEGACY intraday momentum only: EOD liquidation enabled, swing disabled, ATR gate multiplier 1.0. Does not represent the deployed overnight/swing policy.',
              'method': 'First half of dates trains; all choices frozen before second-half holdout; each split starts flat.',
              'cache_date': stamp, 'first_bar': str(min(f.ts[0] for f in frames.values())),
              'last_bar': str(max(f.ts[-1] for f in frames.values())), 'train_end_exclusive': str(cutoff),
              'symbols': sorted(frames), 'missing_symbols': sorted(set(STOCKS) - set(frames)),
              'fixed_stop_floor_pct': config.STOP_LOSS_PCT,
              'atr_gate_multiplier': 1.0,
              'selection': 'Highest 95% Wilson lower bound of net win rate among train candidates with >=20 trades, positive net PnL and avg R, PF>1, drawdown >=-10%; otherwise cash.',
              'selected_candidate': selected, 'rows': rows, 'sequential_gate_signal_bar_counts': gate_counts,
              'notes': ['Diagnostic comparison of a preregistered 10-member grid; no production setting is changed.',
                        'Current corrected next-open simulator with configured slippage, sell fees, risk caps and terminal costs.',
                        'Holdout reports for all candidates are diagnostic; holdout results never select a candidate.',
                        'Historical data were researched before; the chronological holdout is not pristine independent validation.',
                        'Static stock universe and no historical earnings exclusions; no assertion of future profitability.',
                        'Wilson bounds summarize binomial sampling only; correlated trades and multiple testing weaken inference.']}
    path = ROOT / 'reports' / f'research-win-rate-grid-{stamp}-20260915.json'
    path.write_text(json.dumps(json_safe(report), indent=2, allow_nan=False), encoding='utf-8')
    print(f'Report written: {path}', flush=True)


if __name__ == '__main__':
    main()
