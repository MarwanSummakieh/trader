# Patch Notes

## 2026-12-07 — Sleeve unblock: December exit, news window, status banner

- **December's exit to cash.** All nine rotation ETFs closed November with a
  negative six-month return, so the sleeve sells EEM, QQQ and SPY and holds
  cash. The NAS was still on the 2026-10-12 build, whose 90-second/2% quote
  check failed on EEM every cycle (`Fresh, valid broker quote is required`),
  so no sell was ever placed. The quote fix from the 2026-11-15 notes covers
  it; a regression test now replays this exact month (thin quote on a
  holding, news feed down, all-cash target). Pull this image to deploy it.
- **Fixed: the Alpaca/Benzinga news source always read as down.** Benzinga
  has nearly stopped tagging the sleeve's ETFs (no SPY, EEM, GLD or IWM
  story in the 30 days to 7 December; one for QQQ, four for TLT), so every
  symbol query came back empty, reported "No publication evidence" and
  paused every buy. An empty answer now triggers one unfiltered request for
  a single story: if the feed is live and fresh, the source counts as
  available with the note "live, no stories on these funds"; a dead or stale
  feed still pauses buys. The probe story is never treated as a headline.
  The request also spans the full 72 hours the staleness rule allows (it was
  24). News policy is now `paper-news-context-v2-20261207`.
- **Fixed: "Account needs reconciliation" for a paused runner.** The banner
  said this for any issue. It now says *trading on hold* when the broker and
  the sleeve still agree (runner blocked, order in flight, stale heartbeat)
  and keeps *needs reconciliation* for real disagreements (shares, cost,
  account, unknown orders). `/api/status` reports these as `on_hold` and
  `mismatch`; `entry_blocked` is unchanged.
- **Fixed: fresh quotes judged as future-dated.** The plan builder checked
  each quote's age against the time its cycle *began*. After a restart the
  news and market-monitor fetches took long enough that a brand-new SPY quote
  read as "-11s old" and the cycle blocked. Prices are now judged when they
  arrive, the same way order limits already were.
- The sleeve's account line shows sleeve equity against its allocation and
  the whole Alpaca account's equity, instead of "broker minus ledger equity",
  which only measured the money outside the sleeve.

## 2026-12-07 — Forex week on the dashboard, refreshed design

