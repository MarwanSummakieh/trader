# Forex week experiment journal

Paper account, $100 start, no profit cap, maximum risk by the user's request.
Runs Sun 6 Dec 22:00 UTC to Fri 11 Dec 2026 21:00 UTC. Rules and procedure are
in `RUNBOOK.md`. Entries below are appended by `fx_paper.py`.

### Sat 2026-12-05 | setup | equity $100.00

Account created over the weekend with the market closed. Friday closes: EURUSD
1.0830, GBPUSD 1.2988, USDJPY 160.71, USDCHF 0.8522, AUDUSD 0.6586. Over the last
five sessions the dollar gained against most majors (EURUSD -1.0%, NZDUSD -1.5%,
USDCHF +1.9%). No positions. First trading decision is at the Monday London open.

### Sat 2026-12-05 | setup | self-improvement loop added

At the user's request every check-in now has two jobs: trade the market, and
review and improve the bot itself. `review` measures trades, forecasts and the
executor; `PLAYBOOK.md` (version 1) holds the strategy and is meant to change;
code changes go through `fx_guard.py`, which undoes any change that fails a
check or touches the experiment's rules. Lessons are logged with `learn`.

- (Mon 2026-12-07 09:22 UTC) Placed order #1 long limit EURUSD at 1.08460 (100x equity at fill), SL 1.08270, TP 1.09050. Pullback entry: retest of the London-open breakout zone 1.0845 (Friday afternoon highs). Dollar squeeze into a fully priced Fed hike after payrolls -6K. Wrong below 1.0830 (Friday close, pre-London base).

- (Mon 2026-12-07 09:22 UTC) Placed order #2 long stop EURUSD at 1.08670 (100x equity at fill), SL 1.08470, TP 1.09220. Breakout entry: through today's high 1.0863 and the 38.2% retrace of last week's fall. Dollar squeeze into a fully priced Fed hike after payrolls -6K. Wrong back under 1.0850 (failed breakout).

### Decision 1: Buy EURUSD on a dollar squeeze into a fully priced Fed hike (OCO pullback 1.0846 / breakout 1.0867)

Mon 2026-12-07 09:23 UTC | EURUSD | equity $100.00

NEWS. The dollar starts Fed week just under a 21-month high (DXY ~104.8). The Fed is priced at 92-97% to hike 25bp on Wed 19:00 UTC (3.75-4.00% to 4.00-4.25%), so the hike itself is old news. What is new: Friday's payrolls fell 6K against +90K expected with big downward revisions, and Trump demanded a 'giant' cut on Sunday. Analysts now ask whether the Fed hikes but sounds cautious. German factory orders fell 3.1%, so the euro has no good news of its own; this is a dollar story. RBA Tue 03:30 (hold expected), BoC Wed 14:45 (hike expected), US CPI Thu 13:30.
THEORY. When an outcome is fully priced and the last data point argues against it, traders who are long the dollar have little left to gain before the event and something to lose, so they trim. That squeeze is what the London open showed: the dollar was sold across the board at 08:00 UTC and EURUSD pushed through Friday's payrolls-spike high (1.0859) while written forecasts were still bearish. News thesis and chart agree (playbook rule 6): hourly trend is up and a drawn level has just broken.
PLAN. Two resting EURUSD long orders that cancel each other (OCO), so the algorithm takes whichever entry the market offers. (1) Pullback: limit 1.0846 in the breakout zone 1.0842-1.0848, stop 1.0827 under Friday's close, target 1.0905 (61.8% retrace of last week's fall), 3.1R. (2) Breakout: stop-buy 1.0867 above today's high and the 38.2% retrace, stop 1.0847, target 1.0922 under Tuesday's high, 2.75R. Both 100x: a stop costs about 18% of the account (rule 3). Both trail 15 pips once ahead by the amount risked. Orders expire Tue 07:00 UTC.
RULE NOTE. Rule 9 says trail about one hourly ATR, and quotes prints 8.5 pips. I used 15 on purpose: that ATR is averaged over a quiet Asian session, the 08:00 London bar alone was 28 pips, and an 8-pip trail on 1-minute bars would be cut by ordinary noise. Logged as an open question to settle with evidence.
WRONG IF. EURUSD falls back under 1.0830: the London breakout was a head-fake and the dollar trend has resumed. Also wrong in spirit if EURUSD stalls under 1.0875 (Wed high) into the Fed; then the squeeze has no fuel and the position must be flat or protected before Wed 19:00 (rule 10).

