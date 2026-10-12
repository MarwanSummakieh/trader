# Strategy and execution-cost review — October 12, 2026

The fresh diagnostic does **not** justify a more aggressive strategy or larger allocation. Both fixed stock variants lost money after modeled costs on the new September–October window. The existing crypto breakout changed from a simulated **+12.99% without crypto commissions to −7.14% with a 0.25% taker commission on each side**. The concrete improvement is more faithful cost accounting and risk sizing, alongside the separately documented broker/account reconciliation changes.

No broker orders were submitted by this research, no production database was modified, and entry/exit strategy parameters were not retuned after inspecting this new window.

## Fresh, frozen-rule diagnostic

Downloaded October 12 Yahoo 5-minute bars and two years of daily context into separate `cache/*_59d_20261012.pkl` files. All **61 stocks and 13 crypto symbols** in the existing universe had usable data; no requested symbols were missing. Signals use completed bars and strictly earlier daily context. Trades start flat on September 4, after the September 3 cache used in prior research. The current partial October 12 Eastern-time day is excluded.

The comparison was fixed before inspecting these prices: the existing stock **3R** target versus the **1R** target previously selected on earlier training data; and the existing **3R crypto breakout** with zero versus 0.25% explicit simulated commissions per side. This run performed no parameter grid or new selection. R is the initial entry-to-stop price distance.

| Fixed path | Window | Trades | Net win rate | Simulated return | Profit factor | Maximum drawdown |
|---|---|---:|---:|---:|---:|---:|
| Stocks, existing 3R | Sep 4–Oct 9 | 31 | 51.61% | −0.46% | 0.88 | −2.05% |
| Stocks, previously selected 1R | Sep 4–Oct 9 | 33 | 57.58% | −0.29% | 0.92 | −1.40% |
| Crypto, legacy omitted commissions | Sep 4–Oct 11 | 282 | 43.62% | +12.99% | 1.25 | −9.41% |
| Crypto, explicit 25 bps taker each side | Sep 4–Oct 11 | 289 | 38.41% | −7.14% | 0.87 | −14.32% |

Stock paths start at $10,000; crypto paths start at $1,000 in a separate instance with a 100% crypto capital allowance. All retain 1x leverage, a 0.5% modeled loss budget per trade, a 2.5% aggregate initial-risk budget, and 0.1% adverse fill slippage per side. Actual gaps and fills can exceed stop budgets. Profit factor is winning-trade net profits divided by the absolute net losses.

Costs affect cash, risk-sized quantities and later entries, so the crypto paths have different trade counts. The commission-inclusive crypto run charged **$184.04** in explicit modeled entry/exit commissions. It is not obtained by simply subtracting a fixed fee from the old return.

The 1R stock variant loses less in this window, but it still loses money, has fewer than 50 test trades, and has profit factor below 1. The swing component supplied 21 trades and approximately −$53 to −$55 in both stock paths; momentum contributed only 10–12 trades. Three positions in each stock path were liquidated at the end of the test. These observations do not establish that momentum should replace swing, that 1R is superior, or that either strategy is ready for increased risk.

Results, per-strategy metrics, complete parameters, cache hashes, source hashes and exact coverage are in [forward-diagnostic-20261012.json](forward-diagnostic-20261012.json). Code hashes were unchanged during the recorded run. This is a short forward historical diagnostic, **not** a live prospective execution test. The static present-day universe, vendor feed, terminal liquidation convention, missing historical earnings exclusions and correlated trades limit inference.

## What the prior research actually supports

The September 15 expanding three-fold stock policy selected 1R using earlier data and reported 36 test trades, +2.18% return and 72.22% wins, versus the 3R baseline's +1.81%. Twelve of the selected path's 36 exits were forced fold-boundary liquidations. It failed its own minimum of 50 subsequent test trades. The new fixed-rule window above does not confirm profitability.

The September 6 crypto selector underperformed the existing rule: −0.98% versus +13.93% across the chronological test blocks. Those results omitted crypto commissions. Reusing the already inspected September history to try more thresholds would not create independent validation. The methodological concern is consistent with [Bailey, Borwein, López de Prado and Zhu, *The Probability of Backtest Overfitting*](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf): repeated searches can select apparent historical winners that fail later.

An additional friction diagnostic on that old September cache is retained in [friction-sensitivity-20261012.json](friction-sensitivity-20261012.json). The fixed crypto rule returned +11.11% at 10 bps adverse fills per side, +2.66% at a 35 bps proxy, and −0.99% at 50 bps. These are previously researched prices, with a single final liquidation rather than the old report's three fold liquidations. The 35 bps proxy combines roughly 10 bps slippage and 25 bps commission through fill prices; the fresh test above uses separate commissions and is the primary cost comparison.

## Primary-source strategy research and next experiments

