# Trader

A trading research and execution bot with monthly ETF rotation on
[Alpaca](https://alpaca.markets) paper trading, a live web dashboard, and
historical and prospective strategy comparisons. Legacy momentum and swing
rules remain available as a separate execution mode.
A second, independent instance trades crypto 24/7
with its own $1,000 ledger on the internal fill simulator.

## Monthly ETF paper strategy (2026-10-12)

The stock Docker service selects `STOCK_STRATEGY=monthly_rotation`. It ranks
`SPY`, `QQQ`, `IWM`, `EFA`, `EEM`, `TLT`, `IEF`, `GLD`, and `DBC` by their
six-month adjusted return through the last completed month. Up to three
positive-momentum ETFs receive one-third of the sleeve each; negative or
unfilled slots remain in cash. Signals exclude the current month and require
a complete exchange-session history for every constituent.

The paper sleeve starts with **$10,000**, uses **no leverage**, and caps each
ETF at **one-third at rebalance**. Weights can drift between rebalances.
Whole-share sizing, a conservative liquidation-fee reserve and a
purchase-price buffer leave some residual cash. These details make prospective
fills differ from the fractional historical model.
This is a distinct allocation profile from the legacy bot's 15% position cap
and stop-risk budgets. It exits and changes positions through monthly
rebalancing; **it has no stop-loss, profit target, or trailing-stop overlay**.

Orders use Alpaca quotes at most 90 seconds old, spreads at most 2%, and
whole-share IOC limit orders during the broker's regular session. Sizing
reserves a 1% price buffer; the executable purchase limit is additionally
bounded by the frozen plan and the current ask plus 0.5%. A separate durable
book records intent before submission and tracks confirmed cumulative fills,
including partial fills. Uncertain submissions are recovered by their stable
client ID across restarts. Unknown account state, unmanaged orders, or
conflicting ETF ownership pause execution. The executor never adopts or sells
someone else's holdings and rejects every real-money endpoint, even if
`ALPACA_ALLOW_LIVE=1` is set.

BBC and Alpaca news supply an experimental current-news guard. The provider
context is cached for five minutes; unavailable context or a detected risk
event blocks new purchases while pending-fill reconciliation and planned
sales continue. Recent publication evidence means at most 72 hours old for
Alpaca/Benzinga and 48 hours for BBC World; a qualifying headline pauses buys
for six hours from publication. This guard has **not been historically backtested** and is
not included in the reported strategy returns. It does not predict news or
guarantee protection from losses.

The new book is `/app/data/rotation.db` in Docker. The former stock
`ledger.db` remains preserved as historical evidence. The dashboard shows
full Alpaca equity and holdings separately from rotation sleeve cash, equity
and realized P&L. New strategy returns come only from its confirmed fills;
old intraday profits are not attributed to rotation.

Read the [annual chronological cross-validation](reports/daily-cross-validation-20261012.md)
for all four ETF and six stock candidates, eight yearly folds, allocation
sensitivity, and 10/25/50 basis-point cost scenarios. Six-month/top-three was
selected using each fold's preceding history. Its lower historical drawdown
does not establish the highest net return: full-allocation SPY and QQQ had
higher compounded returns over the stitched test years. All this history has
already been examined. The authorized paper trial collects new evidence;
historical profits are not a future-profit promise.

```dotenv
BROKER=alpaca
ALPACA_BASE_URL=https://paper-api.alpaca.markets
ALPACA_ALLOW_LIVE=0
ENABLE_STOCKS=1
ENABLE_CRYPTO=0
STOCK_STRATEGY=monthly_rotation
STARTING_CAPITAL=10000
LEVERAGE=1.0
ROTATION_DB_PATH=cache/paper-rotation/rotation.db
ROTATION_LOOKBACK_MONTHS=6
ROTATION_TOP_N=3
ROTATION_POSITION_CAP=0.3333333333333333
```

Supply the existing paper API key and secret through the untracked `.env`.
`python paper_rotation.py plan` reads market/account data and writes a separate
profile/heartbeat without submitting orders. `status` observes execution
state; `once` submits at most one new order intent; `run` keeps reconciling
and executing. `python main.py` dispatches to `run` in rotation mode.
Run only one stock writer on the account. The book and immutable profile
must survive restarts; changing a frozen profile requires deliberate review.

## Account reconciliation and costs (2026-10-12)

With `BROKER=alpaca`, the stock dashboard now reads equity, cash, buying power,
holdings and marks from Alpaca. The configured bot allocation and its realized
ledger P&L remain separately labeled; a $10,000 strategy allocation is separate
from the full paper account balance. The crypto dashboard remains an independent
internal simulation. Account changes since the previous close use Alpaca's
`equity - last_equity`, rather than adding all open gains to today's realized P&L.

Before placing new entries, the bot checks the complete broker account against
the ledger. Unknown API state, missing or untracked positions, differing share
quantities or entry costs, unresolved entries and external open orders block
new entries. Existing holdings are never imported, sold or assigned simulated
exit prices just to make the books agree. Position sizing stays within the
configured allocation and available broker cash; a larger Alpaca account does
not enlarge the bot's allocation.

The October account diagnosis found an omitted canceled-entry partial fill
and a later sale that the old ledger did not reconcile. The private diagnostic
is retained locally and excluded from this public repository. Correcting that
history requires verified fill allocation; replacing dashboard calculations
alone does not repair old ledger records.

Crypto simulations now charge configurable entry and exit commissions in
addition to spread/slippage. `CRYPTO_TAKER_FEE_PCT=0.0025` is the default
low-volume Alpaca taker benchmark; crypto orders still execute internally.
Each new trade stores its rate and fees, so changing the configuration does
not rewrite existing trades. Legacy records keep their original zero commission
assumption. Earlier crypto performance reports therefore need recalculation.
Read the [October strategy review](reports/strategy-review-20261012.md) for
cost sensitivity, fresh holdout results and promotion criteria.

Deploy both stock bot and dashboard from the same tested
`2026-10-12-paper-rotation` release; preserve all persistent databases and
review account reconciliation after startup. See [deployment](DEPLOY.md).

## High-win-rate policy (2026-09-15)

The [research policy](policies/high-win-rate.json) ranks net win rates using a
95% Wilson lower bound. Each training candidate must have at least 50 trades,
55% winning trades after costs, profit factor of 1.2, positive net profit, and
drawdown of at most 5%. It tests targets from 0.5R to 3R with the momentum
volatility gate on and off, keeping ADX and trailing settings fixed. Selection
uses earlier dates only; an unqualified test block stays in cash. Cash has no win rate.

```bash
python backtest.py --stocks-only --policy high-win-rate --cache-date 20260903 --report reports/high-win-rate.json
```

The policy produces a report; it does not submit orders or automatically change
broker settings. A high win rate can still lose money. Read the
[evaluation and execution diagnosis](reports/high-win-rate-policy.md) before
using a replacement strategy. Previously recorded backtest claims below require
recalculation with the September 15 simulator corrections.

The execution corrections restore risk-based sizing for momentum and swing
trades, preserve initial stop risk in the ledger, track canceled orders with
partial fills, retry their liquidation across restarts, and check positions
before scanning for new entries. These changes require deployment; they do not
retroactively reconcile an existing broker/ledger quantity mismatch.

**🔴 Live:** [trader.marwansummakieh.me](https://trader.marwansummakieh.me)
(stocks) · [/crypto](https://trader.marwansummakieh.me/crypto) (crypto)

The rotation executor is restricted to the existing **paper** account.
Paper fills and historical simulations do not establish future returns.

## Legacy momentum and swing mode

The following intraday rules apply only to `STOCK_STRATEGY=legacy`; they do
not run alongside monthly rotation in the stock process. Historical claims
below must be read with the later cost diagnostics and cross-validation.

Every 5 minutes during market hours the bot scans a ~60-symbol universe of
liquid US stocks and enters positions that pass a backtest-validated momentum
rule:

- intraday EMA stack aligned (price > EMA9 > EMA21)
- daily ADX > 30 (trending, not chopping)
- RSI in [55, 70) — momentum, not blow-off
- price above its daily EMA50 (regime gate)
- enough intraday volatility that the ATR sets the stop, not the 2% floor
  (volatility gate — in dead tape the bot deliberately sits flat, sometimes
  for days, rather than churn scratch trades with no reachable target)
- no entries after 12:00 ET, no entries on earnings reaction days

Exits are ATR-anchored stops with a 3R take-profit and an R-based trailing
stop, all resting **server-side at the broker** as a GTC bracket order — so
stops fire even if the bot process dies. Since 2026-09-03 stock positions
are **held overnight** until the stop, target or trail fires (the old
15:45 flatten is available via `EOD_CLOSE_STOCKS=1`): with days of runway
the 3R target is actually reachable, which turned the July–August churn of
end-of-day scratches back into a positive expectancy in backtests.

A second stock entry family runs alongside momentum: a **swing pullback**
(Connors RSI(2) < 5 on the prior daily close, above the 200-day SMA),
entered in the first 30 minutes, held until the price is back above its
5-day average at the session end (or 10 sessions), with a 10% disaster
stop and 10% sizing. On two years of daily bars it earned ~+0.12R per
trade (R = 10%) with a 68% win rate, and it was the only tested rule still
positive in the dead-volatility summer of 2026.

Legacy simulations model per-side spread/slippage and estimated sell-side
SEC and FINRA TAF fees. Later cost and walk-forward diagnostics qualify earlier
results; the research notes and rejected candidates are recorded in
[config.py](config.py), [CHANGELOG.md](CHANGELOG.md), and the October reports.

The bot runs as **one instance per asset class**, each with its own ledger
and capital: the stock instance ($10k, Alpaca bracket orders, session hours)
and a crypto instance ($1k, internal simulator — Alpaca has no crypto
bracket support — scanning 24/7). `ENABLE_STOCKS` / `ENABLE_CRYPTO` select
what an instance trades.

The **crypto instance** trades its own rule, a regime-gated 8-hour
breakout: enter only when a coin's last completed 5-minute close breaks its
prior 8-hour high on above-average volume while **both** the coin and BTC
are above their daily EMA50s. Full disclosure: in a research window where
every universe coin fell 45–80%, *no* long-only crypto rule validated
positive — this one was adopted because its gates keep the instance nearly
flat outside confirmed uptrends (~2% max backtest drawdown vs ~8% steady
bleed for the old rule). Its edge is unproven; the $1k instance exists to
collect live evidence. The research notes live in [config.py](config.py)
and [CHANGELOG.md](CHANGELOG.md).

| Component | Role |
|---|---|
| Intraday trend | Closing price > EMA(9) > EMA(21) |
| Daily trend strength | ADX(14) > 30 |
| Intraday momentum | 55 <= RSI(14) < 70 |
| Daily price regime | Closing price > daily EMA(50) |
| Intraday volatility | 1.5 x ATR(14) > 0.02 x closing price |
| Price | At least USD 5 |
| Liquidity | Prior 20-session mean volume of at least 500,000 shares |
| Entry time | During the equity session and before 12:00 US Eastern |
| Earnings | Outside the configured earnings-reaction window |

If `EOD_CLOSE_STOCKS=1`, the legacy process requests liquidation from 15:45 US
Eastern and retries failed requests. The default holds positions overnight.
Neither setting guarantees an executed close. The composite technical score
orders eligible candidates but is not an entry threshold.

### 1.2 Cryptocurrency breakout

The cryptocurrency process evaluates signals continuously. Entry requires the
completed five-minute close to exceed the maximum high of the preceding 96 bars,
corresponding to eight hours. The current bar is excluded from that reference
interval. Bar volume must be at least 1.2 times its 20-bar rolling mean, which
includes the completed signal bar.

The asset price must exceed its prior daily EMA(50). By default, Bitcoin must
also exceed its own prior daily EMA(50); unavailable Bitcoin context prevents
entry. Cryptocurrency positions have no equity-session cutoff or scheduled
end-of-day liquidation.

### 1.3 Stops, targets, and position sizing

For signal price `P` and intraday average true range `ATR`, stop distance `d`,
initial stop level `S`, and target level `T` are:

```text
d = max(1.5 x ATR, 0.02 x P)
S = P - d
T = P + 3d
```

After execution at price `E`, initial risk per unit is `R = E - S`. This value
is stored independently of subsequent stop adjustments. Once the observed gain
reaches `1.5R`, the trailing stop may increase to `price - 1.5R`. Stops cannot
be lowered. Older records without stored initial risk retain the legacy
target-based approximation.

Legacy sizing limits are 15% of capital committed per position, 0.5% of capital
in estimated initial downside per trade, and 2.5% in aggregate reserved downside.
Capital is defined as starting capital plus realized profit or loss. Estimated
downside includes exit slippage and applicable equity sell fees. Open positions
reserve their initial downside after trailing-stop adjustments. Quantity is
also constrained by available capital; at most eight positions may coexist.

Default simulated leverage is one. A separate allocation limit applies to
cryptocurrencies. The risk fractions are configurable constraints rather than
empirically estimated optimal allocations. Gaps and unexpected fills can produce
losses above these limits. The Alpaca adapter rounds quantities down to whole
shares; the historical simulator permits fractional quantities.

## 2. Evaluation methodology

### 2.1 Data and execution assumptions

Historical evaluation uses five-minute OHLCV bars and daily context obtained
through `yfinance`. Downloads are cached locally. Snapshot filenames record
the requested period and acquisition date; reports record actual timestamps
and per-symbol coverage.

The simulator applies the following sequence:

1. Evaluate existing positions for opening gaps and scheduled liquidation.
2. Fill eligible signals from the preceding completed bar at the next bar's
   opening price, adjusted for slippage.
3. Evaluate intrabar stops and targets, including those on the entry bar.
4. Update trailing stops from closing prices for subsequent bars.

When stop and target are both reached within a bar and their order cannot be
inferred from the opening price, the stop is assumed to execute first. Capital
released by an intrabar exit cannot fund an entry at that bar's earlier open.
The equity series includes final liquidation costs, and daily returns include
the first evaluation day.

The default spread and slippage allowance is 0.1% per side. Equity sales also
incur configured SEC and FINRA TAF estimates. Cryptocurrency simulation excludes
these equity-specific fees. Venue commissions, funding, market impact, and
broker-specific fee rounding are not represented. Recorded fee parameters are
research assumptions rather than a date-specific reconstruction of charges.

### 2.2 Chronological parameter selection

The `--walk-forward` procedure uses the first half of available dates for
initial training and divides the remaining dates into three successive,
non-overlapping test blocks. Training expands before each block. Selection
maximizes training-period net return subject to at least 20 completed trades,
positive aggregate profit after modeled costs, and drawdown no greater than 10%.

If no candidate qualifies, the procedure holds cash for the next block.
Parameters are fixed before that block is evaluated. All comparison paths
liquidate at block boundaries, include the associated costs, and compound
capital between blocks. The default search evaluates nine equity combinations
of ADX threshold and target multiple, or three cryptocurrency target multiples.

Reports compare the selection procedure with the existing entry rule under
risk-limited and fixed-notional sizing. Evaluation does not modify execution
settings. Chronological separation does not eliminate selection bias from
repeated research on the same history. Bailey et al. (2017) examine this problem
in investment backtesting; the present implementation does not estimate their
probability of backtest overfitting statistic.

## 3. Recorded results and limitations

The 2026-09-03 snapshot contains 61 equity symbols and 13 cryptocurrency symbols.
Equity source coverage extends from 2026-06-11 to 2026-09-03; cryptocurrency
coverage extends from 2026-07-06 to 2026-09-03. Both datasets include a partial
final session. Starting capital is USD 10,000 for equities and USD 1,000 for
cryptocurrencies.

The following values summarize the concatenated test blocks. Drawdowns are
signed percentage changes from preceding equity peaks.

| Asset class | Evaluation path | Test trades | Test return | Maximum drawdown |
|---|---|---:|---:|---:|
| Equities | Existing rule, risk-limited sizing | 1 | -0.35% | -0.66% |
| Equities | Existing rule, fixed sizing | 1 | -0.35% | -0.66% |
| Equities | Parameter selection or cash | 0 | 0.00% | 0.00% |
| Cryptocurrencies | Existing rule, risk-limited sizing | 132 | +13.93% | -12.01% |
| Cryptocurrencies | Existing rule, fixed sizing | 132 | +13.93% | -12.01% |
| Cryptocurrencies | Parameter selection or cash | 42 | -0.98% | -9.37% |

The equity selection procedure held cash throughout the test period. A single
baseline equity trade is insufficient for statistical inference. Cryptocurrency
parameter selection underperformed the existing rule in this experiment. Risk
limits did not bind on the baseline test trades; the identical results do not
establish a performance benefit from risk-limited sizing.

Full parameters, interval boundaries, and coverage appear in the
[equity report](reports/stocks-walk-forward-20260903.json),
[cryptocurrency report](reports/crypto-walk-forward-20260903.json), and
[research note](reports/strategy-review.md).

The static symbol universe does not eliminate survivorship bias. Historical
earnings exclusions used by the execution process are not reproduced from the
OHLCV cache. Fractional simulated quantities and bar-level fills differ from
whole-share broker execution and its order lifecycle. The data were previously
examined during strategy development and are not an independent, previously
unexamined holdout.

Reported returns do not establish statistical significance, implementation
capacity, or prospective profitability. Research figures recorded before the
simulator corrections of 2026-09-06 require recomputation before comparison
with the present results.

## 4. Software architecture

| Component | Function |
|---|---|
| [main.py](main.py) | Process lifecycle, scanning, and position monitoring |
| [paper_rotation.py](paper_rotation.py) | Monthly Alpaca paper lifecycle and frozen profile |
| [src/strategies.py](src/strategies.py) | Shared causal ETF selection rules |
| [src/rotation_execution.py](src/rotation_execution.py) | Durable IOC intents, fills and sleeve ownership |
| [src/rotation_dashboard.py](src/rotation_dashboard.py) | Read-only rotation and full-account dashboard views |
| [src/analyzer.py](src/analyzer.py) | Indicator estimation and proposed trade levels |
| [src/scanner.py](src/scanner.py) | Universe evaluation and candidate filtering |
| [src/risk.py](src/risk.py) | Shared position-sizing constraints |
| [src/portfolio.py](src/portfolio.py) | Position accounting and exit management |
| [src/broker.py](src/broker.py) | Internal simulation and Alpaca adapters |
| [src/ledger.py](src/ledger.py) | SQLite transaction records and schema migration |
| [src/backtest.py](src/backtest.py) | Historical simulation and performance metrics |
| [src/validation.py](src/validation.py) | Expanding-window parameter selection |
| [backtest.py](backtest.py) | Evaluation command-line interface |
| [server.py](server.py) | FastAPI dashboard for both ledgers |
| [close_all.py](close_all.py) | Internal simulator liquidation only |

Local configuration defaults to the legacy simulator unless overridden; the
supplied NAS Compose stock service selects Alpaca paper rotation. The legacy
Alpaca adapter supports equity brackets. The rotation adapter rejects live
endpoints unconditionally. Cryptocurrency execution uses the internal simulator.

Dashboard addresses: [equities](https://trader.marwansummakieh.me) and
[cryptocurrencies](https://trader.marwansummakieh.me/crypto).

## 5. Reproducibility and operation

### 5.1 Environment

Python 3.11 or later is required:

```bash
git clone https://github.com/MarwanSummakieh/trader.git
cd trader
python -m venv .venv
```

Activate the environment with `.venv\Scripts\Activate.ps1` in PowerShell or
`source .venv/bin/activate` in a POSIX shell, then install dependencies:

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

Dependency files specify lower version bounds. Exact replication across machines
additionally requires recording the installed package versions.

### 5.2 Configuration and processes

Configuration is read from environment variables and an optional, untracked
`.env` file in the repository root. An internal legacy simulation configuration is:

```dotenv
BROKER=paper
STOCK_STRATEGY=legacy
ENABLE_STOCKS=1
ENABLE_CRYPTO=0
STARTING_CAPITAL=10000
DB_PATH=ledger.db
POSITION_SIZE_PCT=0.15
RISK_PER_TRADE_PCT=0.005
MAX_PORTFOLIO_RISK_PCT=0.025
LEVERAGE=1.0
```

For Alpaca paper execution, set `BROKER=alpaca` and provide `ALPACA_API_KEY`
and `ALPACA_SECRET_KEY`. Credentials are excluded from source control and the
Docker build context. Setting an individual risk fraction to zero disables that
constraint.

Run the equity process and dashboard in separate activated terminals:

```bash
python main.py
python server.py
```

The local dashboard is available at [localhost:5000](http://localhost:5000).
Run an independent cryptocurrency process in a separate PowerShell session:

```powershell
$env:ENABLE_STOCKS = '0'
$env:ENABLE_CRYPTO = '1'
$env:BROKER = 'paper'
$env:DB_PATH = 'ledger-crypto.db'
$env:STARTING_CAPITAL = '1000'
$env:CRYPTO_MAX_CAPITAL_PCT = '1.0'
python main.py
```

These assignments persist for the lifetime of that shell. In legacy mode, use
`python main.py --scan-once` for a single scan and `python main.py --stats`
for ledger statistics. `python close_all.py` winds down internal simulator
positions only; it refuses Alpaca mode rather than recording invented fills.

### 5.3 Historical evaluation

Evaluate the legacy intraday equity configuration or run parameter selection:

```bash
python backtest.py --stocks-only
python backtest.py --stocks-only --walk-forward --report reports/stocks.json
```

Reproduce the recorded equity experiment from an existing local snapshot:

```bash
python backtest.py --stocks-only --cache-date 20260903 --walk-forward --report reports/stocks-reproduced.json
```

For the cryptocurrency experiment, use a separate PowerShell session:

```powershell
$env:STARTING_CAPITAL = '1000'
$env:CRYPTO_MAX_CAPITAL_PCT = '1.0'
python backtest.py --crypto-only --cache-date 20260903 --walk-forward --report reports/crypto-reproduced.json
```

The cache is excluded from version control and must already exist for offline
reproduction. Pickle files should be loaded only from trusted sources. Parameter
values and coverage should be compared with the recorded JSON reports.
`--sweep` reports in-sample rankings; `--folds`, `--min-trades`, and
`--max-drawdown` configure chronological evaluation. The CLI otherwise follows
`ENABLE_STOCKS` and `ENABLE_CRYPTO`.

### 5.4 Prospective comparison

The initial October 12 return-focused review evaluates ten bounded daily
strategy candidates against net-cost benchmarks. It retained the existing
defaults at that research stage; the later authorized paper trial explicitly
selects monthly rotation. Read the [initial findings](reports/return-focused-review-20261012.md)
alongside the [subsequent cross-validation](reports/daily-cross-validation-20261012.md).
A separate future-only virtual comparison tracks fixed ETF rotation, SPY and
QQQ with full and capped allocations; it never opens the trading ledger or
connects to a broker:

```bash
python shadow_strategy.py init
python shadow_strategy.py status
python shadow_strategy.py update --refresh
```

Initialization starts tomorrow ET and refuses existing state. The journal is
stored in ignored `cache/rotation-shadow/state.json`; each track uses its own
hypothetical $10,000. Updates require complete exchange-session data and retain
earlier marks. A code or calendar-version change requires a new future book.
These shadow commands do not schedule updates or change broker execution.
Their hypothetical tracks are separate from the executable paper sleeve.

### 5.5 Verification

```bash
python -m pytest
```

Run the complete offline suite before publishing or deploying. Coverage includes entry
conditions, sizing, execution timing, fees, trailing stops, ledger migration,
account reconciliation, chronological selection, prospective paper-book
integrity, exchange calendars, rotation ownership and dashboard isolation.
Passing these tests establishes
consistency with tested software contracts; it does not establish an economic
advantage.

### 5.6 Container deployment

```bash
docker compose up -d --build
```

The supplied Compose configuration defines paper ETF and simulated cryptocurrency processes,
a dashboard on port 5000, and a Cloudflare tunnel service. The tunnel requires
`CF_TUNNEL_TOKEN` when used. Each trading process uses a separate database in
the persistent `trader_data` volume. Rotation also preserves its frozen profile,
heartbeat and monthly signal cache beside `rotation.db`. Container replacement preserves records
when that volume is retained. Registry-based deployment is documented in
[DEPLOY.md](DEPLOY.md).

## References

Bailey, D. H., Borwein, J. M., López de Prado, M., and Zhu, Q. J. (2017).
The probability of backtest overfitting. *Journal of Computational Finance*,
20(4), 39–69. [doi:10.21314/JCF.2016.322](https://doi.org/10.21314/JCF.2016.322).
[Open-access record](https://escholarship.org/uc/item/4w1110bb).
