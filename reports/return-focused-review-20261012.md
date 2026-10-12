# Return-focused strategy decision — October 12, 2026

The objective is highest net returns, accepting larger drawdowns. Starting capital and leverage stay unchanged. Ten bounded active hypotheses were evaluated: four monthly ETF rotations and six daily stock pullback rules. **No new active strategy qualifies for promotion on the available evidence.** Historical results do not establish future returns.

## Evidence

The ETF study froze nine unlevered ETFs and four rules before acquiring 2014–2026 daily history. Training on 2016–2021 selected six-month momentum, top three positive-return ETFs; 2022–2023 was validation. January 2024–October 9, 2026 is a later historical diagnostic, partly overlapping already examined project history.

| January 2024–October 9, 2026 | Net return | Maximum daily-close drawdown |
|---|---:|---:|
| Training-selected rotation, full allocation | +49.54% | −14.21% |
| SPY buy-and-hold, full allocation | +69.95% | −18.76% |
| QQQ buy-and-hold, full allocation | +87.42% | −22.77% |
| Selected rotation, 15% per ETF at monthly rebalance | +20.47% | −6.55% |

The full-allocation comparison models 10 bps cost on each transaction side, fractional adjusted units, zero cash interest and costed terminal liquidation. The capped rotation invested approximately 45%, versus approximately 100% in the full-allocation rows. It omits the execution bot's stops and stop-risk budgets, so it is not a forecast of the existing bot. Weights can drift between rebalances; passive allocations are bought once and allowed to drift.

The selected rotation's validation return was +3.03%, below QQQ's +3.89%. At 50 bps per side it lost 1.10% in validation. The unselected 12-month/top-one rule returned +117.65% in the later diagnostic; choosing it now would select a winner after inspecting that history. It was not promoted.

The stock study retained 10% notional, 0.5% per-trade risk, 2.5% aggregate initial risk and eight slots. Its training winner was the existing RSI2<5, ten-session family: only +0.23% net in 2022–2024 validation. Over 2015–October 2026 its CAGR was 1.29%, with 7.82% average exposure; at 25 bps adverse fills per side the full-period result became −3.65%. None of the five challengers consistently improved it. Daily next-open stock exits differ from the existing intraday exit implementation.

Details, data coverage, costs, curves, source hashes and limitations are in [the ETF report](daily-rotation-20261012.md) and [the stock report](daily-stocks-20261012.md). The principal limitations are the fixed surviving universe, adjusted vendor data, inspected/reused recent history and daily-closing drawdown sampling. Actual gaps, intraday losses, taxes, currency changes and execution costs can be larger.

## Implemented improvement

`src/strategies.py` supplies a shared causal monthly rule. `src/daily_research.py` supplies self-financing daily accounting, including entry and exit costs, next-open fills, no borrowing and open-book mark-to-market support.

`shadow_strategy.py` creates a **future-only virtual comparison**. Each of six independent tracks receives hypothetical $10,000: the fixed training-selected rotation, SPY and QQQ, each in a full-allocation and a 15% capped version. This does not divide or change the real account. It records transaction costs and daily closing equity without submitting orders or opening the trading database. QQQ is a benchmark, not an instruction to concentrate the real account in technology equities.

The journal freezes its start, rule, costs, source hashes and exchange-calendar version. It starts after creation and cannot credit earlier returns. The current daily bar is excluded before 16:15 ET. All nine constituents must cover every completed XNYS session. Missing data, changed earlier price ratios or changed code block updates; existing marks remain intact. Uniform dividend/split adjustment rebasing is normalized, and rounding within five parts per million retains the previously stored observations exactly. The state uses an exclusive lock and atomic replacement; initialization never overwrites an existing book.

The book is separate from the executable bot, and refreshes run only when requested. There is no scheduler or live promotion. The existing runtime's capital, leverage and entry defaults remain unchanged. The previously prepared Alpaca reconciliation and honest broker-valued dashboard changes remain local and still require deployment; the production historical repair has not been applied.

## Operate the prospective comparison

Install the updated requirements, including `exchange-calendars`. Initialize once:

```powershell
python shadow_strategy.py init --start 2026-10-13
```

The prepared local book is `cache/rotation-shadow/state.json`, ignored by Git. Read it without downloads:

```powershell
python shadow_strategy.py status
```

After a completed session, fetch adjusted prices and update it:

```powershell
python shadow_strategy.py update --refresh
```

An offline update uses `--data-dir` with nine per-ticker CSVs containing `Date`, `Open` and `Close`. Vendor revisions or changed software require investigation and a separately named future book; restarting at an earlier date is prohibited. Preserve the original book when comparing later revisions.

The research draws on [Moskowitz, Ooi and Pedersen's original time-series momentum paper](https://spinup-000d1a-wp-offload-media.s3.amazonaws.com/faculty/wp-content/uploads/sites/3/2019/09/TimeSeriesMomentum.pdf), [Faber's relative-strength paper](https://mebfaber.com/wp-content/uploads/2018/12/SSRN-id1585517-Relative-Strength-Strategies-for-Investing.pdf) and [Antonacci's original research](https://www.optimalmomentum.com/research-papers/). These motivate testable hypotheses, not profit guarantees. Exchange sessions use the [exchange_calendars XNYS calendar](https://github.com/gerrymanoim/exchange_calendars).
