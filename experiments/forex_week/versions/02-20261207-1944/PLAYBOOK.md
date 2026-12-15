# Playbook: how the bot currently trades

This is the strategy the check-ins follow. It is meant to change. Every
check-in reads it before deciding and, after reviewing the results, may edit
it. Each edit is logged with `fx_paper.py learn` so the user can see what
changed and why on the dashboard.

Version 3, Mon 7 Dec 2026 (version 1 was written Sat 5 Dec before any trade).
Rules 1 to 12 are still starting guesses with no closed trade behind them.
Rule 13 was added after the first check-in ran 70 minutes late. Version 3
changed no rule: it records what the first fill showed and one new measurement.

## Rules in force

### Sizing and stops
1. Risk is meant to be high: 30x to 100x leverage on a strong thesis. At 100x a
   50-pip adverse move ends the account, so the stop distance has to fit the
   leverage.
2. Every trade has a stop. Put it beyond a price that would prove the thesis
   wrong (a drawn level), and at least 0.8 of the pair's hourly ATR from the
   entry (`quotes` prints ATR1h), so ordinary noise does not take it out.
3. Size so that the stop costs 15% to 30% of the account.
4. At most two positions at once, and not two that are the same dollar bet.

### Entries
5. Fewer, larger, catalyst-driven trades beat many small ones; every trade
   pays the spread.
6. Trade only where the news thesis and the chart agree: the hourly trend in
   `quotes` points the same way, or price has just broken a drawn level.
7. Prefer resting orders to market orders: a `stop` order to join a breakout,
   a `limit` order to enter on a pullback to a level.

### Exits
8. The target is at least twice the stop distance.
9. Trail the stop once the trade is ahead by the amount risked
   (`--trail-after` = stop distance, `--trail` about one hourly ATR).

### Around scheduled news
10. Before a top-tier release (Fed, CPI, payrolls, a central-bank decision),
    either be flat or hold only what the release cannot stop out.
11. To trade the release itself, bracket the pre-release range with an OCO
    pair of stop orders 10 to 15 pips outside it, expiring 30 minutes after.

### Forecasts
12. Whenever a decision has a directional view on a pair, log it with
    `decide --expect up|down`, even when no trade is taken, so the analysis is
    scored separately from the execution.

### Surviving a missed check-in
13. This PC sleeps, and a check-in can start hours late or not at all (Mon
    7 Dec: asleep 05:08 to 09:08 UTC, London-open run started 70 minutes
    late). Fills are replayed at the right prices afterwards, but nobody is
    there to decide. So never leave anything that needs the next check-in to
    stay within the rules:
    - every resting order carries `--expire`;
    - every order or position that must not be held through a top-tier
      release (rule 10) carries `--close-at` 30 minutes before it;
    - at each check-in, read the plan as if the next two runs will not happen.

## Tried and dropped

Nothing yet.

## Open questions to test this week

- Are stops at 0.8 of hourly ATR wide enough, or do trades get stopped and
  then go on to the target? (`review` counts "stopped-then-right".)
- Do breakout (`stop`) entries or pullback (`limit`) entries do better here?
  First data point, 7 Dec: the breakout stop at 1.0867 filled at 1.08712, 4.2
  pips worse ($3.91, 3.9% of the account), which stretched the stop distance
  from 20 to 24 pips and cut the reward-to-risk from 2.75 to 2.1. Cause is the
  price feed, not a bug: Yahoo's EURUSD minute bars are one print each on a
  grid of about 1.2 pips, and price moves in jumps (half of them one step, one
  in ten 2.4 pips or more, the largest that day 4.7). A stop order fills at the
  first print past its price, so breakouts, which happen on the big jumps, pay
  the most. A limit order fills at its own price. `review` now lists this
  under ENTRY FILLS. If a second stop entry slips 3 pips or more: prefer limit
  entries on EURUSD, or size stop entries as if filled 4 pips late.
- Stop-loss exits use the same rule (a gapped stop fills at the bar open), so a
  stop on EURUSD can also cost a few pips more than planned. Not seen yet.
- How much of each winner's best move is kept with the current trailing rule?
- Does the every-minute algorithm react fast enough around releases, given how
  old Yahoo's newest price is on average?
- Is the ATR1h that `quotes` prints the right yardstick for rules 2 and 9? At
  the London open on 7 Dec it read 8.5 pips for EURUSD because it was averaged
  over a quiet Asian night, while the 08:00 UTC bar alone ranged 28 pips. The
  first trade (orders 16/17) trails 15 pips instead of "about one ATR" for
  that reason. Evidence needed: does a 15-pip trail get cut by noise, and
  would 8 to 9 pips have been cut sooner? One observation so far, no rule change.
  Update 7 Dec 13:50 UTC: inside the intact up-move EURUSD pulled back 12 pips
  (09:10 to 09:40) and 18 pips (11:47 to 13:02) while ATR1h read 8.5 and then
  11.9. Both pullbacks were bigger than one ATR, so a one-ATR trail would have
  been cut twice by a move that did not threaten the trade. Position 18's trail
  was widened from 15 to 22 pips (decision 2). These are price observations,
  not trade results. If trade 18 or the next trade confirms it (the wider
  trail keeps a winner that the narrow one would have cut), change rule 9 to
  "trail 1.25 times the largest pullback seen in the move so far".
- Late check-ins: the first run arrived 70 minutes after the London-open
  breakout, so only a pullback or a second breakout was left to trade. Do the
  orders placed late do worse than a market entry at the open would have?

## Tools the bot has built for itself

- `review` section ENTRY FILLS (built 7 Dec, no flag needed): for every entry
  that came from a resting order, the order price, the price filled, the slip
  in pips and its cost in dollars, plus the average by entry kind (stop or
  limit). Covers open positions as well as closed trades. Read it in step 2
  to answer the breakout-or-pullback question above.

## Ideas for the algorithm

Build one only when `review` shows the problem it would solve.

- Move the stop to break-even after a set profit (`--be-after`).
- Close part of the position at a first target and let the rest run.
- Stops and trails given in ATR instead of pips.
- Add to a winning trade automatically at set distances (a pyramid ladder).
- A `quotes` column for the distance to the nearest drawn level.
- `review` executor line: report the longest gap between runs even when
  nothing was resting. On 7 Dec it said "late 0 times" although the PC had
  slept four hours, because lateness is only counted while something rests.
  Harmless that night (account was empty); build it if a gap ever overlaps an
  open position.
- An ATR in `quotes` taken from the active session only (or the last 3 hours)
  next to the current one, if the open question above is confirmed.

## Change history

- v1, Sat 5 Dec: starting rules. No evidence yet.
- v2, Mon 7 Dec 09:25 UTC: added rule 13 (plans must survive a missed
  check-in: `--expire` on orders, `--close-at` before top-tier releases) after
  the PC slept through the scheduled London-open start. Two open questions and
  two algorithm ideas added. No trade rules changed: no trades closed yet.
- v3, Mon 7 Dec 13:55 UTC: no rule changed (one fill and no closed trade is
  not enough). Recorded the 4.2-pip slip on the first stop entry and its
  cause, and the two pullbacks that were larger than one hourly ATR, both as
  open questions with the rule change each would lead to. First code change:
  `review` now reports entry slippage.
