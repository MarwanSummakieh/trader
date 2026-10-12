# Daily stock pullback research — October 12, 2026

**No new daily stock challenger qualifies for promotion.** Six rules were frozen before acquiring the longer sample. The training winner is the existing RSI(2)<5, ten-session family; its exact daily-close-to-next-open research version returned only **+0.23% in 2022–2024** and loses money in that period when adverse fills increase from 10 to 25 basis points per side. Accepting larger drawdowns does not create stronger net expectancy.

This research changes no runtime defaults, databases, broker orders, allocation, leverage or risk limits. It is not an exact replay of the current five-minute momentum-plus-swing policy.

## Frozen protocol

Yahoo adjusted daily OHLCV was acquired October 12, covering January 2014 through the completed October 9, 2026 session. The 2014 observations supply indicator warmup. The current 61-symbol `STOCKS` list is reduced to **53 symbols** by excluding TQQQ, SOXL, UPRO, SPXL, TECL, TNA, UDOW and UVXY. IPOs become eligible only after 200 observations; no earlier prices are invented.

The exact six candidates, partitions, universe and costs were saved in `cache/daily_stocks_20261012/frozen_protocol.json` before the first download. Cached CSVs, acquisition metadata and SHA-256 hashes are retained in the adjacent manifest. The script verifies those hashes before simulation. Existing five-minute caches are unused.

Every candidate requires the previous completed close above its own 200-day SMA and average volume of at least 500,000 over the previous 20 sessions. RSI(2) uses the same exponentially weighted calculation as the existing bot. Entries occur at the next session open with adverse fill slippage. Candidates compete by the lowest previous RSI(2), with ticker order breaking ties; this is an explicit research convention rather than the current dashboard score ranking.

Exits are signaled when a completed daily close is above its five-day SMA, or after the rule's maximum number of completed holding sessions. They fill at the **following open**, avoiding a fill at a close that was needed to discover the signal. Fixed stops are anchored at the signal close minus 10%; the single ATR candidate uses the signal close minus the greater of 5% of that close or three ATR(14). Stops gapped through fill at the lower opening price; other touched stops fill at the stop, with adverse slippage. An entry-day stop is allowed because the position is established at the open before the daily low occurs. No take-profit or trailing stop is modeled.

Each partition starts flat at **$10,000**, **1x leverage**, **10% maximum notional per position**, **eight slots**, **0.5% estimated initial loss per trade** and **2.5% aggregate reserved initial risk**. These are the existing swing notional and risk caps, not an unconstrained fully invested strategy. Sizing uses realized capital, available cash and stop execution costs. Quantities use fractional adjusted-price units. A 95% available-cash guard is retained. Intraday stops cannot release cash or slots for another order at that same session open. Terminal holdings are sold at the final close with costs.

