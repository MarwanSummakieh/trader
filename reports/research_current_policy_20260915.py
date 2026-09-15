"""Offline comparison of the actual overnight momentum plus daily swing policy.

Requires the repaired simulator integrated on 2026-09-15. Uses trusted cached
prices only, imports no broker/ledger, and never modifies production settings.
"""
from dataclasses import asdict, replace
from datetime import time
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import config
# Explicit historical experiment settings: .env changes cannot silently retune
# the signals or sizing on a rerun. The JSON also records file/input hashes.
PINNED_SIGNAL_CONFIG = {
    'STOP_LOSS_PCT': 0.02, 'ATR_GATE_MULT': 0.7, 'REQUIRE_ATR_STOP': True,
    'RSI_PERIOD': 14, 'EMA_FAST': 9, 'EMA_MID': 21, 'EMA_SLOW': 50,
    'ATR_PERIOD': 14, 'ADX_PERIOD': 14, 'MACD_FAST': 12, 'MACD_SLOW': 26,
    'MACD_SIGNAL_PERIOD': 9, 'BB_PERIOD': 20, 'BB_STD': 2.0,
    'VOLUME_LOOKBACK': 20, 'MIN_PRICE': 5.0, 'MIN_AVG_DAILY_VOLUME': 500000,
    'MAX_DATA_AGE_MINUTES': 15, 'CRYPTO_BREAKOUT_BARS': 96,
    'EOD_CLOSE_TIME': time(15, 45),
}
for _name, _value in PINNED_SIGNAL_CONFIG.items():
    setattr(config, _name, _value)
from src.backtest import SimParams, build_signal_frame, compute_metrics, simulate, slice_frames
from src.universe import STOCKS
from src.validation import json_safe

PINNED_BASELINE = {
    'entry_rsi_min': 55.0, 'entry_rsi_max': 70.0, 'entry_adx_min': 30.0,
    'require_uptrend': True, 'require_atr_stop': True, 'stock_entry_cutoff': time(12),
    'eod_close_stocks': False, 'swing_enabled': True, 'swing_rsi2_max': 5.0,
    'swing_stop_pct': 0.1, 'swing_max_hold_days': 10, 'swing_entry_bars': 6,
    'swing_position_size_pct': 0.1, 'swing_exit_mode': 'eod',
    'crypto_min_vol_ratio': 1.2, 'crypto_require_btc_uptrend': True,
    'take_profit_r_mult': 3.0, 'trail_trigger_r': 1.5, 'trail_distance_r': 1.5,
    'position_size_pct': 0.15, 'max_positions': 8, 'risk_per_trade_pct': 0.005,
    'max_portfolio_risk_pct': 0.025, 'crypto_max_capital_pct': 0.3,
    'fee_slippage_pct': 0.001, 'sec_fee_rate': 0.0000278,
    'finra_taf_per_share': 0.000166, 'finra_taf_cap': 8.3,
    'starting_capital': 10000.0, 'max_hold_bars': None, 'leverage': 1.0,
    'margin_call_loss': 0.9,
}


def source_hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ('config.py', 'src/backtest.py', 'src/analyzer.py',
                         'src/indicators.py', 'src/risk.py', 'src/fees.py',
                         'src/universe.py', 'reports/research_current_policy_20260915.py')}


def wilson(metrics):
    n = metrics['trades']
    if not n:
        return 0.0
    p, z = metrics['win_rate'] / 100, 1.96
    return 100 * (p + z*z/(2*n) - z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1+z*z/n)


