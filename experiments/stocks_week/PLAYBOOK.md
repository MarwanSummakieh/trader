# Playbook: how the bot currently trades stocks

This is the strategy the check-ins follow. It is meant to change. Every
check-in reads it before deciding and, after reviewing the results, may edit
it. Each edit is logged with `st_paper.py learn` so the user can see what
changed and why on the dashboard.

Version 1, written Tue 8 Dec 2026, before any trade. Every rule here is a
starting guess. Rules 11 to 13 are carried over from what the forex week
experiment had learned by then; they have not been tested on stocks.

## Rules in force

### Picking the stock
1. Trade what is moving for a reason. Start from the top and bottom of
   `quotes` (sorted by today's move) and keep only names where a search finds
   the cause: earnings, guidance, an analyst call, a deal, a sector story, a
   macro release. A big move with no findable reason is not a setup.
2. The index is the tide. Read SPY and QQQ first. Go long single stocks only
   when the index is not falling through its day low, short only when it is
   not breaking its day high, unless the stock has its own news strong enough
   to ignore the market.
3. The leveraged ETFs on the watchlist (TQQQ and SQQQ: three times the Nasdaq
   100 up and down; SOXL and SOXS: three times semiconductors) are how to take
   a market-wide view with more than 5x effective exposure. They are for
   intraday use: their daily reset makes them drift over several days.

### Sizing and stops
4. Risk is meant to be high. Use 3x to 5x leverage on a strong thesis. At 5x a
   10% adverse move ends the account.
5. Every trade has a stop. Put it beyond a price that would prove the thesis
   wrong (a drawn level: the day's low, the opening range, yesterday's close),
   and at least one hourly ATR from the entry (`quotes` prints ATR1h% in the
   same percent units as `--sl-pct`), so ordinary noise does not take it out.
6. Size so that the stop costs 10% to 25% of the account. Leverage times the
   stop distance in percent is the loss in percent: 4x with a 3% stop is 12%.
7. At most three positions at once, and not three versions of the same bet
   (NVDA, AMD and SOXL long together is one bet on semiconductors).

### Entries
8. Fewer, larger, catalyst-driven trades beat many small ones.
9. Trade only where the news thesis and the chart agree: the hourly trend in
   `quotes` points the same way, or price has just broken a drawn level.
10. The first ten minutes after the open are the noisiest of the day. Enter
    with a `stop` order beyond the opening range or a `limit` order on the
    pullback, not at market into the first move.

### Exits
11. The target is at least twice the stop distance.
12. Trail the stop once the trade is ahead by the amount risked
    (`--trail-after` = the stop distance, `--trail` about 1.25 hourly ATR;
    in forex a trail of one ATR was cut by ordinary pullbacks twice).

### Overnight and scheduled news
13. This PC sleeps, and a check-in can start late or not at all. Never leave
    anything that needs the next check-in to stay within the rules: every
    resting order carries `--expire`, and anything that must not be held
    through an event or the close carries `--close-at`.
14. Overnight is a separate decision. Stops do not work while the market is
    closed, so an overnight position is a bet on the next open at full size.
    Hold overnight only with a specific reason (a catalyst expected before the
    open, or a trend trade already well ahead), at 2x leverage or less, and
    never through that company's own earnings unless the earnings are the
    trade. Everything else gets `--close-at` 20:55 UTC on the day it is opened.
15. Before a top-tier release during market hours (the Fed on Wed 9 Dec at
    19:00 UTC), either be flat or hold only what the release cannot stop out.
    To trade the release itself, bracket the pre-release range of QQQ, TQQQ or
    the stock in question with an OCO pair of stop orders asleep until the
    release time (`--active-from`), expiring 30 minutes after.

### Forecasts
16. Whenever a decision has a directional view on a symbol, log it with
    `decide --expect up|down`, even when no trade is taken, so the analysis is
    scored separately from the execution. A forecast counts as right or wrong
    only if the price moved more than 0.3%.

## Tried and dropped

Nothing yet.

## Open questions to test this week

- Is a stop of one hourly ATR wide enough for single stocks, or do trades get
  stopped and then go on to the target? (`review` counts "stopped-then-right".)
- Do breakout (`stop`) entries or pullback (`limit`) entries do better? In
  forex the one breakout entry filled 4 pips late, because a stop order fills
  at the first print beyond its price. `review` lists this under ENTRY FILLS;
  stocks jump more at the open than at midday, so compare the two.
- Does following the day's biggest movers work better in the first hour, at
  midday or in the last hour? (`review` groups results by these three.)
- Is the day's direction at 15:40 CET (ten minutes in) worth anything by the
  close, or does the open usually reverse?
- How much of each winner's best move is kept with the trailing rule?
- What do overnight holds add: do gaps help or hurt on balance?
- Is the simulated spread of 5 basis points fair for the names traded? It is
  generous for small or fast-moving stocks, so results there are flattered.

## Tools the bot has built for itself

None yet. The stock engine starts with what the forex bot had built by 8 Dec:
ENTRY FILLS in `review`, `--active-from` on orders, `quotes --daily`.

## Ideas for the algorithm

Build one only when `review` shows the problem it would solve.

- Move the stop to break-even after a set profit (`--be-after`).
- Close part of the position at a first target and let the rest run.
- Stops and trails given in hourly ATR instead of percent.
- A flag that closes every position opened today at 20:55 UTC without having
  to type `--close-at` each time.
- An opening-range order: bracket the first N minutes of the session.
- `quotes` columns for relative volume and for the move since the open.
- A `quotes` column for the distance to the nearest drawn level.
- Earnings dates in `quotes`, so rule 14 does not depend on a web search.

## Change history

- v1, 8 Dec: written before the first trade.
