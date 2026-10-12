# Trading policy review — September 15, 2026

The new policy selected the existing overnight momentum plus swing strategy with a **1R profit target in all three chronological test folds**. It recorded **72.22% net winning trades on 36 test trades**, **+2.18% simulated return**, and **−1.77% maximum drawdown**. It does **not** meet the minimum of 50 test trades for promotion. The policy remains research-only; it does not automatically change broker settings or establish a guaranteed future win rate.

## Execution mismatch diagnosis

Read-only observations found the low-ATR entry filter active after both entry windows: 10:00 ET for swing entries and noon ET for momentum entries. The deployed version was September 3, with overnight positions enabled, an ATR threshold of 0.7 times the stop floor, and the daily RSI(2) swing strategy enabled. A losing swing holding can remain open while its stop and scheduled exit conditions have not been reached.

The dashboard and paper broker also disagreed about the owned quantity. A canceled entry had a positive partial fill whose exit legs were canceled; a later entry matched the dashboard ledger. The timeout path discarded canceled orders with positive filled quantity, leaving exposure absent from the ledger. This is an execution-recovery defect independent of strategy performance. Account-level quantities, balances, prices and transaction identifiers are omitted from this engineering summary; new private diagnostics remain local. No claim is made here that deployment alone repaired the discrepancy.

## The policy

The [high-win-rate policy](../policies/high-win-rate.json) selects using earlier data only. Candidates must have at least **50 training trades**, a **55% net win rate**, **positive net profit**, **profit factor of at least 1.2**, and **drawdown no worse than 5%**. Profit factor means total winning-trade profits divided by the absolute total of losing-trade losses. Eligible candidates rank by the lower end of a 95% Wilson interval for their observed net win rate. This descriptive interval assumes independent trades; clustering and repeated strategy searches weaken its interpretation.

With no qualifying training candidate, the next test block holds cash; cash has no win rate. A training winner requires at least 50 subsequent test trades and the same profitability, win-rate, and drawdown limits before paper forward-testing. Selection never applies settings to a running bot automatically. Position sizing retains 1x leverage, maximum modeled initial loss of 0.5% per trade and 2.5% across positions; overnight gaps can exceed modeled stop risk.

## Primary result: expanding three-fold selection

The executable policy evaluated ten candidates: five profit targets, each with the momentum ATR gate enabled or disabled. Each fold selected only using earlier training dates, then tested the frozen choice on the next non-overlapping block. All three selected **1R with the current 0.7 ATR gate enabled**. Test blocks began July 24, August 7, and August 21; each ended before the next block, with the final block ending September 4 exclusive.

| Test path | Trades | Net win rate | Return | Profit factor | Maximum drawdown |
|---|---:|---:|---:|---:|---:|
| **Training-selected policy with risk caps** | **36** | **72.22%** | **+2.18%** | **2.22** | **−1.77%** |
| Existing 3R policy with risk caps | 33 | 69.70% | +1.81% | 2.03 | −1.77% |
| Existing 3R policy with both loss caps disabled | 38 | 73.68% | +4.10% | 1.92 | −5.53% |

The selected path's 36 trades fall below the 50-trade requirement, so `paper_testing_eligible` is false. The path without loss caps also exceeds the 5% drawdown limit despite a higher observed win rate. All paths liquidate positions with costs at fold boundaries and compound capital. Twelve of the selected path's 36 exits are these terminal liquidations; the outcome depends on this evaluation convention. The modest observed advantage over the baseline does not establish a reliable improvement.

The reproducible primary result is [high-win-rate-walk-forward-20260915.json](high-win-rate-walk-forward-20260915.json). This three-fold result and the single-split diagnostic below answer different comparisons and should not have their trade counts combined.

## Supporting diagnostic: fixed overnight and swing comparison

The fixed seven-candidate experiment used 61 stocks from the trusted September 3 cache. Training covered June 11 through July 23; testing covered July 24 through September 3, ending at a partial final session. Positions were liquidated with modeled costs at the split. The comparison held the deployed ATR threshold, entries, trailing rules, and risk limits fixed while testing targets of 0.5R, 1R, 1.5R, 2R, and 3R, plus swing-only RSI(2) thresholds of 5 and 10. R is the initial entry-to-stop distance.

