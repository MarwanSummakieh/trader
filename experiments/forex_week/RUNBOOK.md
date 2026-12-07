# Forex week experiment: runbook for each check-in

**Goal:** grow a fake $100 as far as possible between Mon 7 Dec and Fri 11 Dec
2026 by trading forex on paper. There is no profit cap; $200 is only the first
milestone. No real money, no broker, no real orders.

Every check-in has **two jobs**:

1. **The market.** Read the news, form a thesis, place and manage trades.
2. **The bot itself.** Grade how the trades, the forecasts and the algorithm
   performed, and change the playbook or the code so the next check-in is
   better than this one. What one run learns, the next run starts from.

The user has asked for maximum risk, since nothing real is lost. What they care
about most is the **theory behind each decision and being able to see it**. So
every decision and every lesson must be drawn or written down, not just acted on.

Division of labour: **you are the strategist** (news, thesis, direction, levels)
and **the algorithm is the executor**. A scheduled task runs `fx_paper.py tick`
every minute. It replays the new 1-minute bars and executes whatever is resting
in the account: stop losses, targets, trailing stops, pending entry orders,
OCO pairs, timed exits and the margin stop-out. It makes no decisions of its
own, so anything that must happen between check-ins has to be left as an order.

## Fixed rules (enforced by `fx_paper.py`, checked by `fx_guard.py`)

- Start $100, account in USD, max leverage 100:1, everything is liquidated when
  equity falls to 50% of used margin.
- Pairs: EURUSD, USDJPY, GBPUSD, AUDUSD, USDCAD, USDCHF, NZDUSD, EURJPY, GBPJPY, EURGBP.
- Prices are Yahoo 1-minute bars as mid, with a fixed spread per pair. Fills are
  conservative (stop before target in the same bar, gaps fill at the bar open).
- Overnight financing (swap) is not modelled.
- Window: Sun 6 Dec 22:00 UTC to Fri 11 Dec 21:00 UTC. Anything still open at
  the end is closed automatically.

## Hard limits for every run

- Trade only through the CLI below. Never edit `state.json`, and never restart
  the account, even after a wipe-out. A bust is a result.
- What may be improved: `PLAYBOOK.md` freely; the code in `fx_paper.py`,
  `fx_chart.py`, `fx_review.py` and `test_fx_extra.py` only through
  `fx_guard.py` as described in step 7.
- What may never change: the fixed rules above, how existing fills work,
  `test_fx_paper.py`, `fx_guard.py`, `guard.seal.json` and this runbook. An
  improvement makes the bot trade better under the same rules. Making the
  rules easier is not an improvement, it is a fake result.
- Touch nothing else in this repository (it holds the user's live ETF bot work,
  with uncommitted changes). No git commands that change anything.
- Never place a real order or use any broker or credential.

## CLI (run from `C:\Users\marwan\Documents\trader`, all times UTC)

Prefix every command with `.venv\Scripts\python.exe experiments\forex_week\fx_paper.py`.

```
status                      account, positions, pending orders (also reports fills since last run)
quotes                      all pairs: price, 1h/24h/5d change, range, hourly ATR, trend
review                      self-review: trade post-mortems, forecast scores, executor health, lessons
open EURUSD long --lev 40 --sl-pips 20 --tp-pips 60 --trail 25 --trail-after 20 --note "thesis"
order EURUSD long stop 1.0865 --lev 50 --sl-pips 15 --tp-pips 50 --oco fomc --expire 2026-12-09T21:00 --note "thesis"
order USDJPY short limit 161.40 --lev 30 --sl 161.90 --tp 160.20 --note "thesis"
modify 3 --sl 1.0815 --trail 20          (--trail 0 switches trailing off)
close 3 --note "why"     close-all     cancel 5     cancel-all
level EURUSD 1.0876 "Friday high"        horizontal line on the chart
zone EURUSD 1.0790 1.0800 "Demand zone"  shaded band
line EURUSD 2026-12-04T09:00 1.0890 2026-12-07T08:00 1.0850 "Falling highs"   trend line, extended right
event 2026-12-09T19:00 "Fed decision"    vertical marker on every chart
unmark 12 13             unmark --pair EURUSD      remove drawings
decide --pair EURUSD --expect down --title "Short euro into the Fed" --text "news, thesis, plan, what proves it wrong"
learn --kind strategy --title "Stops were inside the noise" --text "evidence, then what changed" --trades 3 5
dashboard                redraw the page     report     finish
```

Sizing and stops: `--lev` is a multiple of equity (for an order, equity at the
moment it fills, shrunk to the margin that is free). `--sl-pips` / `--tp-pips`
are distances from the entry. `--trail N` trails the stop N pips behind the best
price, starting after `--trail-after` pips of profit. `--close-at TIME` exits at
that time whatever the price. `stop` orders enter on a breakout through the
price, `limit` orders on a pullback to it. Orders sharing an `--oco` name cancel
each other when one fills. A `REJECTED:` line means nothing happened.

`decide --expect up|down` records a directional forecast for the pair. `review`
scores it 4 and 24 hours later, whether or not a trade was taken. `learn
--kind` is `strategy` (a playbook rule changed), `algorithm` (code changed) or
`process` (how the check-in itself is done).

## Each check-in

### Part A: the market

