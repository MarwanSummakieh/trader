# Playbook: how the bot currently trades

This is the strategy the check-ins follow. It is meant to change. Every
check-in reads it before deciding and, after reviewing the results, may edit
it. Each edit is logged with `fx_paper.py learn` so the user can see what
changed and why on the dashboard.

Version 7, Tue 8 Dec 2026 evening (version 1 was written Sat 5 Dec before any
trade). Rules 1 to 12 are still starting guesses. Rule 13 was added after the
first check-in ran 70 minutes late. Versions 3 to 6 changed no rule. Version 7
changes how rule 11 is carried out (brackets are placed asleep, with
`--active-from`), because the tool for it now exists; no rule was changed on
results. The score after two days: one closed trade (18, EURUSD long, -1.01R),
one open (26 and 36, USDCHF long, about +$4), three forecasts scored and all
three wrong. Still one closed trade, so what the results show is written under
"Open questions", each with the rule change a second result would trigger.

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
    Place both with `--active-from` five minutes before the release (see
    Tools), so that drift in the hours before cannot fill one side. Size and
    stop width for a bracket are still open: see the RBNZ test under "Open
    questions".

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

- With the daily trend or against it? Trade 18 bought EURUSD on a one-week
  idea (dollar holders trim before a fully priced Fed hike) while the pair was
  down 6.6% in three months and sitting at 8% of its three-month range. The
  counter-move lasted one day and the trade lost its full stop. Nothing the
  check-in looked at showed the three-month picture: `quotes` covers five
  days. `quotes --daily` now prints it (see Tools), and step 2 of every
  check-in runs it. Result 1: trade 18, against the daily trend, -1.01R.
  Result 2 will be trade 26 (USDCHF long, with the daily trend, opened 8 Dec
  13:48 UTC). If trade 26 wins, or a second counter-trend trade loses, add to
  rule 6: "the daily trend in `quotes --daily` must not point against the
  trade, unless the decision names the event that is expected to turn it and
  the size is halved". If trade 26 also loses, trend direction is not the
  explanation and this question is dropped.
  Update 8 Dec 19:45 UTC: trade 26 is open and about level (see below). One
  result against the idea that trend direction explains everything: forecast
  6 called EURUSD down, with the daily trend, and was 18 pips wrong after four
  hours. So "with the daily trend" is not enough on its own either. Trade 26
  cannot settle this question, the flat-trade question and the pre-release
  question below all at once: if it wins, this question gets its second
  result; if it sits in its box until the timed exit, that is evidence for
  the pre-release question, not for this one; if it is stopped, check first
  whether the dollar fell everywhere (pre-Fed positioning) or only against
  the franc (the thesis was wrong).
- Do level breaks mean anything in the two days before a top-tier release?
  EURUSD broke out of Monday's box upward (trade 18, decisions 1 to 4) and
  then downward (decision 6), and both breaks reversed: the first after 25
  hours, the second after 2 (a 27-pip jump back into the box between 15:40
  and 16:00 UTC on 8 Dec). Two forecasts wrong the same way, which meets the
  two-result standard in number, but they are the same pair in front of the
  same event, and no rule I could write would have stopped both (the second
  call had the hourly and the daily trend with it). So no rule yet. The third
  case is USDCHF: trade 26 bought a break of 0.8545 and has built the same
  kind of box on top of it (0.8538-0.8545 under, 0.8561-0.8563 over). If that
  break also goes nowhere before the Fed: add to rule 6 "in the 36 hours
  before a top-tier US release, a broken level is not a reason to enter a
  dollar pair; buy or sell the edges of the range with limit orders, or wait
  and bracket the release (rule 11)".
- The London fix. On 8 Dec between 15:40 and 16:00 UTC, with no news, the
  dollar was sold in every pair at once (EURUSD +27 pips, USDCHF -25) and half
  of it came back within two hours. That was the largest move of the day and
  it is what filled the add-on limit at 0.8543 and came within 9 pips of the
  stop. One observation. Look at the same 20 minutes on Wed and Thu: if it
  repeats, rest pullback limits for that window instead of entering before
  it, and never leave a stop within 25 pips of the price going into 15:40.