- (Mon 2026-12-07 09:25 UTC) Cancelled order #1 long limit EURUSD at 1.08460

- (Mon 2026-12-07 09:25 UTC) Cancelled order #2 long stop EURUSD at 1.08670

- (Mon 2026-12-07 09:25 UTC) Placed order #16 long limit EURUSD at 1.08460 (100x equity at fill), SL 1.08270, TP 1.09050. Pullback entry: retest of the London-open breakout zone 1.0845 (Friday afternoon highs). Dollar squeeze into a fully priced Fed hike after payrolls -6K. Wrong below 1.0830 (Friday close). Timed exit 30 min before the Fed in case a check-in is missed.

- (Mon 2026-12-07 09:25 UTC) Placed order #17 long stop EURUSD at 1.08670 (100x equity at fill), SL 1.08470, TP 1.09220. Breakout entry: through today's high 1.0863 and the 38.2% retrace of last week's fall. Dollar squeeze into a fully priced Fed hike after payrolls -6K. Wrong back under 1.0850 (failed breakout). Timed exit 30 min before the Fed in case a check-in is missed.

### Lesson 1 (process): The PC slept through the London open: plans must survive a missed check-in

Mon 2026-12-07 09:26 UTC

EVIDENCE. This run was scheduled for 09:10 CET and started at 10:19. Windows' power log shows the PC asleep from 05:08 to 09:08 UTC; the every-minute executor had only 13 live runs since Sunday night. Nothing was resting, so no fill was affected, and fills are replayed at the true bar prices anyway. What was lost is the decision: the dollar was sold at 08:00 UTC and EURUSD broke Friday's high an hour before anyone was there to judge it.
WHAT IT SHOWS. The weak point of this bot is not the executor but the strategist showing up. A plan that relies on 'the next check-in will handle it' can ride through the Fed unattended.
CHANGE. Playbook v2, new rule 13: every order carries --expire; anything that must not be held through a top-tier release carries --close-at 30 minutes before it; read each plan as if the next two runs will not happen. Applied at once: orders 1 and 2 were cancelled and re-placed as 16 and 17 with --close-at Wed 18:30 UTC, half an hour before the Fed. No code changed. Noted as an idea: let `review` report the longest gap between runs even when the account is empty (it said 'late 0 times' through a four-hour sleep, which is by design but hides this).

### Lesson 2 (strategy): First run: no results to grade; ATR yardstick questioned, no rule changed

Mon 2026-12-07 09:26 UTC

Nothing to grade yet: no trade has closed and no forecast is old enough to score. One observation, not enough for a rule: `quotes` printed ATR1h 8.5 pips for EURUSD because it averages a quiet Asian night, while the first London hour ranged 28 pips. Rule 9 (trail about one hourly ATR) would have meant an 8-pip trail on 1-minute bars. I knowingly used 15 and wrote it in the decision. Added to Open questions in the playbook; the first trade is the first data point. Trade rules 1 to 12 unchanged.

- (Mon 2026-12-07 10:50 UTC) Algorithm: Order filled: #18 long 9,202 EURUSD at 1.08712 (stop entry, notional $9,999), SL 1.08470, TP 1.09220

- (Mon 2026-12-07 10:50 UTC) Algorithm: Order #16 long limit EURUSD at 1.08460 cancelled: other side filled

- (Mon 2026-12-07 13:48 UTC) Modified #18 EURUSD: SL 1.08470, TP 1.09220, trail 22 pips

### Decision 2: Hold the EURUSD long at full size; widen the trail from 15 to 22 pips

Mon 2026-12-07 13:49 UTC | EURUSD | equity $104.52