- **Added `/forex`** to the dashboard. The paper forex experiment
  (`experiments/forex_week`) runs on another machine and already uploaded its
  page after every one-minute tick; the server had no endpoint to receive it
  (`HTTP 405` in the experiment's `publish.log`). `PUT /api/forex/page` now
  stores it beside the ledgers, `GET /api/forex/status` reports its age, and
  the site frames it under a third "Forex" tab, restyled to match and
  replaced without a flash when a new upload arrives.
- Uploads need `FOREX_PUBLISH_TOKEN` in the server's `.env`, equal to the
  publisher's token file. Without it every upload is refused. The uploaded
  page is only ever served sandboxed (own origin, no network access), so the
  token changes what `/forex` shows and nothing else.
- **Dashboard redesign.** Same data and layout order, calmer look: flat dark
  surface, one type family, sentence-case labels, five key-figure tiles in a
  row, the market monitor as labelled rows instead of a paragraph, and a
  header that wraps cleanly on phones. Collapsible panels and the selected
  tab are remembered per browser.
- `experiments/` is excluded from the Docker image.

## 2026-12-02 — Social pulse

- **Added a social pulse** to the market monitor: distinct authors per ticker
  in new posts from four investing subreddits (official Reddit API) and the
  message rate and Bullish/Bearish tags on StockTwits for each sleeve fund.
  New accounts, promotion links and repeated text are filtered out and
  counted. It is informational and places no orders.
- Each completed day is appended to `social/daily.jsonl` beside the rotation
  database. Mention velocity ("x normal") appears after seven logged days.
- Reddit needs `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` of an app
  registered before Reddit closed new API access on 31 October 2026;
  StockTwits needs nothing. `SOCIAL_PULSE=0` turns the reading off.
- No user name or post text is stored; authors are salted hashes.

## 2026-11-15 — Income sleeve and the stalled November rebalance

- **Fixed: November's rotation never traded.** DBC entered the ranking and
  its IEX quote never passed the 90-second/2% check, so no plan was created
  for ten sessions. Reference prices now accept a two-sided quote up to 15
  minutes old and fall back to the last trade; errors name the defect.
- **Fixed: a stalled month blocked every later month.** An unfinished plan
  is superseded at rollover unless an order is still live at the broker.
- **Fixed: frozen purchase ceilings.** A price move above a plan's ceiling
  re-plans from current prices (`…:r2`) instead of waiting indefinitely.
- Unfilled IOC attempts and broker rejections pause a symbol for one session
  rather than requiring manual review.
- News paging stops once the six-hour risk window is covered; a busy day is
  no longer reported as a truncated feed.
- **Added `STOCK_STRATEGY=income`**: fixed-weight income ETFs (`cash`,
  `steady`, `yield` profiles) on the same paper book, with published
  distributions credited as simulated income because Alpaca paper accounts
  pay no dividends. Research in
  [the income report](reports/income-allocation-20261115.md).
- **Added a market monitor** for every sleeve strategy: weekly Nasdaq trend,
  downturn stress (VIX above 3-month VIX in a falling trend), an inflation
  regime from published CPI, and a 24-hour news pulse by topic from Federal
  Reserve, BBC Business, MarketWatch, CNBC and Alpaca headlines. Headlines
  are informational and place no orders.
- **Added `STOCK_STRATEGY=tactical`**: leveraged Nasdaq-100 fund (2x or 3x)
  in an uptrend, Treasury bills in a downtrend, a gold/commodity tilt during
  inflation, decided weekly. Shorting through inverse funds is opt-in
  (`TACTICAL_SHORT=1`) because every shorting rule tested earned less than
  holding bills. Research in
  [the regime report](reports/tactical-regimes-20261115.md).
- Dashboard: strategy name, income credited, run-rate, and the recent error
  journal (`rotation.db.events.jsonl`).
- Runner logs one summary line per cycle; the heartbeat file keeps the detail.

## 2026-09-15 — Win-rate policy and execution recovery

- Added `backtest.py --policy high-win-rate`: train-only Wilson win-rate
  ranking with minimum trade count, net profitability, profit factor and
  drawdown constraints. Reports contain every rejection and frozen fold choice.
- Corrected swing/overnight simulation: removed duplicate exit processing,
  restored next-open then intrabar ordering, honored EOD configuration,
  enforced entry freshness/windows, and restored strategy-specific risk sizing.
- Restored live risk-based quantities and immutable initial stop risk while
  retaining swing strategy tags in existing ledgers.
- Canceled entries with executed shares remain tracked for liquidation;
  unresolved broker exposure prevents duplicate entries. Monitoring precedes
  scans, entry windows are rechecked before submission, and swing exit levels
  survive empty afternoon scans within their Eastern-time session.
- The corrected three-fold research selected a 1R target each time, with
  72.22% wins and +2.18% return across 36 test trades. This is below the
  required 50 test trades; no replacement settings are automatically promoted.
  See [the report](reports/high-win-rate-policy.md). Earlier research figures
  require recomputation with this simulator.
- Read-only diagnosis found three AMAT shares in the paper broker versus two
  in the dashboard. A canceled partial fill accounts for the additional share;
  the observed bracket covered two. Updating code does not retroactively repair
  that account/ledger mismatch.

## 2026-09-03 — Overnight holds, a looser volatility gate, and an RSI(2) swing entry

### Changed

- **The 15:45 EOD liquidation is off** (`EOD_CLOSE_STOCKS`, default 0):
  stock positions are held overnight and exit only via stop / target /
  trail. Alpaca bracket orders are now placed **GTC** so the stop and
  target legs survive the session close (a DAY bracket would have left
  overnight positions naked). Backtest (59d of 5m bars ending 09-02,
  train/holdout at 08-06, gate off so there are enough trades to compare):
  EOD on +0.02R over 202 trades (152 of them EOD scratches, holdout
  −0.03R) → EOD off **+0.18R over 105 trades**, holdout +0.18R, take-profit
  exits 10 → 26. Max drawdown 7.2% → 6.6%; the gap-risk cost that vetoed
  this in August did not show up in this window (worst overnight gap fill
  in the momentum book: about 1.5R). The 12:00 entry cutoff was re-tested
  with overnight holds and kept (14:00 +0.08R, no cutoff −0.05R). The exit
  set was **not** retuned: tp 3–6R / trigger 1.5–2R / distance 1.5–2R all
  land at +0.15…+0.33R on ~90 trades — a plateau, not a signal.
- **Volatility gate loosened to 0.7× the stop floor** (`ATR_GATE_MULT`):
  enter when `1.5*ATR(5m) > 0.7 * STOP_LOSS_PCT * price`. With hours of
  runway the original 1.0× rule made sense; with days it starves the bot —
  it took **9 trades in 12 weeks** on this window. Sweep (EOD off, exits
  unchanged): 1.0× 9tr +0.48R · 0.85× 28tr +0.69R · **0.7× 41tr +0.93R,
  CI [+0.29, +1.55], DD −2.5%** · 0.5× 59tr +0.40R · off 105tr +0.18R.
  Everything between 0.5× and 0.85× beats both endpoints, so 0.7× is a
  plateau pick. Honesty: holdout samples at these settings are 2–5 trades
  (the month was dead tape at every level).
- `get_daily` now fetches 1 year of daily bars (the swing rule needs a
  200-day SMA); the backtester fetches 2 years.

### Added

- **Swing entry family** (`SWING_*`, default on, stocks only): prior
  completed daily close with RSI(2) < 5 and above the 200-day SMA, entered
  in the first 30 minutes of the next session (`SWING_ENTRY_CUTOFF`,
  10:00 ET), sized at 10% (`SWING_POSITION_SIZE_PCT`), 10% disaster stop
  (`SWING_STOP_PCT`, target 3R above — rarely reached), and a **rule exit**:
  in the last 15 minutes of any later session, close if the price is above
  the mean of the prior 4 daily closes (today's close lifts the 5-day
  SMA), or after 10 sessions (`SWING_MAX_HOLD_DAYS`). Tried only for names
  that failed the momentum rule; momentum keeps priority.
  - Daily-bar research (2024-09..2026-09, 8 slots, all costs): **344
    trades, +0.12R (R = 10%), CI [+0.06, +0.18], win 68%, PF 1.80**, +70%
    over two years at 15% sizing (+50%, max DD −10% at the adopted 10%);
    positive in each year, in the holdout year (+0.14R) and — uniquely
    among everything tested — in the Jun–Sep 2026 window (+0.18R, 56
    trades, PF 2.2) where every momentum rule lost. Neighbours all
    positive: RSI2 < 10 +0.08R (595 trades), < 15 +0.06R, exit on RSI2 > 70
    +0.15R, 3×ATR stop +0.08R, ex-leveraged-ETFs +0.11R.
  - 5m-engine parity on the 59d window (intraday fills, shared slots):
    +0.12R over 51 trades, win 71%, PF 1.73 (train +0.19R, holdout −0.04R
    with 7 positions still open at the window end). Combined with
    momentum: +0.34R over 83 trades, PF 1.81, max DD −6.7%. An
    intraday-checked exit (leave as soon as the price crosses the level)
    tested slightly better (+0.13R, CI [+0.02, +0.24]) but is not adopted:
    the close-based rule is the one validated on two years of daily data.
- Ledger `strategy` column (`momentum` / `swing` / `crypto`; pre-existing
  ledgers are migrated in place, old rows read as momentum), surfaced in
  `/api/positions` and `/api/trades`; dashboard badges for `swing_exit`
  and `time_exit`.
- Backtest engine: `SimParams.eod_close_stocks`, `atr_ok` honours
  `ATR_GATE_MULT`, swing features on every stock frame (`swing_rsi2`,
  `swing_regime`, `swing_exit_level`, session/bar indices), swing entries
  and rule/time exits in `simulate()`, per-strategy metrics. CLI flags
  `--eod-close` and `--no-swing`.
- Tests: EOD mode gating in the bot loop, overnight holds and gap-through
  stops in the simulator, GTC brackets, gate-multiplier arithmetic, and
  the whole swing path (ledger migration, scanner re-levelling and window,
  portfolio rule/time exits incl. managed brokers, analyzer features from
  completed days only, engine entries/exits).

### Research (2026-09-03) — tested and REJECTED, do not re-try without new data

- **Intraday entry families held overnight** (59d/5m, both the default
  and a wider tp 6R / trig 2R exit set): prior-day-high breakout −0.19R
  (holdout −0.44R); 10-day / 20-day-high breakouts −0.06R / −0.24R;
  late-day momentum (enter 15:00–15:40 on a +0.5/1/2% day near the high)
  −0.18…−0.41R; RSI 35 / 30 cross-ups −0.23R / −0.03R; day-open reclaim
  0.00R (holdout −0.30R); gap-up continuation −0.36R; gap-down reclaim
  −0.34R. Momentum variants: ADX > 20 / 25 −0.14R / −0.04R; dropping the
  RSI floor +0.10R (worse than +0.18R); regime gate off +0.27R but max DD
  −11% (kept on).
- **Overnight-only "night effect"** (buy the last bar, sell the next open,
  net 0.1%/side): negative on every subset — all names −0.04%/night,
  regime-on −0.13%, above-SMA200 −0.16%, index ETFs −0.06%; only
  leveraged ETFs were positive (+0.27% train, +0.07% holdout) — too thin
  to trade.
- **Daily-bar swing families** (2y): 52-week-high momentum (+0.45R over
  2y, CI > 0 … and **−0.60R over the last 59 days**, PF 0.09 — exactly the
  regime the bot is in); 20-day / 55-day Donchian breakouts +0.30R /
  +0.21R with 30% win rates and CIs spanning zero; EMA20 pullback −0.06…
  −0.11R; three-down-days-then-up +0.10R with a CI touching zero. RSI(2)
  thresholds above 5 dilute the edge (see above).

## 2026-08-20 — Volatility regime gate for stock entries

### Added

- **ATR volatility gate** (`REQUIRE_ATR_STOP`, default on): stocks are only
  entered when the ATR term actually sets the stop — `1.5*ATR(5m) >
  STOP_LOSS_PCT * price`. When intraday volatility is below that line, the
  stop is pinned at the 2% floor, R stops being volatility-scaled, and the
  3R target sits several days of range away — those entries spent July and
  August churning to 15:45 EOD scratches (live ledger and backtest agree:
  of the last 40 live trades, 36 were `eod_close` netting ~$0 and none
  reached take-profit or trail). New `Analysis.atr_binding` feature
  (fail-closed on ATR warmup, stocks only — crypto has its own rule),
  enforced in the scanner and mirrored in the backtest simulator
  (`SignalData.atr_ok`, `SimParams.require_atr_stop`); low-vol scans are
  labeled in the dashboard signal text.

### Research (2026-08-20, 59d of 5m bars ending 08-19, train/holdout at 07-23)

- The validated momentum edge **decayed across the window**: +0.15R →
  +0.02R → −0.15R per walk-forward third; in the holdout month **no tested
  long rule earned a single take-profit or trail exit**.
- Fresh challenger families, all negative on train — recorded in
  `config.py` so they aren't re-tried: EMA21-pullback reclaim, VWAP
  reclaim, RSI-30 dip, lower-band reclaim, opening-range breakout (retest),
  prior-day-high break, 8h-high stock breakout, BB-squeeze breakout,
  gap-and-go, gap-fade, VWAP-hold, 3-bar momentum burst.
- Softening the stop floor to 1% (keep trading quiet tape with smaller R)
  loses: fees/slippage dominate small R. Removing the 15:45 EOD liquidation
  is a wash on totals, doubles per-trade expectancy but locks capital
  overnight, worsens drawdown, and takes uncapped gap risk (worst observed
  fill: 3.8R below the stop) — rejected.
- The gate itself is a **plateau, not a tuned point**: every threshold from
  0.6× to 1.2× of the floor is positive on train (+0.23R to +0.50R/trade)
  and takes **zero trades in the holdout month** — standing aside in a
  regime where everything lost. Honesty note: the gated train subset is 35
  trades, 95% CI [−0.20R, +0.65R] — treat the gate as preserving the
  validated edge's operating conditions and preserving capital, not as
  fresh proven alpha. Expect multi-day flat stretches while volatility is
  dead; the exit set (3R target, 1.5R/1.5R trail) and RSI/ADX bands keep
  their previously validated values (re-tuning them on 35 trades would be
  overfitting).

## 2026-07-22 — A crypto-native entry rule (regime-gated 8h breakout)

### Changed

- **Crypto no longer trades the stock momentum rule.** New crypto-only
  entry (`src/scanner.py::_crypto_entry_ok`): last completed 5m close above
  the prior `CRYPTO_BREAKOUT_BARS` (96 bars = 8h) high, own daily-EMA50
  regime (deliberately not toggleable — the gates ARE the strategy), BTC
  above its daily EMA50 (`CRYPTO_REQUIRE_BTC_UPTREND`, fails closed when
  BTC is missing from a scan), and volume ≥ `CRYPTO_MIN_VOL_RATIO` (1.2x
  20-bar average). Exits unchanged: ATR stop, 3R target, 1.5R/1.5R trail.
- **Research verdict, kept honest.** Four long-only families tested on 59d
  of 5m bars (train/holdout split) and 1y of daily bars, in a tape where
  every universe coin fell 45–80% (max DD to -85%):
  - stock momentum rule on crypto: **-0.23R** over 121 train trades
  - 5m mean reversion (band reclaim / RSI turn / dip-buy): ≈0 or negative
    in every variant
  - daily Donchian trend-following (10/20/30/55d): **-0.8R and worse** —
    bear rallies print new daily highs, then collapse
  - **this rule: +0.26R (13 trades) train, -0.13R (11 trades) holdout** —
    the July 15 breakout cluster reversed; the July 19-20 cluster was in
    profit at window end. Full 59d: 24 trades, +0.08R, PF 1.13, DD -3.7%.
  The edge is **unproven** (tiny samples by construction — the gates keep
  it flat most of the time). Adopted because it is strictly safer than the
  stock rule the crypto instance previously ran (~2% max backtest DD vs
  ~8% steady bleed) and holds near-zero exposure outside confirmed
  uptrends — the only condition in which any tested long rule made money.
  Treat live results as data collection.
- **Backtest engine parity.** `build_signal_frame` exposes `brk_ok`,
  `simulate()` applies the crypto rule to crypto frames (BTC gate fails
  closed, mirroring the scanner), and `slice_frames` carries the new
  column — `python backtest.py --crypto-only` now backtests the live
  crypto strategy, not the stock rule.
- The analyzer exposes `breakout_ok` (False during indicator warmup — an
  unknown breakout level blocks entries) and tags crypto scan results with
  an "8h-high breakout" signal for the dashboard.

### Added

- Tests for every crypto entry clause: breakout required, own regime not
  bypassable via `REQUIRE_DAILY_UPTREND`, inclusive volume floor, BTC gate
  fail-closed / uptrend / config-off, and independence from the stock
  momentum clauses.
- **Crypto scan cadence made structurally 24/7** (`src/bot.py::
  universes_to_scan`). Behavior was already round-the-clock, but the
  universe selection lived inside the market-hours branch where it read as
  session-gated, and a crypto-only instance's console header showed
  "Market: CLOSED" as if it were waiting for the open — it now shows
  "Crypto: 24/7". Pinned by tests so a regression can't leave the crypto
  instance idle until 9:30 ET.

## 2026-07-22 — Separate stock and crypto instances

### Added

- **Two bot instances, two ledgers.** docker-compose now starts `bot`
  (stocks, $10k, Alpaca bracket orders, crypto pinned off) and `bot-crypto`
  (crypto-only, $1,000, own `ledger-crypto.db`, scanning 24/7). New
  `ENABLE_STOCKS` toggle mirrors `ENABLE_CRYPTO` so an instance trades a
  single asset class; the ENABLE_* flags are pinned per-service in compose
  so a stray `.env` value can't make both instances trade the same class.
  The crypto instance runs `BROKER=paper` (AlpacaBroker is stocks-only — no
  crypto symbology or bracket support) and `CRYPTO_MAX_CAPITAL_PCT=1.0`,
  since there is no stock session to reserve capital for.
- **`/crypto` dashboard page.** One server process reads both ledgers:
  `/` + `/api/*` serve the stock instance, `/crypto` + `/api/crypto/*` the
  crypto instance (`CRYPTO_DB_PATH`, `CRYPTO_STARTING_CAPITAL`). Same
  single-page app — it switches API base on its pathname — with a
  STOCKS/CRYPTO switcher in the header and an always-on "CRYPTO 24/7"
  market pill on the crypto page.
- **Server tests** (`tests/test_server.py`): per-instance ledger isolation,
  starting capitals, the 24/7 market flag, and the `/crypto` page route.
  New dev dependency `httpx2` (fastapi TestClient transport).

## 2026-07-16 — Orphaned trades manage themselves

### Fixed

- **Orphaned ledger trades froze forever under a managing broker.** Trades
  opened by the simulator before a switch to `BROKER=alpaca` have no
  server-side orders backing them, so broker-side exits could never fire —
  observed live: five crypto positions sat frozen for days, two of them
  *past their take-profit* and one *below its stop*, holding 74% of capital.
  Now, once the broker denies holding a position for 3 consecutive monitor
  cycles, the trade is managed locally with simulated fills — stops,
  targets, trailing and EOD liquidation all work again until it closes.
  Transport errors don't count toward (or reset) the orphan verdict, so a
  flaky network can't misclassify a real position.

## 2026-07-08 — Crypto capital cap

### Fixed

- **Crypto could starve the stock session of capital.** Crypto scans run
  24/7 while stocks only trade 9:30–16:00 ET, so with `ENABLE_CRYPTO=1` the
  bot would fill position after position overnight and open the stock
  session with no buying power left. Crypto's total committed margin is now
  capped at `CRYPTO_MAX_CAPITAL_PCT` of capital (default 0.30 → two
  concurrent crypto positions at 15% sizing); the rest stays reserved for
  stocks. Reminder: crypto remains **off by default** — its entry rules
  tested negative-edge in validation.

## 2026-07-06 — Alpaca-only, with modeled trading costs

### Added

- **README.md** — public-facing setup guide: local install, `.env` creation
  with Alpaca paper keys, Docker usage, backtesting and test commands, and a
  link to the live instance at trader.marwansummakieh.me.

### Removed

- **eToro integration** deleted entirely — `EToroClient`, its config keys
  (`ETORO_PUBLIC_KEY` / `ETORO_PRIVATE_KEY`), the startup balance display,
  the unused `_etoro` handle in the server, and the now-dead `requests` /
  `uuid` imports in `src/data.py`. eToro was only ever a read-only balance
  readout and was never in the execution path, so nothing about trading
  changes. Alpaca is now the sole broker; the internal paper simulator
  (`SimBroker`, `BROKER=paper`) remains as the default test/paper backend.

### Added

- **Alpaca cost model** (`src/fees.py`): Alpaca US equities are
  commission-free, so the real costs are the bid/ask spread (already modeled
  per side by `FEE_SLIPPAGE_PCT`) plus small regulatory pass-through fees on
  **sells only** — SEC fee (fraction of proceeds) + FINRA TAF (per share,
  capped). Config: `ALPACA_SEC_FEE_RATE`, `ALPACA_FINRA_TAF_PER_SHARE`,
  `ALPACA_FINRA_TAF_CAP` (all `.env`-overridable when rates change).
  - Applied on every close in both the live/paper path (`Portfolio` routes
    all closes through `_record_close`, netting the fee into the exit price)
    and the backtest simulator (`SimParams` fee fields; `BTTrade.pnl` nets a
    per-trade fee), so realized PnL is honest net of every real cost.
  - Re-validated: the strategy edge is unchanged — 395 trades, +$1,822 net
    of fees (was +$1,841 gross), still +0.14R/trade. Fees cost ~$0.05/trade.
    The 0.1%/side spread assumption is conservative for this liquid universe
    now that no commission is bundled into it.

## 2026-07-05 — Mobile dashboard, tabbed layout, daily P&L metrics

### Added

- **Tabbed dashboard**: Positions, Scans and Orders now live in three tabs
  with live counts; the active tab persists across page reloads. The orders
  tab shows exit-reason badges for every close type (Target / Stop / Trail /
  Margin / EOD / Manual) plus a best/worst/avg summary line.
- **Daily gain metrics** replace the win-rate / total-trades tiles:
  - *Today Realized* — closed P&L for the current ET day, with trade count
    and win rate.
  - *Today Est.* — realized + unrealized open P&L, with % of day-start
    capital and the open-position component broken out.
  - *All-Time P&L* — keeps the removed trade count / win rate in its
    sub-label, so nothing is lost.
  - Backing API: `Ledger.get_stats_for_day`, a `today` block in
    `/api/stats`, and `unrealized_pnl` in `/api/status`.
- **Phone-friendly layout**: stat grid reflows 6 → 3 → 2 columns, position
  cards go two-column, the orders table drops secondary columns
  (type/exit/%/opened) to fit a 375px screen without horizontal scrolling,
  and tab buttons expand to full width.

### Added (deployment)

- **Version stamp** (`config.VERSION`): printed at bot startup, shown in the
  dashboard header, and returned by `/api/status` — so "which build is this
  deployment actually running?" is answerable at a glance. Bump it when
  cutting a release. Note for Docker deploys: code is baked into the image
  at build time, so uploading new files does nothing until you rebuild —
  `docker compose up -d --build`.
- `.dockerignore` now excludes `.venv/`, `cache/`, SQLite WAL files and
  local configuration, reducing the build context and image size.

### Added (migration tooling)

- `close_all.py` — winds down every open ledger trade at current prices
  (paper-sim fills, reason `manual_close`), preserving history and realized
  PnL. Run it before switching `BROKER` so simulator-era positions don't
  hang open under a broker that never opened them:
  `docker compose run --rm bot python close_all.py --yes`

### Fixed

- **Ledger concurrency**: the dashboard fires five API requests in parallel
  and FastAPI serves them from a threadpool, but all endpoints shared one
  SQLite connection — concurrent access raised
  `sqlite3.InterfaceError: bad parameter or other API misuse` (surfacing as
  intermittent 500s / "Server unreachable" flashes, also possible on the old
  dashboard). All ledger DB access is now serialized behind a lock, with a
  parallel-hammer regression test.
- Order timestamps rendered a raw ISO "T" separator (`07-05T13:02`).

## 2026-07-04 — Alpaca execution, strategy re-validation, test suite

### Added

**Broker execution layer** ([src/broker.py](src/broker.py))
- New `Broker` interface between the Portfolio (bookkeeping) and order
  execution. Selected via `BROKER` env var; the Portfolio/ledger stay
  broker-agnostic.
- `SimBroker` (`BROKER=paper`, default): instant simulated fills with the
  same slippage model the backtest uses. Behaviour is identical to before —
  existing ledgers and stats are unaffected.
- `AlpacaBroker` (`BROKER=alpaca`): submits server-side **bracket orders**
  (entry + stop-loss + take-profit resting at the broker), so exits fire even
  if the bot process dies or its data feed stalls. The R-based trailing stop
  raises the bracket's stop leg via order replace; EOD liquidation cancels
  the legs and market-closes. Exits executed by the broker are reconciled
  into the ledger with real fill prices (order-type → exit-reason mapping,
  including the `trail_stop` relabel).
- New env vars: `BROKER`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`,
  `ALPACA_BASE_URL` (defaults to the paper endpoint). A non-paper endpoint
  is refused unless `ALPACA_ALLOW_LIVE=1` is set explicitly.
- Guardrails: bracket orders require whole shares (fractional quantities are
  rounded down; 0-share positions skipped); crypto symbols are refused
  (stocks only); unfilled entry orders are cancelled and any partial fill is
  flattened; transport errors are never mistaken for "position closed".
- Bot startup verifies broker connectivity and shows account equity; the
  dashboard header shows the active execution backend.
- **Existing ledgers carry over unchanged** — no schema changes, so a
  `ledger.db` from an earlier deployment keeps its capital, stats and open
  positions. Startup flags any ledger trade a managing broker has no
  position for (e.g. open paper trades carried into a `BROKER=alpaca`
  switch), since the broker can never close what it never opened — wind
  those down with `BROKER=paper` first.
- Known limits of the Alpaca path (real money, not paper): the US Pattern
  Day Trader rule caps margin accounts under $25k at ~3 day trades per 5
  sessions — this strategy does ~6-7/day, so live trading needs $25k+, a
  cash account (settlement constraints), or a CFD broker. CFD-style
  `LEVERAGE`/`MARGIN_CALL_LOSS` semantics apply only to the simulator.

**Test suite** ([tests/](tests), 48 tests, `pytest`; deps in
[requirements-dev.txt](requirements-dev.txt))
- Portfolio: every exit branch (stop / target / trailing / margin-call /
  EOD), sizing, slippage fills, capital accounting.
- Scanner: every clause of the validated entry rule, including boundary
  values, the entry cutoff, and the earnings filter.
- Backtest simulator: fidelity rules pinned (next-bar-open entries,
  stop-before-target pessimism, entry-bar exit skip, same-session signals,
  EOD liquidation, gap-through-stop handling).
- Broker layer: Portfolio↔broker contract (server-side exits are
  authoritative; ledger never claims a tighter stop than the broker holds)
  and AlpacaBroker REST behaviour against a stubbed transport.

### Changed

- **Strategy re-validated 2026-07-04** (59 days of 5m bars, train/holdout +
  walk-forward): baseline momentum rule confirmed at **+0.14R/trade over
  395 trades** (95% CI [+0.03, +0.26], P(edge≤0) < 1%), and it beat ~20
  challengers out-of-sample. Rejected (recorded in [config.py](config.py) so
  they aren't re-tried): volume-ratio/VWAP/MACD entry filters,
  skip-first-30-min, relative-strength vs SPY, SPY regime gate (untestable —
  no bear regime in window), time-boxed exits, opening-range breakout family,
  RSI dip-buy family. Exit parameters (3R target, 1.5R/1.5R trail) confirmed
  on a robust plateau. No parameter changes.
- `MONITOR_INTERVAL_SECS` 120 → 60: the backtest assumes stops are caught
  within one 5m bar; the monitor only quotes open positions (≤8 tickers
  behind a 20s price cache), so faster polling is free fidelity. (Moot under
  Alpaca, where stops rest server-side.)
- eToro client note: integration is read-only (startup balance display);
  execution now goes through the broker layer above.

### Fixed

- `backtest.py` CLI crashed with a `UnicodeEncodeError` on legacy Windows
  (cp1252) consoles due to a `≥` character in the report output.