- When a level has held several times, is the next test a buy or a warning?
  Trade 18's floor (1.0859-1.0863) turned price up three times and broke on
  the fourth test, 3.5 hours after decision 4 had listed the warning signs
  (third test, bad German data, euro no longer leading) and held anyway. One
  case. If it happens again: at the third test of the level a trade leans on,
  with the news turning against it, cut to half or move the stop to just
  behind the level instead of holding the full size.
  Running count for trade 26: the band 0.8538-0.8545 has been tested from
  above twice (8 Dec 10:20-11:10, low 0.8539; 16:11, low 0.85378) and held
  both times, with the news not turning. A third test with the news turning
  (a soft dollar going into the Fed) is the case this question describes.
- Are stops at 0.8 of hourly ATR wide enough, or do trades get stopped and
  then go on to the target? (`review` counts "stopped-then-right".)
  First observation, 7 Dec: position 18's stop is 24 pips away, set by a
  level (under the breakout zone), and survived a 21-pip pullback. A stop at
  the 0.8-ATR minimum (about 10 pips, at 1.0861) would have been hit at 15:08
  UTC, after which price made a new day high. (Lesson 5 says 13:02; the 13:02
  low missed that stop by a pip, 15:08 is the one that reaches it.) One trade,
  still open: no change, but it argues for "level first, ATR as the floor".
  Closed 8 Dec 11:44 UTC by that stop at 1.08467. Price went 8 pips further
  (1.0839) and was back at 1.0854 two hours later, so it was not "stopped then
  right" (the target was 75 pips away) and the stop was not noise either: it
  sat under the level whose loss ended the idea. Count for this question:
  one stop, placed by a level, correct.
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
  8 Dec: the first limit entry (order 27, USDCHF 0.8543) filled at its own
  price, slip 0.0. Count: stop entries 1, average slip 4.2 pips; limit
  entries 1, slip 0. The RBNZ bracket (orders 37/38) is the next stop entry
  if it fills, and the first on a pair that prints only every second minute.
- Stop-loss exits use the same rule (a gapped stop fills at the bar open), so a
  stop on EURUSD can also cost a few pips more than planned. First stop exit,
  8 Dec: stop 1.08470, filled 1.08467, 0.3 pips. Price was drifting, not
  jumping. Still to see: a stop hit during a release.
- How much of each winner's best move is kept with the current trailing rule?
- Does the every-minute algorithm react fast enough around releases, given how
  old Yahoo's newest price is on average? And what does a release bracket
  (rule 11) really get on this feed? First live test: RBNZ, Wed 9 Dec 01:00
  UTC, orders 37/38 on NZDUSD (buy stop 0.5427, sell stop 0.5396, 18-pip
  stops, about 13x, placed 5 hours early because `--active-from` did not
  exist yet). Read at the next check-in, from the bars and ENTRY FILLS:
  (1) did a side fill before 01:00 (drift: the reason for `--active-from`);
  (2) the slip between the order price and the fill; (3) if filled, was it
  stopped within ten minutes (whipsaw) or did it run; (4) how far the first
  print after 01:00 was from the last one before it. What it decides for the
  Fed and CPI brackets: if the slip is larger than half the stop, widen the
  stop by the slip or do not bracket that pair; if no side fills and the
  move stayed inside 12 pips, the distance is right and the release was
  simply as expected. One release is one case: use it to set the Fed
  bracket's numbers, not to change rule 11.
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
  Update 7 Dec 19:45 UTC: a third and larger pullback, 21.3 pips (1.0880 at
  11:47 to 1.0859 at 15:08, ATR1h about 12), after which price made a new day
  high of 1.0881. Position 18's trail is now 27 pips (1.25 x 21.3, decision
  3). Still price only: the trade has never been 20 pips ahead (best +10), so
  no trail has switched on yet and none of this is a trade result. The test
  is unchanged. One thing to watch against the idea: the formula only ever
  widens. If the largest pullback keeps growing, the "trail" ends up no
  tighter than the original stop and protects nothing; if that happens on
  trade 18, the answer is a cap (for example the initial stop distance), not
  a wider trail.
  Update 8 Dec 19:45 UTC, USDCHF: the largest pullback inside the rise is now
  25 pips (0.8563 at 15:36 to 0.85378 at 16:11, at the London fix) with ATR1h
  reading 13. Trade 26 trails 23 pips, which that pullback would have cut had
  the trail been on (it was not: the trade has never been 23 pips ahead). The
  formula now gives 31, above the stop distance, so the cap applies and the
  formula has stopped saying anything: on both trades it ended at "the trail
  equals the stop". After two days no trail has ever switched on, so this
  question has price observations on two pairs and still no trade result.
  What the observations do agree on: pullbacks inside a move here run to
  about twice the printed ATR1h (21 against 12, 25 against 13), so "about
  one hourly ATR" in rule 9 is too tight on both pairs. Rule 9 stays as
  written until a trade shows it, and stays overridden in the meantime.