NEWS. Nothing top-tier is scheduled today or tomorrow in the US (consumer credit tonight, revised productivity Tue 13:30 UTC), so the 13:30 UTC slot was empty and the tape is running on positioning. The European wrap describes the dollar retreating across the board while US equity futures tilt lower on tech; the Fed is still priced at about 95% for a 25bp hike on Wed 19:00 UTC. UOB had 1.0875 as strong resistance with a risk of 1.0770 while it held; EURUSD printed 1.0880 at 11:47 UTC, so that level has been breached but not yet left behind. EURGBP is up 0.35% on the day, so the euro is leading, not just the dollar falling. RBA Tue 03:30 UTC (hold expected) should not move the euro.
WHAT HAPPENED. The breakout order filled at 10:50 UTC at 1.08712 (order was 1.08670; see lesson 3 for why it filled 4.2 pips worse). Price ran to 1.0880, pulled back 17.7 pips to 1.0862 at 13:02 and is back at 1.0875. The pullback low sat on top of the level that broke (London morning high 1.0863, Friday spike high 1.0859). Old resistance acting as support is what a real breakout looks like; a fake one falls straight back through. Forecast 1 (up) scored +15 pips at 4 hours.
THEORY. The thesis is unchanged: a fully priced hike plus a payrolls miss gives dollar longs a reason to trim before Wednesday, and there is no data until then to stop them. With no catalyst due, the move should be a grind with pullbacks, not a spike. That changes what the exit must tolerate, not the direction.
PLAN. Hold position 18 at full size (96.7x; nothing left to add). Stop stays 1.0847, under the breakout zone: a move back there means the breakout failed. Target stays 1.0922, just under the 1 Dec high. One change: the trailing stop is widened from 15 to 22 pips (still starting once the trade is 20 pips ahead). Today's ordinary pullbacks inside the up-move were 12 and 18 pips; a 15-pip trail would have been cut by the second one although nothing was wrong with the trade. At 22 pips the trail, once active, starts 2 pips under the entry and follows from there. The timed exit Wed 18:30 UTC, 30 minutes before the Fed, stays. Nothing here needs the next check-in to happen.
RULE NOTE. Rule 9 says trail about one hourly ATR, which reads 11.9 now. I am knowingly using 22: two pullbacks today were larger than the ATR printed at the time. That is two observations but no closed trade, so it stays an open question and the rule is not rewritten yet.
WRONG IF. EURUSD trades back under 1.0850: the breakout failed and the stop takes the loss (about 22% of the account). Warning sign short of that: a US-session slide in equities that brings haven buying of the dollar, visible as EURUSD losing 1.0862 while USDJPY rises.

### Lesson 3 (strategy): First fill slipped 4.2 pips and one-ATR trails look too tight: two open questions, no rule changed

Mon 2026-12-07 13:52 UTC

EVIDENCE. Forecast 1 (EURUSD up) scored +15 pips at 4 hours: direction right so far. No trade has closed. The one fill: breakout stop order 17 at 1.08670 became position 18 at 1.08712, 4.2 pips worse, costing $3.91 (3.9% of the account), stretching the stop from 20 to 24 pips and the reward-to-risk from 2.75 to 2.1. Cause separated: not the analysis and not a bug. The feed gives EURUSD one print per minute on a grid of about 1.2 pips; the bar that crossed the order jumped 4.7 pips, the largest jump of the day, and a stop order fills at the first print beyond its price. Breakouts happen on exactly those jumps, so stop entries pay the most; a limit order fills at its own price. Second observation: inside the up-move EURUSD pulled back 12 and 18 pips while the hourly ATR read 8.5 and 11.9, so the one-ATR trail of rule 9 would have been cut twice by moves that did not threaten the trade.
WHAT IT SHOWS. Both are plan-level findings (entry type, trail width), each seen once in a real fill or only in price, not in a closed trade.
CHANGE. No rule changed: the standard is two trades. Playbook v3 records both under Open questions together with the rule change each leads to if it repeats: prefer limit entries on EURUSD or size stop entries as if filled 4 pips late; trail 1.25 times the largest pullback seen instead of one ATR. For trade 18 only, the trail was widened from 15 to 22 pips (decision 2). Executor: 318 runs, never late, no feed gaps, no errors.

### Lesson 4 (algorithm): review now measures entry slippage (order price against filled price)

Mon 2026-12-07 13:52 UTC

PROBLEM SEEN. The 4.2-pip slip on the first entry cost 3.9% of the account and review said nothing about it; it was found by comparing the journal with the raw bars by hand. The playbook asks whether breakout or pullback entries do better, and that cannot be answered without this number.
WHAT WAS BUILT. review has a new section, ENTRY FILLS: for every entry that came from a resting order it prints the order price, the price filled, the slip in pips and its cost in dollars, with an average per entry kind, for open positions and closed trades alike. The engine now stores the order price on a position when an order fills; fills from before the change (position 18) are read from the account log. No fill price, stop, target or sizing changed. One test added (18 tests pass); the guard ran every check on a copy of the real account and kept the change.
HOW TO USE IT. Read the section in step 2 of each check-in. If stop entries keep slipping 3 pips or more while limit entries fill at their price, the open question in the playbook turns into a rule.

