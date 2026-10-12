# Deploying to a NAS (no terminal required)

Two ways to run this on a NAS. **Prebuilt image is recommended** — the NAS
never builds anything, so updates are just "pull + recreate" in the Docker UI.

In both cases you supply your own `.env` on the NAS. It is read when the
container starts and is **never** part of the image, so your keys never leave
the NAS.

## Recommended: prebuilt image from GitHub (ghcr.io)

Every push to `main` runs the offline pytest suite before building and publishing
the image to
`ghcr.io/marwansummakieh/trader:latest` (see
`.github/workflows/docker-publish.yml`).

**One-time, after the first successful workflow run:** make the package
public so the NAS can pull it without logging in — GitHub → your profile →
Packages → `trader` → Package settings → Change visibility → Public.

On the NAS:

1. Create a folder and put two files in it:
   - `docker-compose.ghcr.yml` from this repo, renamed to `docker-compose.yml`
   - your `.env` (see the header of that file for the minimum contents)
2. In the UGOS Docker app: **Project → Create**, point it at the folder.
3. It pulls `ghcr.io/marwansummakieh/trader:latest` and starts — no build.

**To update later:** in the Docker UI, pull the image again and recreate the
containers. No source upload, no build step.

## Alternative: build from GitHub on the NAS

If you prefer not to use a registry, Docker can clone and build the repo
itself. Use a `docker-compose.yml` whose services build from the git URL:

```yaml
    build: "https://github.com/MarwanSummakieh/trader.git#main"
```

You still add `.env` yourself. The downside: the NAS builds locally, and
picking up a new commit requires a genuine rebuild (not just "recreate").

## Verifying which build is running

- Legacy bot logs open with `Day Trading Bot — starting up v<VERSION>`;
  rotation logs emit execution JSON and a persistent versioned heartbeat.
- The dashboard header shows `v<VERSION>` next to the logo.
- `GET /api/status` returns the same `version`.

If the version is old after updating, the deploy didn't take — the image is
stale (rebuild / re-pull) rather than the code.

## The ledgers are separate from the code

The `trader_data` Docker volume retains the historical stock
`/app/data/ledger.db`, crypto `/app/data/ledger-crypto.db`, and new rotation
`/app/data/rotation.db`. Rotation's `.profile.json` and `.status.json`
sidecars, `/app/data/rotation-signals`, and `/app/data/news` also persist
there. Never replace this state with databases from a developer checkout.
For an internal
simulator ledger with `BROKER=paper`, use the **Exec/Terminal tab** of its
container to wind down simulated trades:

```
python close_all.py --yes
```

`close_all.py` refuses Alpaca mode: closing SQLite records with simulated
prices does not close broker holdings. Keep the volume and its history when
updating. Never clear a ledger to resolve an Alpaca mismatch.

## October 12 account reconciliation update

Deploy version `2026-10-12-paper-rotation` to both `bot` and `server`. `/api/status` includes
the broker account snapshot and reconciliation issues; the stock page shows
Alpaca equity and positions, with the configured allocation and ledger returns
labeled separately. Crypto remains simulated, with explicit commissions for
new trades. New stock entries pause if the broker and ledger disagree.

The private, locally retained account diagnosis records a canceled-entry
partial fill and a later sale that left a phantom ledger position. It is
excluded from this public repository. The production database is on the NAS; the local
checkout's databases are older and are not a substitute for that database.
Use the audited `reconcile_account.py` preview against the NAS stock database
and the exact broker order IDs before applying a repair. The tool never places,
cancels or changes orders. Stop the stock bot during a repair, retain its backup,
then restart and verify zero reconciliation issues and matching broker holdings.

For a verified incident, replace the placeholders using the private diagnostic
before running this preview from the updated stock container with the bot stopped:

```bash
python reconcile_account.py --db /app/data/ledger.db --trade-id <ID> --entry-order-id <ENTRY> --exit-order-id <EXIT>
```

It must verify the recorded and omitted quantities against the actual broker
sale without changing the database. Inspect the full preview
before repeating the same command with `--apply`. Application backs up the
database, records both historical allocations in one transaction, and saves an
immutable audit. Changed or ambiguous evidence is refused; repeated application
of unchanged evidence leaves the records unchanged. Estimated fees and a
different starting allocation mean repaired ledger capital still need not equal
the full Alpaca account equity.

## Activating monthly rotation on the existing paper account