- How to read the forecast score. Decisions 1, 2 and 3 are all "EURUSD up" for
  the same trade, made 4 and 6 hours apart. `review` scores each one, so three
  right answers would be one thesis counted three times. Until a different
  pair or direction has been called, read the score as one forecast, and do
  not use it as the second result that the two-result standard asks for.
  From 8 Dec 13:49 UTC there is a second thesis: decision 5 (USDCHF up) and
  decision 6 (EURUSD down, no trade). Those two are one dollar view as well,
  so the week so far holds two independent forecasts: "dollar falls before
  the Fed" (decisions 1 to 4: flat, flat, flat, wrong) and "dollar trend
  resumes" (decisions 5 and 6, not scored yet).
  Correction 8 Dec 19:45 UTC: decisions 5 and 6 were not one view. Within
  two hours the euro rose 27 pips against the dollar while the franc kept
  losing to both, so forecast 6 (EURUSD down) is wrong at four hours (-18)
  and forecast 5 (USDCHF up) is flat (+3). USDCHF is a bet on the franc
  being unwanted, not on the dollar being strong. Before calling two pairs
  "the same bet", check the cross between them (here EURCHF): if it is
  moving, they are two bets. The week holds three theses: "dollar falls
  before the Fed" (wrong), "the franc is the weakest major" (decisions 5 and
  7: flat so far) and "the euro breaks down" (decision 6: wrong at four
  hours, 24-hour score pending). `review` reads decisions 1 to 6 as flat,
  wrong, flat, wrong, flat, wrong: 0 right of 3 scored. That number is two
  ideas on one pair, not three independent failures, but it is still zero.
- Late check-ins: the first run arrived 70 minutes after the London-open
  breakout, so only a pullback or a second breakout was left to trade. Do the
  orders placed late do worse than a market entry at the open would have?
- What does waiting for a resting order cost (rule 7)? First measurement,
  8 Dec: decision 1 called EURUSD up at 1.0858 and the forecast scored right
  (+15 pips at 4 hours, +8 at 23 hours). The trade from the same decision is
  losing 6 pips, because the pullback limit at 1.0846 never filled and the
  breakout stop filled at 1.08712: 13 pips above the price at which the call
  was made, more than half the stop distance. A market entry at the decision
  would be about level now. So on this trade the analysis was right and the
  entry plan gave the edge away. One trade: no rule change. If a second
  right forecast is paired with an entry 10 pips or more worse than the
  decision price, change rule 7 to "enter part at market when thesis and
  chart already agree, and rest an order for the remainder".
  Correction 8 Dec 13:50 UTC, after the trade closed: the forecast was right
  for four hours only. At 24 hours it scored flat (-2 pips), and the three
  later calls of the same thesis scored flat, flat and wrong. So lesson 7's
  "analysis right, entry gave the edge away" was too kind to the analysis. A
  market entry at 1.0858 with the same stop would have been stopped as well,
  for 11 pips instead of 24.6: the entry made the loss bigger, the direction
  caused it. The entry cost is still real and still one case. Trade 26 tests
  the proposed rule directly: 60x at market at the decision, 40x on a limit
  9 pips lower. Compare the two parts when it closes.
  Half-time result, 8 Dec 19:45 UTC: the limit filled 2 hours 10 minutes
  after the market part, 9.8 pips better (0.8543 against 0.85528), and price
  is back where the market part was bought. So this time waiting was paid,
  the opposite of trade 18, where the pullback never came. One case each
  way, which is what the split is for: the market part is in if there is no
  pullback, the limit part improves the average if there is one. The filled
  size came out at 33x instead of 40x, because the order is sized on the
  margin still free when it fills. Final comparison when the trade closes.
