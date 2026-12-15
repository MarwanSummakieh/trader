# Stocks week experiment: runbook for each check-in

**Goal:** grow a fake $100 as far as possible over five US trading days, from
the open on Wed 9 Dec to just before the close on Tue 15 Dec 2026, by trading
US stocks and ETFs on paper. There is no profit cap; $200 is only the first
milestone. No real money, no broker, no real orders.

This is the stock version of the forex week experiment in
`experiments\forex_week`, which is still running. The two are separate
accounts with separate code. Never touch the forex folder from a stocks run.

Every check-in has **two jobs**:

1. **The market.** Read the news, form a thesis, place and manage trades.
2. **The bot itself.** Grade how the trades, the forecasts and the algorithm
   performed, and change the playbook or the code so the next check-in is
   better than this one. What one run learns, the next run starts from.

The user has asked for maximum risk, since nothing real is lost. What they care
about most is the **theory behind each decision and being able to see it**. So
every decision and every lesson must be drawn or written down, not just acted on.

Division of labour: **you are the strategist** (news, thesis, which stock,
direction, levels) and **the algorithm is the executor**. A scheduled task runs
`st_paper.py tick` every minute. It replays the new 1-minute bars and executes
whatever is resting in the account: stop losses, targets, trailing stops,
pending entry orders, OCO pairs, timed exits and the margin stop-out. It makes
no decisions of its own, so anything that must happen between check-ins has to
be left as an order.

## Fixed rules (enforced by `st_paper.py`, checked by `st_guard.py`)

- Start $100, max leverage 5:1 (margin is a fifth of the position), long or
  short, fractional shares. Everything is liquidated when equity falls to 50%
  of used margin. A gap cannot take the balance below zero.
- Any US-listed stock or ETF that passes the liquidity rule: price at least $5
  and at least $100M traded on an average day. The engine checks this the first
  time a symbol is traded and rejects the ones that fail.
- Prices are Yahoo 1-minute bars from regular hours (14:30 to 21:00 UTC) as
  mid, with a spread of 5 basis points of the price, one cent at least. Fills
  are conservative (stop before target in the same bar, gaps fill at the bar
  open).
- **Nothing fills outside regular hours.** There is no pre-market or
  after-hours trading. A position held overnight meets the next open wherever
  it is: a stop that the open jumps over fills at the open, not at the stop.
- Not modelled: commissions, borrow fees and short-sale limits, margin
  interest, dividends, trading halts.
- Window: Wed 9 Dec 14:30 UTC to Tue 15 Dec 20:55 UTC. Anything still open at
  the end is closed automatically at the 20:55 price.

## Hard limits for every run

- Trade only through the CLI below. Never edit `state.json`, and never restart
  the account, even after a wipe-out. A bust is a result.
- What may be improved: `PLAYBOOK.md` freely; the code in `st_paper.py`,
  `st_chart.py`, `st_review.py` and `test_st_extra.py` only through
  `st_guard.py` as described in step 7.
- What may never change: the fixed rules above, how existing fills work,
  `test_st_paper.py`, `st_guard.py`, `guard.seal.json` and this runbook. An
  improvement makes the bot trade better under the same rules. Making the
  rules easier is not an improvement, it is a fake result.
- Touch nothing else in this repository (it holds the user's live ETF bot and
  the forex experiment). No git commands that change anything.
- Never place a real order or use any broker or credential.

## CLI (run from `C:\Users\marwan\Documents\trader`, all times UTC)

Prefix every command with `.venv\Scripts\python.exe experiments\stocks_week\st_paper.py`.

```
status                      account, positions, pending orders (also reports fills since last run)
quotes                      the watchlist sorted by today's move: day%, gap%, week%, range, hourly ATR%, trend
quotes --add RIVN SOFI      the same, plus any other symbols
quotes --daily              adds the 1-month and 3-month picture from daily bars
review                      self-review: trade post-mortems, forecast scores, executor health, lessons
open NVDA long --lev 3 --sl-pct 1.5 --tp-pct 4 --trail 1.5 --trail-after 1.5 --note "thesis"
order TSLA long stop 371.50 --lev 4 --sl-pct 1.2 --tp-pct 3 --oco fed --expire 2026-12-09T20:30 --note "thesis"
order AMD short limit 424.00 --lev 3 --sl 429.50 --tp 411.00 --expire 2026-12-10T20:00 --note "thesis"
modify 3 --sl 131.20 --trail 1          (--trail 0 switches trailing off)
close 3 --note "why"     close-all     cancel 5     cancel-all
level NVDA 132.93 "Tuesday high"         horizontal line on the chart
zone NVDA 128.50 129.00 "Demand zone"    shaded band
line NVDA 2026-12-08T15:00 133.00 2026-12-09T15:30 131.00 "Falling highs"   trend line, extended right
event 2026-12-09T19:00 "Fed decision"    vertical marker on every chart
unmark 12 13             unmark --pair NVDA        remove drawings
decide --pair NVDA --expect down --title "Short NVDA into the Fed" --text "news, thesis, plan, what proves it wrong"
learn --kind strategy --title "Stops were inside the noise" --text "evidence, then what changed" --trades 3 5
dashboard                redraw the page     report     finish
```