| Evidence | Appropriate implication for this bot | Limit |
|---|---|---|
| [Moskowitz, Ooi and Pedersen, *Time Series Momentum*](https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf) finds return persistence at one-to-twelve-month horizons across 58 liquid futures. | A slower daily trend strategy is a reasonable future challenger; reducing turnover may reduce fee drag. | This does not validate five-minute single-stock EMA/ADX thresholds, an eight-hour crypto breakout or RSI(2) swing entries. |
| [Liu and Tsyvinski, *Risks and Returns of Cryptocurrency*](https://www.nber.org/papers/w24877) documents time-series momentum and investor-attention predictors in Bitcoin, Ripple and Ethereum. | Retain momentum as a research family, with cost-aware testing and explicit BTC/regime assumptions. | The historical assets, horizons and market structure differ. It is not evidence that this bot's exact breakout parameters earn net profits today. |
| [Moreira and Muir, *Volatility Managed Portfolios*](https://www.nber.org/papers/w22208) studies lower exposure during high-volatility periods in factor portfolios. | Test portfolio volatility scaling as a risk-management challenger while retaining hard per-trade and aggregate limits. | Its evidence does not establish this bot's ATR entry gate or promise a return improvement. |
| [Daniel and Moskowitz, *Momentum Crashes*](https://www.nber.org/papers/w20439) identifies momentum losses around volatile market rebounds after declines. | Include bear markets, rebounds and portfolio concentration in later validation. | Their long/short momentum portfolio differs from this long-only bot; the paper's crash behavior cannot be transferred mechanically. |

The next useful research sequence is to freeze one low-turnover challenger before collecting later data; compare it to cash and the unchanged baseline with explicit venue costs; then evaluate regime exposure, drawdown and net expectancy. A higher winning percentage by itself is insufficient. Marketable limit orders can still be takers, so replacing market orders with marketable limits does not automatically earn maker fees. [Alpaca crypto fees](https://docs.alpaca.markets/us/docs/crypto-fees).

No new alpha defaults are promoted here. Increasing allocation, loosening risk caps or enabling leverage is unsupported by the fresh results. An automatic disable/enable policy would itself need an explicit design and later evaluation; this report does not silently add one.

## Implemented cost-accounting improvement

`CRYPTO_TAKER_FEE_PCT` now defaults to **0.0025**, separate from `FEE_SLIPPAGE_PCT`. The reference is Alpaca's currently published taker tier below $100,000 rolling 30-day crypto volume. Actual fees depend on venue, order type and tier. The bot's crypto instance still uses **SimBroker**; this setting models a conservative venue benchmark and does not route crypto orders to Alpaca. Alpaca settles fees in the received asset/currency; this simulation uses USD-equivalent notional commission, rather than reconstructing actual settlement. [Alpaca crypto fees](https://docs.alpaca.markets/us/docs/crypto-fees).

New simulated crypto trades persist their entry-time fee rate and entry commission. Cash debits the entry fee immediately, exits add a separate commission, and realized PnL deducts each exactly once. Open equity combines that debited capital with gross price-change PnL, avoiding a second entry-fee debit. Sizing and aggregate risk reservations include both commissions. Fill prices and initial price risk remain distinct from commissions. A restart or later configuration change retains the trade's original fee assumptions. Legacy rows migrate with zero fees/rate so their historical assumptions are preserved rather than retroactively rewritten. Confirmed closes cannot be overwritten by a second ledger connection.

Focused tests cover commission validation, immediate cash debit, simulator/ledger agreement, stop-budget conservation, restart/configuration changes, legacy migration and concurrent-close immutability. The model does not include market impact, funding or every account-specific charge. Stock regulatory rates retain the prior report assumptions for comparability and require date-specific configuration for precise fee reconstruction.

Paper fills are also an approximation: Alpaca documents omitted latency slippage, queue position, market impact and regulatory fees, and may randomly partially fill eligible orders. Broker execution recovery and reconciliation therefore matter independently of historical alpha. [Alpaca paper-trading specification](https://docs.alpaca.markets/us/docs/paper-trading). Yahoo bars and broker quotes may differ; Alpaca also distinguishes single-exchange IEX from consolidated SIP data. [Alpaca market-data FAQ](https://docs.alpaca.markets/us/docs/market-data-faq).

## Reproduction

Run from the repository with its Python environment. These scripts import no broker or ledger. Both default to reading only their exact dated caches and fail if required October data are missing. The forward script's optional `--refresh` explicitly downloads from Yahoo and is accepted only on October 12, 2026 ET, so a later rerun cannot silently mix acquisition dates. Exact reproduction requires the recorded cache and source hashes.

```powershell
.venv\Scripts\python.exe reports/research_forward_20261012.py
.venv\Scripts\python.exe reports/research_friction_20261012.py
.venv\Scripts\python.exe -m pytest tests/test_fees.py tests/test_strategy_risk.py tests/test_backtest_sim.py tests/test_ledger.py tests/test_win_rate_policy.py
```

Sources were checked October 12, 2026. Changes to strategy candidates after inspecting this window require later fresh data; this window must not be relabeled as an untouched holdout in future research.