The supplied Compose files now pin `STOCK_STRATEGY=monthly_rotation` for
`bot` and `server`. The stock service uses six completed months of ETF
momentum, up to three positive names, a $10,000 initial sleeve and a one-third
position cap at rebalance with `LEVERAGE=1.0`. This intentionally replaces
the legacy entry process; do not run both stock writers against the account.
Crypto remains an independent $1,000 internal simulation.

Rotation uses regular-session whole-share IOC limit orders. It has monthly
exits and **no stop loss, profit target or trailing stop**. The old intraday
15% cap and stop-risk budgets do not apply to this distinct profile. The
configured capital is a sleeve allocation, not the full Alpaca balance.
Only the exact `https://paper-api.alpaca.markets` endpoint is accepted.

Before switching, stop the stock `bot`, retain a consistent SQLite backup of
the old ledger, and verify the broker's positions and open orders. Preserve
the old ledger even if it contains a documented historical discrepancy. A new
rotation book must not import those historical positions or P&L. Existing
unmanaged ETF shares, foreign open orders, or uncertain API state pause the
new executor rather than being liquidated automatically.

1. Save the current Compose file and stock/server image references in a
   private NAS release directory. Keep environment values and credentials
   on the NAS; do not copy private configuration into Git.
2. Stop only the stock `bot` and make a consistent database backup. Complete
   the separate historical repair only with the audited procedure above.
3. Pull the tested release or build an isolated source archive that excludes
   secrets, caches and runtime databases. Use a fixed image tag or digest for
   `bot` and `server`, preserving their volumes and other services.
4. Set both services to `STOCK_STRATEGY=monthly_rotation` and
   `ROTATION_DB_PATH=/app/data/rotation.db`. Set the stock service's signal
   cache to `/app/data/rotation-signals`, lookback to `6`, top count to `3`,
   position cap to `0.3333333333333333`, starting capital to `10000`, and
   leverage to `1.0`. Pin the paper endpoint and `ALPACA_ALLOW_LIVE=0`.
5. Recreate only `bot` and `server`, then verify the version, paper account,
   fresh execution heartbeat, separate strategy metrics, ownership checks,
   and news source status. Leave crypto and the Cloudflare tunnel intact.

For the existing installation, the project is `trader`, its configuration is
`/volume1/docker/trader/docker-compose.yaml`, and its shared volume is
`trader_trader_data`. Existing containers are `trader-bot-1`,
`trader-server-1`, `trader-bot-crypto-1`, and `trader-tunnel-1`. A registry push
does not update this installation by itself. The discovered Watchtower uses
label opt-in; Trader has no enable label. Preserve that separation when
pinning a tested release.

Useful inspection commands inside the updated stock container are:

```bash
python paper_rotation.py status --state-db /app/data/rotation.db
python paper_rotation.py plan --state-db /app/data/rotation.db --signal-cache /app/data/rotation-signals
```

These commands do not submit orders. They can reconcile already-confirmed
fills into the dedicated book; `plan` additionally freezes its profile and
publishes a heartbeat. A stopped runner cannot manage a monthly rebalance.
The dashboard reads the execution book through a read-only connection and
flags missing or stale runtime observations.

Completed-month prices must match the exchange calendar. Purchases require
broker quotes at most 90 seconds old with spreads at most 2%, and limits stay
within the frozen price ceiling. Uncertain submissions retain their durable
client IDs; restarts recover those IDs rather than submitting duplicates.
Preserve the book, order intents, frozen profile and signal manifests.

BBC World and Alpaca/Benzinga supply an **experimental, unbacktested** news
guard. Both sources must supply recent evidence; context has a five-minute
cache lifetime. Publication evidence must be at most 72 hours old for
Alpaca/Benzinga and 48 hours for BBC World. Unavailable or incomplete news
pauses purchases; qualifying systemic-risk headlines pause them for six hours
from publication. Pending fill reconciliation and planned sells
continue independently; the guard does not force liquidation or forecast
returns. Its current evidence is retained under `/app/data/news`.

The [cross-validation report](reports/daily-cross-validation-20261012.md)
documents retrospective annual folds, benchmarks and cost stress. These
already-examined prices do not validate the news overlay or promise future
profits. Whole shares, residual cash, IOC fills and live news make this paper
trial a separate prospective experiment.
Sizing also retains a conservative reserve for estimated eventual liquidation
fees; whole-share rounding and that reserve can reduce invested capital.

For rollback, stop `bot` first and preserve its newest state and any paper
holdings. Restore the saved image/Compose settings only after reviewing
ownership: an old intraday bot must not be started over rotation-owned ETF
positions. Do not restore an old book over newly executed orders or delete
the volume to make reconciliation pass.
