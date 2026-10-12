# Daily strategy cross-validation — October 12, 2026

Eight chronological folds train on expanding history beginning January 2016 and test the following year, 2019–2026 (2026 ends October 9). Each fold's training winner is frozen before computing its test. All four ETF and six stock candidates are disclosed. The selector always uses 10 bps training costs; 25/50 bps test stress does not reselect. These prices were already examined: this is retrospective stability testing, not untouched validation.

Each annual account starts flat, fills from preceding completed signals, and pays terminal liquidation costs. The nonoverlapping test curves are compounded; positions do not carry between annual accounts. Cash earns zero.

## ETF per-position cap 100%

Training selection counts: `{"rotation_6m_top3": 8}`.

| Rule / benchmark | Cost per side | Compounded net return | CAGR | Drawdown | Positive folds | Beats SPY / QQQ folds |
|---|---:|---:|---:|---:|---:|---:|
| rotation_6m_top1 | 10 bp | +71.87% | 7.22% | -34.29% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 10 bp | +145.24% | 12.24% | -14.50% | 7/8 | 3 / 1 |
| rotation_12m_top1 | 10 bp | +288.23% | 19.08% | -27.15% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 10 bp | +141.41% | 12.02% | -16.27% | 7/8 | 2 / 2 |
| buy_hold_SPY | 10 bp | +241.67% | 17.14% | -33.72% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 10 bp | +397.77% | 22.95% | -35.72% | 7/8 | 6 / 0 |
| cash | 10 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 10 bp | +145.24% | 12.24% | -14.50% | 7/8 | 3 / 1 |
| rotation_6m_top1 | 25 bp | +51.98% | 5.54% | -36.80% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 25 bp | +125.38% | 11.03% | -14.89% | 6/8 | 3 / 1 |
| rotation_12m_top1 | 25 bp | +259.10% | 17.89% | -27.58% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 25 bp | +124.01% | 10.94% | -16.95% | 7/8 | 2 / 2 |
| buy_hold_SPY | 25 bp | +233.56% | 16.78% | -33.72% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 25 bp | +385.96% | 22.57% | -36.10% | 7/8 | 6 / 0 |
| cash | 25 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 25 bp | +125.38% | 11.03% | -14.89% | 6/8 | 3 / 1 |
| rotation_6m_top1 | 50 bp | +23.81% | 2.79% | -40.84% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 50 bp | +95.76% | 9.03% | -15.62% | 6/8 | 2 / 1 |
| rotation_12m_top1 | 50 bp | +215.32% | 15.93% | -28.54% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 50 bp | +97.73% | 9.17% | -18.08% | 7/8 | 2 / 2 |
| buy_hold_SPY | 50 bp | +220.48% | 16.18% | -33.72% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 50 bp | +366.91% | 21.94% | -36.74% | 7/8 | 6 / 0 |
| cash | 50 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 50 bp | +95.76% | 9.03% | -15.62% | 6/8 | 2 / 1 |

| Test year | Train-only selected rule | Selected return | SPY | QQQ |
|---|---|---:|---:|---:|
| 2019 | rotation_6m_top3 | +1.05% | +33.06% | +41.69% |
| 2020 | rotation_6m_top3 | +35.96% | +17.48% | +46.87% |
| 2021 | rotation_6m_top3 | +19.23% | +27.98% | +26.61% |
| 2022 | rotation_6m_top3 | -7.67% | -18.57% | -32.91% |
| 2023 | rotation_6m_top3 | +11.20% | +25.29% | +53.18% |
| 2024 | rotation_6m_top3 | +17.09% | +25.47% | +26.46% |
| 2025 | rotation_6m_top3 | +18.71% | +16.82% | +19.81% |
| 2026 | rotation_6m_top3 | +4.91% | +14.20% | +21.33% |
## ETF per-position cap 15%

Training selection counts: `{"rotation_6m_top3": 8}`.