- How long is a trade allowed to do nothing? Position 18 has sat in a 20-pip
  box (1.0861 to 1.0881) for 19 hours at about 100x. The only time limit on
  it is the exit before the Fed. Not a result yet; when it closes, check
  whether the outcome was already visible after the first 6 to 8 flat hours
  (which would argue for a time stop) or whether the wait was paid.
  Answer for trade 18: the wait was not paid. Against the entry it stood at
  -2 pips after 6 hours, +8.5 after 8 (its best), 0 after 12, -3 after 16,
  +3 after 20, then lost the full 24.6 after 25 hours. The outcome was not
  visible at 8 hours, but a breakout that is no further than half its stop
  distance ahead after 8 hours had already stopped being a breakout. One
  case. If trade 26 or a later trade also sits flat for 8 hours and then
  loses: add an exit rule "a breakout trade that is not ahead by half its
  stop distance 8 hours after entry is closed at market" (and build it as a
  flag, see Ideas).
  Second case running: trade 26 entered 8 Dec 13:48 UTC with a 24-pip stop,
  so the test is whether it is 12 pips ahead (0.8565) at 21:48 UTC. At 19:45
  it was 2 pips ahead after touching +9. The next check-in reads the price
  at 21:48 from the bars and writes the answer here, whatever the trade does
  afterwards; the rule is only added if it failed the test and then lost.

## Tools the bot has built for itself

- `order ... --active-from TIME` (built 8 Dec evening): an order that sleeps.
  Before TIME (UTC) the executor does not look at it, whatever the price
  does; from the first bar at or after TIME it is an ordinary order. It can
  still expire while asleep, and an OCO partner filling still cancels it.
  If the market is already past its price at the moment it wakes (a buy stop
  with the price above it, a sell stop with the price below it), it is
  cancelled instead of filled late, with "cancelled: price was already past
  it when it switched on" in the journal; the other side of a bracket stays.
  `status`, the chart label and the orders table show "asleep until ..."
  while it sleeps. Orders without the flag behave exactly as before.
  Use for every release bracket (rule 11):
  `order EURUSD long stop 1.0895 --lev 50 --sl-pips 20 --tp-pips 50 --oco fed
  --active-from 2026-12-09T18:55 --expire 2026-12-09T19:30`, and the same
  for the sell side. Times for this week: Fed bracket from the Wed 13:45
  check-in, awake 18:55, expire 19:30 (the timed exit at 18:30 frees the
  margin first; `--lev` is applied to the equity at the fill). CPI bracket
  from the Thu 08:10 check-in, awake 13:25, expire 14:00. Choose the bracket
  prices from the range as it is when the order is placed and say so in the
  decision: if the range moves before the release, the side the price has
  passed cancels itself and the bracket becomes one-sided. Not yet used on
  the live account: the RBNZ bracket of 8 Dec was placed before it existed.
- `quotes --daily` (built 8 Dec): under the normal table, a second one from
  three months of daily bars per pair: change over one and three months, the
  three-month low and high, where the price sits in that range (0% = at the
  low), the daily trend (price against its 20- and 50-day averages) and how
  many daily closes in a row have gone the same way. Run it in step 2 of
  every check-in instead of plain `quotes`. Read it before forming a thesis:
  a trade against `trendD` is a bet on a turn and has to say what turns it.
  It downloads from Yahoo when asked (a few seconds); a pair that fails
  prints "no daily data" and nothing else is affected. Plain `quotes` and
  the every-minute run do not use it.
- `review` section ENTRY FILLS (built 7 Dec, no flag needed): for every entry
  that came from a resting order, the order price, the price filled, the slip
  in pips and its cost in dollars, plus the average by entry kind (stop or
  limit). Covers open positions as well as closed trades. Read it in step 2
  to answer the breakout-or-pullback question above.
- File swaps that outlast a lock (built 7 Dec evening, no flag needed). The
  executor writes the account, the page and the price cache to a temporary
  file and swaps it in. On Windows the swap fails while any other program has
  the old file open. At 16:19 UTC that stopped a whole every-minute run before
  it had replayed a single bar, with the 100x position resting. Now every swap
  is retried for about a second, and if the price cache still cannot be
  written the run carries on with the bars in memory and writes "price cache
  not saved, run continued" to `tick.log`. A failure to save the account
  itself still stops the run, on purpose. If that line shows up in the
  `review` executor section more than a few times a day, find out what is
  holding the file.