def run(frames, params):
    result = simulate(frames, params)
    metrics = compute_metrics(result)
    metrics['win_rate_wilson_lower_95_pct'] = wilson(metrics)
    metrics['busted'] = bool(result.busted)
    metrics['by_strategy'] = {}
    for strategy in sorted({t.strategy for t in result.trades}):
        trades = [t for t in result.trades if t.strategy == strategy]
        positive = [float(t.pnl) for t in trades if t.pnl > 0]
        negative = [float(t.pnl) for t in trades if t.pnl < 0]
        metrics['by_strategy'][strategy] = {
            'trades': len(trades), 'net_win_rate_pct': 100 * len(positive)/len(trades),
            'pnl': float(sum(t.pnl for t in trades)),
            'avg_r': float(np.mean([t.r_multiple for t in trades])),
            'profit_factor': sum(positive)/abs(sum(negative)) if negative else (math.inf if positive else 0),
            'terminal_exits': sum(t.reason == 'backtest_end' for t in trades),
        }
    return metrics


def show(label, row, metrics):
    print(f"{label} {row['name']}: {metrics['trades']} trades, WR={metrics['win_rate']:.2f}%, "
          f"return={metrics['return_pct']:.2f}%, PF={metrics['profit_factor']:.2f}, "
          f"DD={metrics['max_dd_pct']:.2f}%, avgR={metrics['avg_r']:.4f}", flush=True)


def acceptance(metrics):
    return bool(metrics['trades'] >= 50 and metrics['win_rate'] >= 55
                and metrics['total_pnl'] > 0 and metrics['avg_r'] > 0
                and metrics['profit_factor'] >= 1.2 and metrics['max_dd_pct'] >= -5
                and not metrics['busted'])