| Rule / benchmark | Cost per side | Compounded net return | CAGR | Drawdown | Positive folds | Beats SPY / QQQ folds |
|---|---:|---:|---:|---:|---:|---:|
| rotation_6m_top1 | 10 bp | +10.35% | 1.28% | -5.84% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 10 bp | +51.68% | 5.51% | -6.82% | 7/8 | 6 / 5 |
| rotation_12m_top1 | 10 bp | +24.58% | 2.87% | -4.65% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 10 bp | +50.49% | 5.40% | -7.54% | 7/8 | 6 / 5 |
| buy_hold_SPY | 10 bp | +23.13% | 2.71% | -5.25% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 10 bp | +34.15% | 3.86% | -5.59% | 7/8 | 6 / 0 |
| cash | 10 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 10 bp | +51.68% | 5.51% | -6.82% | 7/8 | 6 / 5 |
| rotation_6m_top1 | 25 bp | +8.30% | 1.03% | -6.39% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 25 bp | +45.98% | 4.99% | -7.01% | 6/8 | 5 / 5 |
| rotation_12m_top1 | 25 bp | +23.07% | 2.71% | -4.74% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 25 bp | +45.46% | 4.94% | -7.88% | 7/8 | 6 / 5 |
| buy_hold_SPY | 25 bp | +22.65% | 2.66% | -5.25% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 25 bp | +33.62% | 3.80% | -5.68% | 7/8 | 6 / 0 |
| cash | 25 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 25 bp | +45.98% | 4.99% | -7.01% | 6/8 | 5 / 5 |
| rotation_6m_top1 | 50 bp | +4.96% | 0.63% | -7.31% | 5/8 | 2 / 2 |
| rotation_6m_top3 | 50 bp | +36.95% | 4.13% | -7.33% | 6/8 | 5 / 5 |
| rotation_12m_top1 | 50 bp | +20.58% | 2.44% | -4.96% | 7/8 | 3 / 2 |
| rotation_12m_top3 | 50 bp | +37.45% | 4.18% | -8.45% | 7/8 | 5 / 4 |
| buy_hold_SPY | 50 bp | +21.87% | 2.58% | -5.25% | 7/8 | 0 / 2 |
| buy_hold_QQQ | 50 bp | +32.74% | 3.71% | -5.81% | 7/8 | 6 / 0 |
| cash | 50 bp | +0.00% | 0.00% | 0.00% | 0/8 | 1 / 1 |
| train_selected_walk_forward | 50 bp | +36.95% | 4.13% | -7.33% | 6/8 | 5 / 5 |

| Test year | Train-only selected rule | Selected return | SPY | QQQ |
|---|---|---:|---:|---:|
| 2019 | rotation_6m_top3 | +0.54% | +4.96% | +6.26% |
| 2020 | rotation_6m_top3 | +15.23% | +2.62% | +7.04% |
| 2021 | rotation_6m_top3 | +8.35% | +4.20% | +4.00% |
| 2022 | rotation_6m_top3 | -3.47% | -2.79% | -4.94% |
| 2023 | rotation_6m_top3 | +5.10% | +3.80% | +7.98% |
| 2024 | rotation_6m_top3 | +7.49% | +3.82% | +3.97% |
| 2025 | rotation_6m_top3 | +8.18% | +2.53% | +2.97% |
| 2026 | rotation_6m_top3 | +2.43% | +2.13% | +3.20% |

## Daily stock pullbacks

Preserved 10% notional maximum, 0.5% initial trade-risk cap, 2.5% aggregate initial risk, eight slots, and risk-aware quantity reductions. Entry/exit next-open fills, gap stops, adverse-fill costs plus sell regulatory fees. Fractional adjusted units; no intraday momentum or earnings filter.

Training selection counts: `{"legacy_rsi5_hold10": 8}`.

