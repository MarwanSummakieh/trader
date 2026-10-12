# Monthly ETF rotation diagnostic — October 12, 2026

Training selected **rotation_6m_top3** from four frozen candidates. The predefined validation gate **passed**: selected strategy must beat both SPY buy-and-hold and zero-interest cash on net return in 2022–2023. No rule was changed after inspecting validation or test prices.

The selected strategy **did not beat QQQ** on validation net return. It also trailed both SPY and QQQ during training and the 2024–2026 diagnostic. The user's highest-net-return objective therefore does not justify promoting this rotation strategy. Lower historical drawdown is a tradeoff, not evidence of a superior return opportunity.

Its 2024–October 9, 2026 historical test returned **+49.54%**, CAGR **15.65%**, maximum daily-close drawdown **-14.21%**. These are simulated results, with 10 bps modeled cost on each transaction side.

The nine-symbol universe was frozen before downloading: SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC. Rank trailing 6 or 12 completed calendar-month adjusted returns; select top 1 or 3 with strictly positive return. Each top-three slot receives one third; failed slots remain cash. Last-session close signals fill at the following session open. Every segment starts flat with historical signal warmup and pays for terminal liquidation. Fractional adjusted units and zero-interest cash are used.

The full-exposure hypothesis allows 100% in one ETF, exceeding the bot's existing 15% position limit. The separate 15%-cap sensitivity is the relevant comparison for preserved position limits, and still does not reconstruct the bot's stop-loss rules.


## Training

| Strategy | Net return | CAGR | Max drawdown | Exposure | Costs |
|---|---:|---:|---:|---:|---:|
| rotation_6m_top1 | -10.76% | -1.88% | -46.20% | 100.0% | $754.36 |
| rotation_6m_top3 | +124.57% | 14.46% | -15.15% | 99.6% | $533.25 |
| rotation_12m_top1 | +5.09% | 0.83% | -37.04% | 100.0% | $463.54 |
| rotation_12m_top3 | +45.08% | 6.41% | -24.67% | 98.6% | $379.95 |
| buy_hold_SPY | +163.87% | 17.58% | -33.72% | 100.0% | $36.40 |
| buy_hold_SPY_cap15pct | +24.60% | 3.74% | -8.21% | 21.4% | $5.47 |
| buy_hold_QQQ | +280.33% | 24.98% | -28.56% | 100.0% | $48.06 |
| buy_hold_QQQ_cap15pct | +42.08% | 6.04% | -8.11% | 24.4% | $7.22 |
| buy_hold_equal_weight_ETFs_cap1 | +97.90% | 12.07% | -22.36% | 100.0% | $29.80 |
| buy_hold_equal_weight_ETFs_cap0.15 | +97.90% | 12.07% | -22.36% | 100.0% | $29.80 |
| cash_0pct_interest | +0.00% | 0.00% | 0.00% | 0.0% | $0.00 |

## Validation

| Strategy | Net return | CAGR | Max drawdown | Exposure | Costs |
|---|---:|---:|---:|---:|---:|
| rotation_6m_top1 | +13.94% | 6.79% | -27.23% | 91.6% | $136.51 |
| rotation_6m_top3 | +3.03% | 1.52% | -14.20% | 74.7% | $101.12 |
| rotation_12m_top1 | +34.49% | 16.10% | -25.26% | 100.0% | $93.30 |
| rotation_12m_top3 | -0.80% | -0.40% | -16.54% | 72.0% | $79.40 |
| buy_hold_SPY | +2.75% | 1.37% | -24.50% | 100.0% | $20.27 |
| buy_hold_SPY_cap15pct | +0.41% | 0.21% | -3.68% | 13.6% | $3.04 |
| buy_hold_QQQ | +3.89% | 1.94% | -34.83% | 100.0% | $20.39 |
| buy_hold_QQQ_cap15pct | +0.58% | 0.29% | -5.25% | 12.7% | $3.06 |
| buy_hold_equal_weight_ETFs_cap1 | -3.33% | -1.69% | -19.76% | 100.0% | $19.67 |
| buy_hold_equal_weight_ETFs_cap0.15 | -3.33% | -1.69% | -19.76% | 100.0% | $19.67 |
| cash_0pct_interest | +0.00% | 0.00% | 0.00% | 0.0% | $0.00 |

## Test