Base slippage is 0.1% per side. Sells also incur a fixed SEC rate of 0.0000278 of proceeds and TAF of $0.000195 per adjusted unit capped at $9.79. These fixed research assumptions are not a historical reconstruction of actual Alpaca account charges. Alpaca publishes separate regulatory pass-through charges that can change. [Alpaca regulatory fees](https://docs.alpaca.markets/us/docs/regulatory-fees).

Selection uses **highest net return in 2015–2021 only**. The 2022–2024 validation and 2025–October 9, 2026 recent blocks are displayed afterward. These are chronological retrospective comparisons: the later block overlaps prices already used in earlier research and is **not** fresh independent or prospective validation. Repeatedly picking a winner from inspected data can overfit. [Bailey et al., The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf).

## Net returns

All figures are cumulative net returns, not annual rates. The full sample is a continuous separately simulated path; it is not the sum of the three flat-start partitions.

| Frozen rule | Train 2015–2021 | Validation 2022–2024 | Recent 2025–Oct 9, 2026 | Full 2015–Oct 9, 2026 |
|---|---:|---:|---:|---:|
| RSI2<5, hold≤10 sessions — training winner | +9.60% | +0.23% | +5.81% | +16.23% |
| RSI2<5, hold≤5 | +6.42% | +0.29% | +8.05% | +15.31% |
| RSI2<10, hold≤5 | +0.14% | +0.88% | +6.86% | +7.98% |
| RSI2<5, hold≤5, SPY>SMA200 | +5.93% | −1.84% | +6.75% | +11.00% |
| RSI2<10, hold≤5, SPY>SMA200 | +6.79% | +1.32% | +8.60% | +17.70% |
| RSI2<5, hold≤5, SPY>SMA200, ATR stop | +1.33% | −0.63% | +5.35% | +6.08% |
| Cash, no interest | 0.00% | 0.00% | 0.00% | 0.00% |
| 100% SPY adjusted total-return buy/hold | +161.62% | +28.31% | +34.42% | +356.92% |

The SPY benchmark is an informative passive alternative with **100% exposure**, rather than a portfolio obeying the bot's position and stop-risk caps. Its larger drawdown and exposure must accompany its return. Mean-reversion strategies are invested only around 7–12% of capital on average over the full sample, so the results must not be advertised as a fully invested comparison or proof of superior risk-adjusted performance.

| Training-selected RSI2<5, hold≤10 | Net return | CAGR | Daily-close maximum drawdown | Trades | Average exposure |
|---|---:|---:|---:|---:|---:|
| Train | +9.60% | +1.32% | −6.44% | 756 | 7.40% |
| Validation | +0.23% | +0.08% | −5.53% | 323 | 7.83% |
| Recent | +5.81% | +3.25% | −2.98% | 248 | 9.50% |
| Full | +16.23% | +1.29% | −6.47% | 1,327 | 7.82% |

The full-sample SPY benchmark CAGR is **13.78%**, with **−33.72%** daily-closing maximum drawdown. Drawdowns here sample daily closing equity; intraday and overnight shocks can be worse. The candidate with the highest full-sample return, RSI2<10 with market gate and five-session limit, returns +17.70% / 1.39% CAGR with −11.28% drawdown. It was **not** the training winner; choosing it now would be a post hoc selection on inspected test history.

## Cost stress of the training winner

Only the training-selected rule is stressed, without reselection or a new rule search. Increasing adverse fills to 25 bps per side changes quantities, capital and subsequent trades as well as direct costs.

| Period | Return, 10 bps each side | Return, 25 bps each side | Stressed CAGR | Stressed daily-close drawdown |
|---|---:|---:|---:|---:|
| Train | +9.60% | −1.41% | −0.20% | −10.66% |
| Validation | +0.23% | −4.23% | −1.43% | −7.42% |
| Recent | +5.81% | +2.05% | +1.15% | −3.04% |
| Full | +16.23% | −3.65% | −0.32% | −10.66% |

This sensitivity is sufficient to reject a claim of a robust lucrative edge from these rules. No new stock default, increased risk budget, or deployable paper challenger is recommended from this bounded family.

## Limits and verification

The present-day universe has severe survivorship and selection bias: delisted failures and historically unavailable names are missing. Static selection of successful current tech names can make historical trading look better. Adjusted OHLC approximates reinvested distributions and split-adjusted units; per-unit fees are not reconstructed for actual historical raw shares. There is no historical earnings exclusion, interest on cash, tax, market-impact, queue, latency, halt or intraday spread model. Market regime gates do not force existing positions closed. Gaps can exceed the initial risk budgets.

All cache hash checks and the OHLC consistency check passed; the latter allows a relative 1e-10 floating-point tolerance after adjustment. Synthetic checks cover lagged next-open exits, stop gaps, per-trade risk sizing, aggregate risk across eight simultaneous candidates and no use of later intraday stops to create opening buying power. The simulations' maximum initial risk at entry is 0.5% per trade and 2.5% aggregate, up to floating-point precision. Full metrics, yearly returns, parameters, source hashes, acquisition hashes and recent trade ledgers are in [daily-stocks-20261012.json](daily-stocks-20261012.json).

Reproduce from the repository using the frozen cache:

```powershell
.venv\Scripts\python.exe reports/research_daily_stocks_20261012.py --self-test
.venv\Scripts\python.exe reports/research_daily_stocks_20261012.py
```

`--refresh` is restricted to October 12, 2026 UTC and acquires only missing files. It never overwrites the frozen protocol. Exact reproduction requires the recorded CSV and source hashes. The cache is git-ignored and the script fails closed when required files are missing.