def main():
    stamp = sys.argv[1] if len(sys.argv) > 1 else '20260903'
    source_before = source_hashes()
    frames, coverage = {}, {}
    for ticker in STOCKS:
        path = ROOT / 'cache' / f'{ticker}_59d_{stamp}.pkl'
        if not path.exists():
            continue
        intra, daily = pd.read_pickle(path)
        frame = build_signal_frame(ticker, 'stock', intra, daily)
        if frame is not None:
            frames[ticker] = frame
            coverage[ticker] = {'bars': len(frame.ts), 'daily_bars': len(daily),
                                'cache_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                'first_daily': str(daily.index[0]), 'last_daily': str(daily.index[-1]),
                                'first_bar': str(frame.ts[0]), 'last_bar': str(frame.ts[-1])}
    dates = sorted({d for f in frames.values() for d in f.date})
    cutoff = dates[len(dates) // 2]
    training = slice_frames(frames, end=cutoff)
    baseline = SimParams(**PINNED_BASELINE)
    candidates = [(f'combined_tp_{tp:g}', replace(baseline, take_profit_r_mult=tp))
                  for tp in (0.5, 1.0, 1.5, 2.0, 3.0)]
    # ADX cannot exceed 100, so >100 disables momentum without changing swing.
    candidates += [(f'swing_only_rsi2_{rsi:g}', replace(baseline, entry_adx_min=100,
                                                     swing_rsi2_max=rsi))
                   for rsi in (5.0, 10.0)]
    rows = []
    for name, params in candidates:
        metrics = run(training, params)
        eligible = acceptance(metrics)
        row = {'name': name, 'params': asdict(params), 'train': metrics,
               'eligible_from_training': eligible}
        rows.append(row)
        show('Train', row, metrics)
    ranked = sorted((r for r in rows if r['eligible_from_training']),
                    key=lambda r: (r['train']['win_rate_wilson_lower_95_pct'],
                                   r['train']['return_pct'], r['train']['max_dd_pct']), reverse=True)
    selected = ranked[0]['name'] if ranked else None
    print(f'Training-frozen selection: {selected}', flush=True)
    testing = slice_frames(frames, start=cutoff)
    for row, (_, params) in zip(rows, candidates):
        metrics = run(testing, params)
        row['holdout'] = metrics
        row['holdout_meets_same_acceptance_thresholds'] = acceptance(metrics)
        show('Holdout', row, metrics)
    full_baseline = run(frames, baseline)
    print('Full continuous deployed-default baseline: ' + json.dumps(json_safe(full_baseline)), flush=True)
    gate_counts = {}
    for label, subset in [('train', training), ('holdout', testing)]:
        totals = {k: 0 for k in ['usable_bars', 'before_noon', 'ema_aligned', 'adx_over_30',
                                'rsi_55_70', 'daily_uptrend', 'atr_gate_pass',
                                'swing_session_open_bars', 'swing_rsi2_lt5_bars',
                                'swing_rsi2_lt5_uptrend_bars']}
        for f in subset.values():
            mask = f.score >= 0
            totals['usable_bars'] += int(mask.sum())
            for key, condition in [('before_noon', np.array([t.time() < baseline.stock_entry_cutoff for t in f.ts])),
                                   ('ema_aligned', f.ema_aligned), ('adx_over_30', f.adx > 30),
                                   ('rsi_55_70', (f.rsi >= 55) & (f.rsi < 70)),
                                   ('daily_uptrend', f.regime_ok), ('atr_gate_pass', f.atr_ok)]:
                mask &= condition
                totals[key] += int(mask.sum())
            swing = (f.score >= 0) & (f.bar_idx < baseline.swing_entry_bars)
            totals['swing_session_open_bars'] += int(swing.sum())
            swing &= f.swing_rsi2 < 5
            totals['swing_rsi2_lt5_bars'] += int(swing.sum())
            swing &= f.swing_regime
            totals['swing_rsi2_lt5_uptrend_bars'] += int(swing.sum())
        gate_counts[label] = totals
    report = {'scope': 'Actual deployed family: overnight stock momentum plus daily RSI2 swing; repaired simulator and risk caps.',
              'method': 'First half of dates trains; choices frozen before second-half holdout; split boundaries liquidate all positions with costs.',
              'cache_date': stamp, 'first_bar': str(min(f.ts[0] for f in frames.values())),
              'last_bar': str(max(f.ts[-1] for f in frames.values())), 'train_end_exclusive': str(cutoff),
              'symbols': sorted(frames), 'missing_symbols': sorted(set(STOCKS) - set(frames)),
              'signal_config': PINNED_SIGNAL_CONFIG,
              'code_version': config.VERSION,
              'source_sha256': source_before,
              'source_unchanged_during_simulation': source_before == source_hashes(),
              'runtime_versions': {'python': sys.version, 'numpy': np.__version__, 'pandas': pd.__version__},
              'baseline_params': asdict(baseline), 'continuous_baseline': full_baseline,
              'selection': 'Highest 95% Wilson lower bound of net win rate among train candidates with >=50 trades, net win rate>=55%, positive net PnL and avg R, PF>=1.2, drawdown >=-5%; otherwise cash. Recommend only if the frozen candidate also meets these thresholds on holdout.',
              'selected_candidate': selected, 'rows': rows, 'sequential_gate_signal_bar_counts': gate_counts,
              'coverage': coverage,
              'notes': ['Diagnostic comparison of a fixed seven-member grid; no production setting is changed.',
                        'The simulator charges configured slippage and sell fees, models risk caps, and next-open fills.',
                        'No same-bar trailing-stop lookahead; entry-bar bracket exits are checked.',
                        'Swing-only candidates suppress momentum using ADX>100; ADX is bounded at 100.',
                        'Holdout reports for all candidates are diagnostic; holdout results never select a candidate.',
                        'Previously researched history is not pristine independent validation; multiple searches weaken inference.',
                        'Static stock universe; historical earnings exclusions are unavailable in the cache.',
                        'Daily history length and timestamps are recorded per symbol; the SMA200 regime fails closed before warmup.',
                        'Wilson bounds are binomial summaries and do not account for correlated trades or multiple testing.',
                        'Modeled costs do not include market impact, account-specific charges or unbounded overnight gaps.']}
    path = ROOT / 'reports' / f'research-current-policy-grid-{stamp}-20260915.json'
    path.write_text(json.dumps(json_safe(report), indent=2, allow_nan=False), encoding='utf-8')
    print(f'Report written: {path}', flush=True)


if __name__ == '__main__':
    main()