## Check-in mechanics

- PowerShell 5.1 drops double quotes inside an argument, so a `--text` or
  `--title` containing "quoted words" is split and the command fails with a
  usage error (nothing is logged; happened on decision 3). Use single quotes
  inside the text, and build long texts in a `@'...'@` here-string.
- When a command's output is piped to `Select-Object -First N`, the exit code
  can be non-zero although the command worked. Check the printed result, not
  the exit code.
- Every drawing command prints the whole account status after its own line.
  Pipe each one to `Select-Object -First 1` to keep the output readable.
  (This note said `-Last 1` until 8 Dec evening. That shows the last line of
  the status, "Closed trades: ...", and hides whether the drawing was added.
  With `-First 1` the exit code is non-zero although the command worked, as
  in the note above.)
- After drawing, check the times written in the labels against the bars, not
  from memory: on 8 Dec a label said 15:20 for a move that happened at 15:50
  and had to be redrawn.
- Step 2 uses `quotes --daily`, not plain `quotes` (see Tools).

## Ideas for the algorithm

Build one only when `review` shows the problem it would solve.

- BUILT 8 Dec evening: orders that switch on at a set time (`--active-from`,
  see Tools).
- NEXT, if the open question on flat trades gets its second case (trade 26,
  answer due at the Wed 08:10 check-in): a time stop for trades that go
  nowhere (`--flat-exit HOURS:PIPS`: close at market if the trade is not PIPS
  ahead HOURS after entry). Opt-in per position.
- A bracket whose prices are set when it wakes, not when it is placed
  (`--around-range MINUTES:PIPS`: buy stop PIPS above and sell stop PIPS below
  the high and low of the last MINUTES). `--active-from` fixes the drift
  problem but the prices are still chosen hours early. Build only if a
  sleeping bracket loses a side to "price was already past it" on a release
  that then moved.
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
- `review`: next to each forecast, the price when the call was made against
  the price at which the trade from that decision filled (the cost of
  waiting for the order). Worked out by hand on 8 Dec for one trade; build it
  when there is a second trade to compare.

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
- v4, Mon 7 Dec 19:50 UTC (end of day 1): no rule changed. Day 1 produced one
  open trade (flat), no closed trade, one forecast right and one flat. Added
  the third pullback observation and a caution about the trail formula, a
  note on reading overlapping forecasts as one, and a "Check-in mechanics"
  section. Second code change: file swaps are retried and a price-cache
  failure no longer stops an every-minute run (fix for the 16:19 UTC error).
- v5, Tue 8 Dec 08:15 UTC: no rule changed and no code changed. Nothing
  filled or closed overnight; the executor ran every minute with no error
  after Monday's fix. Two open questions added (what waiting for a resting
  order cost on trade 18: 13 pips against a forecast that scored right; and
  whether a flat trade needs a time limit) and one `review` idea.
- v6, Tue 8 Dec 13:55 UTC: first closed trade (18, EURUSD long, -1.01R,
  stopped 11:44 UTC). No rule changed: one trade. Graded as a direction
  error (a counter-trend idea that lasted a day), made larger by the entry
  and not caused by the executor. Two open questions added (with or against
  the daily trend; a level tested for the third or fourth time), three
  updated with the trade's result (stop width, cost of waiting, flat
  trades), each with the rule a second case would trigger. Third code
  change: `quotes --daily` shows the one- and three-month trend, which
  nothing in the check-in showed before. Next code idea written down with
  its deadline: orders that switch on at a set time, for release brackets.
- v7, Tue 8 Dec 19:50 UTC (end of day 2): no rule changed on results. Day 2:
  one trade closed (-1.01R), one opened in two parts and about level, the
  first limit fill (no slip), forecasts 0 right of 3 scored. Rule 11 now
  says brackets are placed asleep with `--active-from` (fourth code change,
  built this run), after the RBNZ bracket had to be left live five hours
  early. Two open questions added (level breaks before a top-tier release:
  two EURUSD breaks reversed, USDCHF is the third case; the London fix),
  eight updated, with what the RBNZ bracket has to show before the Fed and CPI
  brackets are sized. Corrected: decisions 5 and 6 were two bets, not one;
  the mechanics note that said `-Last 1`.