| Combined strategy target | Training trades | Training net win rate | Training return | Test trades | Test net win rate | Test return | Test profit factor | Test maximum drawdown |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5R | 94 | 71.28% | −0.22% | 33 | 78.79% | +1.87% | 2.13 | −1.77% |
| **1R — selected using training only** | **65** | **64.62%** | **+3.35%** | **31** | **77.42%** | **+2.24%** | **2.36** | **−1.77%** |
| 3R — existing target | 53 | 54.72% | +8.33% | 28 | 75.00% | +1.87% | 2.15 | −1.77% |

The 0.5R candidate won more often in training while losing money, so it was rejected before testing. The 1R candidate increased winning frequency at the cost of substantially lower training return than 3R. Its test result comprises four momentum trades and 27 swing trades, including six positions closed at the end of the test. **Thirty-one test trades remain below the 50-trade promotion requirement.** Selecting the higher test win rate after seeing this table would invalidate the training-only selection method.

The swing-only RSI(2)<5 rule had only 18 training trades and 26 test trades. Relaxing it to RSI(2)<10 increased trades but reduced both net win rate and profit factor. Neither met the acceptance standard. The continuous existing combined policy recorded 78 trades, 61.54% net wins, +9.89% simulated return, and −2.72% maximum drawdown across the entire cached window; that full-window result is descriptive, not an independent test.

Current momentum filters reduced 806 otherwise eligible test-period signal bars to 21 at the 0.7 ATR threshold. The swing rule supplied additional entries, with 420 qualifying opening-window signal bars. Signal bars are not separate executed trades.

Full candidate results, strategy breakdowns, costs, explicit parameter values, data coverage, source/cache hashes, and runtime versions appear in [research-current-policy-grid-20260903-20260915.json](research-current-policy-grid-20260903-20260915.json). The [research script](research_current_policy_20260915.py) pins its settings for reproducibility. The run reports code version September 15 and unchanged source files during simulation.

## Reproduction and scope

### Execution corrections and remaining account action

The code now records immutable initial risk with the strategy tag, applies
cost-aware sizing to swing and momentum entries, and records partial entries
before attempting liquidation. Durable client-order intents allow uncertain
submissions to be reconciled after restart without submitting another buy.
Unresolved entries block new risk; existing positions continue through exit
monitoring. The status API exposes `pending_entry_count` and
`entry_recovery_pending`. Afternoon stock exit levels survive empty scans and
are discarded when their Eastern-time session changes.

The [broker documentation](https://docs.alpaca.markets/us/docs/orders-at-alpaca)
states that bracket exit orders become active after the entry completes; a
partial entry therefore needs explicit recovery. Recovery uses Alpaca's
[client-order lookup](https://docs.alpaca.markets/us/reference/getorderbyclientorderid).
The existing broker/ledger quantity mismatch predates the new durable intents:
**deployment alone will not repair it**. Reconcile the broker holding, recorded
executions, ledger quantity and protective-order coverage before relying on the
dashboard. No orders or production records were changed during this work.

Final verification: **200 offline tests passed** using `python -m pytest tests`.
Coverage includes strategy selection, causal simulation, risk sizing, canceled
partial fills, restart recovery, aggregate exit pricing, ledger migrations,
session-aware swing exits, and dashboard recovery status.

Run the installed selection policy with its expanding three-fold evaluation:

```powershell
.venv\Scripts\python.exe backtest.py --stocks-only --cache-date 20260903 --policy high-win-rate --report reports/high-win-rate-walk-forward-20260915.json
```

This CLI policy compares both enabled and disabled ATR gates and differs from the seven-candidate diagnostic above. Its report records every candidate's training acceptance or rejection and each frozen next-block choice. It never changes the running configuration.

Reproduce the fixed diagnostic comparison:

```powershell
.venv\Scripts\python.exe reports/research_current_policy_20260915.py 20260903
```

The earlier [legacy report](research-win-rate-grid-20260903-20260915.json) tested **intraday momentum only, mandatory end-of-day liquidation, swing disabled, and ATR multiplier 1.0**. It is explicitly labeled legacy and does not describe the deployed overnight/swing strategy. Its results must not be used as current-policy evidence.

The corrected simulator uses completed signals, next-open entries, entry-bar bracket protection, causal daily swing features, configured risk sizing, slippage, sell fees, and terminal liquidation costs. Historical earnings exclusions are unavailable, the universe is static, and these histories have already been used for research. The results do not establish future profitability. Fresh paper results are required before promotion; extending already researched history merely to clear the sample threshold would not create independent validation.