1. Run `status`. If it says FINISHED, reply with one line saying so and stop.
   If `experiments\forex_week\versions\OPEN` exists, an earlier run stopped in
   the middle of a code change: run `fx_guard.py finish` (see step 7) first.
2. Look back before looking forward. Run `review`, read `PLAYBOOK.md` in full,
   and read the tail of `journal.md` for the standing thesis and what the
   previous run planned. Then run `quotes`.
3. Search the web for what is driving FX right now: today's and tomorrow's
   economic calendar with times and consensus, central-bank headlines, the
   reaction to anything just released, and risk sentiment. Use a few targeted
   searches. Check the date on everything; discard anything not from this week.
   Mark upcoming releases that matter with `event`.
4. Decide, following the rules in force in `PLAYBOOK.md`, and leave the account
   able to run itself until the next check-in. If you knowingly break a
   playbook rule, say so in the decision text and why. If the best available
   setup is poor, staying flat is a decision too.
5. Draw the reasoning: `level`, `zone` and `line` for the prices the thesis
   rests on, and remove drawings that no longer matter with `unmark`.
6. Log it with `decide`: the title is the action, the text covers what the news
   said, why this trade, the plan and levels, and what would prove it wrong.
   Write it for a reader who is learning how the reasoning works. Add
   `--expect up|down` whenever there is a directional view. Log a `decide` even
   when the decision is to hold or stay flat.

### Part B: the bot itself

7. Improve the bot. Do this after the trades are placed, never before.

   a. **Grade.** For each trade closed and each forecast scored since the last
      check-in, work out what it shows. The verdict line in `review` is a hint,
      not the answer: compare it with the thesis and the chart. Separate three
      causes: the analysis was wrong (direction), the plan was wrong (stop,
      target, size, timing), or the algorithm let the plan down (late, missing
      a feature, a bug). Check the executor line too: late runs, feed gaps,
      errors in `tick.log`.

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
      .venv\Scripts\python.exe experiments\forex_week\fx_guard.py begin "what and why"
      ... edit the code, and add a test for it to test_fx_extra.py ...
      .venv\Scripts\python.exe experiments\forex_week\fx_guard.py finish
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
   `C:\Users\marwan\Documents\trader\experiments\forex_week\snapshot.html`, look
   at the image to confirm the lines are where you meant them, then call
   `html_render` on the same path with the returned content height (2000 at most).
9. Reply in a few lines: account value and change since the start, what the
   algorithm filled since the last run, what you decided and why, what is
   resting in the account, what you learned about the bot and what you changed
   (or that nothing needed changing), and what you are watching next.

## Scheduled check-ins (this machine's local time, CET = UTC+1)

- 09:10 Mon to Fri: London open.
- 14:45 Mon to Fri: just after the 14:30 US data slot.
- 20:40 Mon to Thu: New York afternoon (on Wed this is after the Fed statement).
- 21:30 Fri: final run.

Calendar notes gathered on 5 Dec, to be verified in the Monday run: RBA and
Bank of Canada decisions on 8 to 9 Dec, Fed decision with projections on Wed
9 Dec at 20:00 CET (press conference 20:30), US CPI on Thu 10 Dec at 14:30 CET,
possibly an SNB decision the same week. ECB and BoE look to be the week after.

## Where things are

- `PLAYBOOK.md`: the strategy in force. Read every run, edit when the evidence says so.
- `dashboard.html`: live page for the user, reloads every minute. The
  every-minute task also uploads it to the user's trader website, where it is
  shown at https://trader.marwansummakieh.me/forex (`fx_publish.py`; problems
  go to `publish.log`; do not edit either). Nothing in a check-in depends on it.
- `snapshot.html`: the same page without the reload, for `html_render`.
- `snapshots/`: a copy of the page saved at every `decide`.
- `journal.md`: every action, decision and lesson in text. `tick.log`: algorithm errors.
- `fx_review.py`: the measurements behind `review`. `test_fx_extra.py`: tests
  for everything added after the original engine.
- `fx_guard.py` and `versions/`: the safety harness for code changes and its backups.
- The every-minute task is the Windows scheduled task `ForexWeekBot`. If
  `status` shows prices more than a few minutes old while the market is open,
  check `tick.log` and `Get-ScheduledTask ForexWeekBot` (it must be Ready, not
  Disabled; `Enable-ScheduledTask -TaskName ForexWeekBot` turns it back on).
  Any CLI command also catches the account up, so a stalled task delays fills
  but does not lose them.

## Final run (Fri 21:30 CET)

1. Run `status`, then `finish` (closes anything open), then `report` and `review`.
2. Log a closing `decide`: result, what worked, what did not, and how much of
   the outcome was luck versus analysis.
3. Log a closing `learn --kind process`: which lessons from the week changed
   results for the better, which did not, and how far a sample this small can
   be trusted. No code changes in this run.
4. Run `dashboard`, then upload the final page to the website once:
   `.venv\Scripts\python.exe experiments\forex_week\fx_publish.py --force --verbose`
   (a "rejected" or "failed" result is not a blocker; mention it in the reply).
   Then read `schedule.json` in this folder and delete each scheduled task
   listed there (`delete_scheduled_task`), and run
   `Unregister-ScheduledTask -TaskName ForexWeekBot -Confirm:$false`.
5. Render `snapshot.html` in the thread as in step 8 above, and reply with the
   verdict: final account value, the trade list, what the bot learned over the
   week, and an honest read of what the week shows.