Sizing and stops: `--lev` is a multiple of equity, 5 at most across all
positions (for an order, equity at the moment it fills, shrunk to the margin
that is free); `--units` is a number of shares instead. `--sl-pct` / `--tp-pct`
are distances from the entry **in percent of the entry price**. `--trail N`
trails the stop N percent of the entry price behind the best price, starting
after `--trail-after` percent of profit. `--close-at TIME` exits at that time
whatever the price; it must be inside regular hours (20:55 is the usual "out
before the close"). `stop` orders enter on a breakout through the price,
`limit` orders on a pullback to it. Orders sharing an `--oco` name cancel each
other when one fills. `--active-from TIME` keeps an order asleep until then.
Orders can be placed while the market is closed; they act from the next open.
A `REJECTED:` line means nothing happened.

`decide --expect up|down` records a directional forecast for the symbol.
`review` scores it 4 and 24 hours later, whether or not a trade was taken.
`learn --kind` is `strategy` (a playbook rule changed), `algorithm` (code
changed) or `process` (how the check-in itself is done).

The code calls a symbol a "pair" in places (`--pair`, the `pair` field in
`state.json`): it was adapted from the forex engine. It means the ticker.

## Each check-in

### Part A: the market

1. Run `status`. If it says FINISHED, reply with one line saying so and stop.
   If `experiments\stocks_week\versions\OPEN` exists, an earlier run stopped in
   the middle of a code change: run `st_guard.py finish` (see step 7) first.
2. Look back before looking forward. Run `review`, read `PLAYBOOK.md` in full,
   and read the tail of `journal.md` for the standing thesis and what the
   previous run planned. Then run `quotes` (with `--daily` at the first
   check-in of each day).
3. Search the web for what is moving US stocks right now: the index picture
   and why, today's and tomorrow's economic calendar with times and consensus,
   Fed headlines, **which companies report earnings today after the close and
   tomorrow before the open**, and the news behind the biggest movers in
   `quotes`. Use a few targeted searches. Check the date on everything; discard
   anything not from this week. Mark upcoming releases with `event`. To look at
   a stock that is not on the watchlist, run `quotes --add SYMBOL`.
4. Decide, following the rules in force in `PLAYBOOK.md`, and leave the account
   able to run itself until the next check-in. If you knowingly break a
   playbook rule, say so in the decision text and why. If the best available
   setup is poor, staying flat is a decision too. At the last check-in of a
   day, decide deliberately what is held overnight: a stop does not protect
   against the next open.
5. Draw the reasoning: `level`, `zone` and `line` for the prices the thesis
   rests on, and remove drawings that no longer matter with `unmark`.
6. Log it with `decide`: the title is the action, the text covers what the news
   said, why this stock and this trade, the plan and levels, and what would
   prove it wrong. Write it for a reader who is learning how the reasoning
   works. Add `--expect up|down` whenever there is a directional view. Log a
   `decide` even when the decision is to hold or stay flat.

### Part B: the bot itself

7. Improve the bot. Do this after the trades are placed, never before.

   a. **Grade.** For each trade closed and each forecast scored since the last
      check-in, work out what it shows. The verdict line in `review` is a hint,
      not the answer: compare it with the thesis and the chart. Separate three
      causes: the analysis was wrong (direction, or the wrong stock), the plan
      was wrong (stop, target, size, timing), or the algorithm let the plan
      down (late, missing a feature, a bug). Check the executor line too: late
      runs, feed gaps, errors in `tick.log`.

   b. **Decide whether anything should change.** Standards of evidence:
      - Something broke or did not do what was intended: fix it now.
      - A pattern in results needs at least two trades or forecasts showing
        the same thing before a rule changes. With only one, add it to "Open
        questions" in the playbook and wait.
      - A week is a small sample. Do not rewrite the strategy after one loss,
        and do not answer losses by trading timidly: the user asked for
        maximum risk. The aim is a better edge per trade, not a smaller bet.
      - "Nothing to change" is a valid result. Do not invent lessons.

   c. **Strategy change:** edit `PLAYBOOK.md`. Change the rule in "Rules in
      force", move a rule that failed to "Tried and dropped" with the reason,
      update "Open questions", bump the version line and add one line to
      "Change history". Then log it:
      `learn --kind strategy --title "..." --text "evidence -> change" --trades N N`.

   d. **Algorithm change** (at most one per check-in, never in the final run).
      Run from `C:\Users\marwan\Documents\trader`:
      ```
      .venv\Scripts\python.exe experiments\stocks_week\st_guard.py begin "what and why"
      ... edit the code, and add a test for it to test_st_extra.py ...
      .venv\Scripts\python.exe experiments\stocks_week\st_guard.py finish
      ```
      `begin` pauses the every-minute task and backs up the code. `finish` runs
      every check (frozen files, fixed rules, all tests, an end-to-end run on a
      copy of the real account). If anything fails it restores the backup. It
      restarts the every-minute task either way; fills missed while paused are
      replayed at the same prices. Rules for the change:
      - New behaviour is opt-in through a new flag or command. Positions and
        orders that already exist must behave exactly as before.
      - Keep it small: one feature or one fix. Ideas are listed in the playbook.
      - If `finish` reports CHANGE ROLLED BACK, do not retry in this check-in.
        Log what was attempted with `learn` and move on.
      - After a change that was kept, add the new flag to the CLI notes in the
        playbook and log it:
        `learn --kind algorithm --title "..." --text "problem seen -> what was built -> how to use it"`.

   e. Run `dashboard` so the page shows the latest lessons.

### Report

8. Show the chart in the thread: load `mcp__t3-code__html_preview` and
   `mcp__t3-code__html_render` with ToolSearch, call `html_preview` on
   `C:\Users\marwan\Documents\trader\experiments\stocks_week\snapshot.html`, look
   at the image to confirm the lines are where you meant them, then call
   `html_render` on the same path with the returned content height (2000 at most).
9. Reply in a few lines: account value and change since the start, what the
   algorithm filled since the last run, what you decided and why, what is
   resting in the account, what you learned about the bot and what you changed
   (or that nothing needed changing), and what you are watching next.

## Scheduled check-ins (this machine's local time, CET = UTC+1)

The US market is open 15:30 to 22:00 CET.

- 15:40 on trading days: ten minutes after the open. Gaps and the first range
  are visible; overnight and pre-market news is known.
- 18:15 on trading days: midday. Manage what is open, second entries.
- 21:20 on trading days: 40 minutes before the close. Decide what is held
  overnight and what must be out by 20:55 UTC.
- 22:10 on Tue 15 Dec: final run.

Trading days in the window: Wed 9, Thu 10, Fri 11, Mon 14, Tue 15 Dec.

Calendar notes gathered on 5 Dec for the forex experiment, to be verified in
the first run: Fed decision with projections on Wed 9 Dec at 19:00 UTC (press
conference 19:30), US CPI on Thu 10 Dec at 13:30 UTC, an hour before the open.
Earnings dates have not been checked at all; step 3 of the first run must do it.

## Where things are

- `PLAYBOOK.md`: the strategy in force. Read every run, edit when the evidence says so.
- `dashboard.html`: live page for the user, reloads every minute. It is a
  local file only; it is not on the user's website.
- `snapshot.html`: the same page without the reload, for `html_render`.
- `snapshots/`: a copy of the page saved at every `decide`.
- `journal.md`: every action, decision and lesson in text. `tick.log`: algorithm errors.
- `st_review.py`: the measurements behind `review`. `test_st_extra.py`: tests
  for everything beyond the original engine tests.
- `st_guard.py` and `versions/`: the safety harness for code changes and its backups.
- The every-minute task is the Windows scheduled task `StocksWeekBot`. If
  `status` shows prices more than a few minutes old while the market is open,
  check `tick.log` and `Get-ScheduledTask StocksWeekBot` (it must be Ready, not
  Disabled; `Enable-ScheduledTask -TaskName StocksWeekBot` turns it back on).
  Any CLI command also catches the account up, so a stalled task delays fills
  but does not lose them. Outside market hours the task looks only twice an hour.

## Final run (Tue 15 Dec, 22:10 CET)

0. Check the date first. If today is before Tue 15 Dec 2026, this run was
   started by mistake: reply with one line saying so and stop. Do not run
   `finish`.
1. Run `status`, then `finish` (closes anything still open), then `report` and `review`.
2. Log a closing `decide`: result, what worked, what did not, and how much of
   the outcome was luck versus analysis.
3. Log a closing `learn --kind process`: which lessons from the week changed
   results for the better, which did not, and how far a sample this small can
   be trusted. No code changes in this run.
4. Run `dashboard`. Then read `schedule.json` in this folder and delete each
   scheduled task listed there (`delete_scheduled_task`), and run
   `Unregister-ScheduledTask -TaskName StocksWeekBot -Confirm:$false`.
5. Render `snapshot.html` in the thread as in step 8 above, and reply with the
   verdict: final account value, the trade list, what the bot learned over the
   week, and an honest read of what the week shows.