| Strategy | Net return | CAGR | Max drawdown | Exposure | Costs |
|---|---:|---:|---:|---:|---:|
| rotation_6m_top1 | +81.93% | 24.14% | -26.20% | 100.0% | $349.99 |
| rotation_6m_top3 | +49.54% | 15.65% | -14.21% | 99.0% | $242.03 |
| rotation_12m_top1 | +117.65% | 32.44% | -27.15% | 100.0% | $258.05 |
| rotation_12m_top3 | +71.45% | 21.50% | -13.94% | 100.0% | $231.72 |
| buy_hold_SPY | +69.95% | 21.12% | -18.76% | 100.0% | $27.00 |
| buy_hold_SPY_cap15pct | +10.50% | 3.67% | -3.53% | 19.0% | $4.05 |
| buy_hold_QQQ | +87.42% | 25.48% | -22.77% | 100.0% | $28.75 |
| buy_hold_QQQ_cap15pct | +13.12% | 4.56% | -4.35% | 19.4% | $4.32 |
| buy_hold_equal_weight_ETFs_cap1 | +53.59% | 16.77% | -11.06% | 100.0% | $25.36 |
| buy_hold_equal_weight_ETFs_cap0.15 | +53.59% | 16.77% | -11.06% | 100.0% | $25.36 |
| cash_0pct_interest | +0.00% | 0.00% | 0.00% | 0.0% | $0.00 |

## Selected strategy: test cost and position-cap sensitivity

| Strategy | Net return | CAGR | Max drawdown | Exposure | Costs |
|---|---:|---:|---:|---:|---:|
| selected_cap1_10bps | +49.54% | 15.65% | -14.21% | 99.0% | $242.03 |
| selected_cap1_25bps | +45.33% | 14.46% | -14.57% | 99.0% | $596.04 |
| selected_cap1_50bps | +38.57% | 12.51% | -15.16% | 99.0% | $1162.72 |
| selected_cap0.15_10bps | +20.47% | 6.96% | -6.55% | 44.7% | $96.45 |
| selected_cap0.15_25bps | +18.92% | 6.46% | -6.72% | 44.7% | $239.55 |
| selected_cap0.15_50bps | +16.37% | 5.63% | -7.02% | 44.7% | $473.91 |

## Research basis

- [Time Series Momentum — Moskowitz, Ooi, Pedersen (2012)](https://spinup-000d1a-wp-offload-media.s3.amazonaws.com/faculty/wp-content/uploads/sites/3/2019/09/TimeSeriesMomentum.pdf): Past-return persistence across assets motivates a trend hypothesis; futures-paper returns are not ETF return forecasts.
- [Gary Antonacci original research papers](https://www.optimalmomentum.com/research-papers/): Relative momentum ranks assets; absolute momentum controls eligibility. This experiment is a distinct implementation, not a replication of GEM.
- [Yahoo Finance historical data (SPY example)](https://finance.yahoo.com/quote/SPY/history/): Split/dividend-adjusted daily OHLC, obtained through yfinance; indicative vendor data, not broker execution records.

## Limits and reproducibility

- Historical diagnostic, not independent prospective validation. Recent history has been inspected elsewhere in this project.
- Fixed surviving ETF universe excludes delisted funds and changing opportunity sets. Selection and publication biases remain.
- Yahoo adjusted OHLC provide synthetic total-return units with fractional sizing; actual dividends, share rounding and broker settlement are not reconstructed.
- Zero-interest cash is conservative against cash-interest strategies and may favor risky assets when ranking by return; cash yield/tax/FX excluded.
- Monthly signal at prior completed close, next-session adjusted open; terminal close liquidation has costs. Overnight gaps remain.
- 10 bps per side bundles spread, slippage and fees; 25/50 bps stress. No queue, impact, borrow, tax, currency or fee-schedule reconstruction.
- Full-investment diagnostic allows 100% in one ETF. Existing 15% per-position cap is separately tested and greatly reduces exposure. Caps apply at rebalances; weights drift between rebalances. Passive benchmark caps apply at initial purchase only.
- Existing stop-loss and portfolio-risk limits are not replayed; capped results are not exact live-bot performance estimates.
- Each segment independently starts flat and ends liquidated, with prior-period signal warmup. Curves are not one uninterrupted account.
- Simple positive-total-return absolute gate differs from excess-return-over-T-bills definitions and from the published GEM strategy.
- No statistical significance or future profitability claim; all four candidate test results are disclosed without retuning.

Four candidates and highest-training-return rule frozen before acquisition. First diagnostic computed and printed all historical phases before writing selection; no rules were changed. Reruns explicitly serialize selection before later phases. These historical periods are now inspected/reused, not a fresh holdout.

SPY, QQQ and cash were frozen initially. Equal-weight and 15% capped passive benchmarks were requested after first results; they are diagnostics, not selection tuning.


Re-run `.venv/Scripts/python.exe reports/research_daily_rotation_20261012.py`. Ignored dated cache CSVs and their SHA-256 hashes are recorded in the JSON alongside source hashes, full daily curves, rebalance records and package versions. No broker orders or runtime database changes occur.