| Rule / benchmark | Cost per side | Compounded net return | CAGR | Drawdown | Positive folds |
|---|---:|---:|---:|---:|---:|
| legacy_rsi5_hold10 | 10 bp | +17.51% | 2.10% | -6.64% | 5/8 |
| rsi5_hold5 | 10 bp | +18.99% | 2.26% | -5.35% | 5/8 |
| rsi10_hold5 | 10 bp | +16.51% | 1.99% | -11.79% | 6/8 |
| rsi5_market_hold5 | 10 bp | +10.34% | 1.27% | -7.19% | 4/8 |
| rsi10_market_hold5 | 10 bp | +21.40% | 2.53% | -8.86% | 6/8 |
| rsi5_market_atr3_hold5 | 10 bp | +7.04% | 0.88% | -7.49% | 5/8 |
| buy_hold_SPY | 10 bp | +241.67% | 17.14% | -33.72% | 7/8 |
| buy_hold_QQQ | 10 bp | +397.77% | 22.95% | -35.72% | 7/8 |
| cash | 10 bp | +0.00% | 0.00% | 0.00% | 0/8 |
| train_selected_walk_forward | 10 bp | +17.51% | 2.10% | -6.64% | 5/8 |
| legacy_rsi5_hold10 | 25 bp | +2.91% | 0.37% | -9.90% | 4/8 |
| rsi5_hold5 | 25 bp | +3.11% | 0.39% | -9.45% | 3/8 |
| rsi10_hold5 | 25 bp | -6.75% | -0.90% | -14.98% | 4/8 |
| rsi5_market_hold5 | 25 bp | -2.91% | -0.38% | -10.76% | 3/8 |
| rsi10_market_hold5 | 25 bp | -0.06% | -0.01% | -13.10% | 3/8 |
| rsi5_market_atr3_hold5 | 25 bp | -7.54% | -1.00% | -12.29% | 3/8 |
| buy_hold_SPY | 25 bp | +233.56% | 16.78% | -33.72% | 7/8 |
| buy_hold_QQQ | 25 bp | +385.96% | 22.57% | -36.10% | 7/8 |
| cash | 25 bp | +0.00% | 0.00% | 0.00% | 0/8 |
| train_selected_walk_forward | 25 bp | +2.91% | 0.37% | -9.90% | 4/8 |
| legacy_rsi5_hold10 | 50 bp | -16.26% | -2.26% | -20.32% | 1/8 |
| rsi5_hold5 | 50 bp | -17.46% | -2.44% | -21.34% | 2/8 |
| rsi10_hold5 | 50 bp | -34.27% | -5.26% | -34.66% | 1/8 |
| rsi5_market_hold5 | 50 bp | -20.36% | -2.89% | -23.10% | 2/8 |
| rsi10_market_hold5 | 50 bp | -27.36% | -4.03% | -29.09% | 1/8 |
| rsi5_market_atr3_hold5 | 50 bp | -25.80% | -3.77% | -26.74% | 1/8 |
| buy_hold_SPY | 50 bp | +220.48% | 16.18% | -33.72% | 7/8 |
| buy_hold_QQQ | 50 bp | +366.91% | 21.94% | -36.74% | 7/8 |
| cash | 50 bp | +0.00% | 0.00% | 0.00% | 0/8 |
| train_selected_walk_forward | 50 bp | -16.26% | -2.26% | -20.32% | 1/8 |

## Paper deployment interpretation

A retrospective aggregate winner is not a newly validated strategy. Retain the previously frozen six-month/top-three ETF profile for the authorized paper experiment, with a $10,000 unlevered sleeve and at most one-third per ETF. This full-allocation paper profile increases the old 15% position limit; the 15% case remains a separate sensitivity. Whole-share limit fills and a cash buffer can leave slightly less invested than the fractional research model. A top-three capped portfolio invests at most 45% at rebalance; a single capped passive benchmark starts at 15%, so raw returns compare different exposure. These ETF simulations have no stop losses and do not replay the executable bot's initial-risk or trailing-stop rules. Activation of a modified stop-based runtime is a distinct prospective experiment.

Cross-validation does not establish consistently superior highest-net-return performance against both broad equity benchmarks, nor statistical significance. Stock returns are sensitive to transaction friction. Future paper results must be tracked separately from these old prices.

## Limits and reproducibility

- All history is already inspected/reused; annual chronological tests reduce temporal leakage but do not undo research-selection bias.
- Train-selected policies are evaluated only after their training endpoint. All candidate test rows are diagnostics, never an excuse to select the retrospective best.
- Fixed surviving stock and ETF universes omit delisted failures and earlier opportunity sets; stock survivorship bias is particularly severe.
- Yahoo adjusted OHLC model synthetic total-return units; dividend cash, exact share rounding, settlement and date-specific fees are not reconstructed.
- ETF cap applies at monthly rebalance; weights drift afterward. Passive cap applies at initial purchase. No ETF stops, take-profit or initial-risk budget replay.
- Annual accounts liquidate at terminal close and start flat in January. Stitched compounding preserves those costs but is not one uninterrupted holdings account.
- Daily-close drawdown omits intraday losses; gaps and live execution can exceed modeled risk. Cash earns zero; taxes, FX, borrowing, queues and impact excluded.
- Eight yearly folds are few and correlated with macro regimes. No p-value, independent-significance claim, confidence bound or guarantee is reported.
- Paper activation is authorized experimentation, not proof of returns. Alpaca paper trading does not fully reproduce real execution.

Run `.venv/Scripts/python.exe reports/cross_validate_daily_20261012.py`; no downloads, orders or trading-ledger writes occur. The JSON records original data hashes, source hashes before/after, every training score, test curve, monthly rebalance and cost case.

[Bailey et al., The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf) motivates disclosing trials and selection uncertainty; this annual walk-forward diagnostic does not calculate their CSCV probability. [Alpaca paper-trading documentation](https://docs.alpaca.markets/us/docs/paper-trading) describes simulation limitations.
