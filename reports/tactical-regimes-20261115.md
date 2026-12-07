# Aggressive regime research — November 15, 2026

Weekly decisions at the last close of each week, traded at the next session's close, 10 bp per side. All twelve predeclared variants are shown.

## Signals

- **Trend up**: QQQ closes above its 200-day average.
- **Downturn stress** (the short trigger): trend is down and the VIX is above the 3-month VIX.
- **Inflation**: latest published CPI is at least 3% above a year earlier and that rate is higher than six months before.
- Share of weeks since 2010: trend up 84%, trend down with stress 3%, inflation 19%.

## Rules tested

- Trend up: hold the leveraged fund (QLD is 2x Nasdaq-100, TQQQ is 3x).
- Trend down: T-bills (`short=none`), the inverse fund every time (`short=trend`), or the inverse fund only under stress (`short=stress`). PSQ is -1x, SQQQ is -3x.
- `inflation=on`: while inflation is active and the trend is up, half the leveraged fund is replaced by gold and commodities.

## Real funds, 2010-03 to 2026-11

| Variant | Return / yr | Volatility | Max drawdown | Worst year | $1 became | 2010–2018 | 2018–2026 | Switches / yr |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| QLD / short=none / inflation=off | +19.2% | 33% | -55% | -47% | $18.78 | +15.7% | +22.8% | 2.7 |
| QLD / short=none / inflation=on | +21.1% | 31% | -51% | -29% | $24.49 | +19.8% | +22.4% | 3.4 |
| QLD / short=trend / inflation=off | +11.2% | 36% | -69% | -62% | $5.93 | +6.1% | +16.6% | 2.7 |
| QLD / short=trend / inflation=on | +13.0% | 34% | -60% | -50% | $7.73 | +9.8% | +16.3% | 3.4 |
| QLD / short=stress / inflation=off | +13.9% | 34% | -61% | -54% | $8.81 | +11.7% | +16.1% | 3.7 |
| QLD / short=stress / inflation=on | +15.7% | 32% | -60% | -39% | $11.50 | +15.7% | +15.8% | 4.4 |
| TQQQ / short=none / inflation=off | +24.4% | 49% | -70% | -62% | $38.34 | +21.3% | +27.6% | 2.7 |
| TQQQ / short=none / inflation=on | +28.2% | 46% | -69% | -39% | $63.48 | +28.6% | +27.9% | 3.4 |
| TQQQ / short=trend / inflation=off | -3.5% | 62% | -93% | -88% | $0.55 | -8.4% | +1.7% | 2.7 |
| TQQQ / short=trend / inflation=on | -0.5% | 59% | -89% | -80% | $0.92 | -3.0% | +2.0% | 3.4 |
| TQQQ / short=stress / inflation=off | +6.8% | 54% | -84% | -78% | $3.02 | +8.1% | +5.6% | 3.7 |
| TQQQ / short=stress / inflation=on | +10.1% | 51% | -84% | -64% | $4.99 | +14.6% | +5.9% | 4.4 |
| buy and hold QQQ | +18.6% | 21% | -35% | -33% | $17.25 | +18.8% | +18.4% | 0.0 |
| buy and hold QLD | +30.8% | 41% | -64% | -61% | $88.99 | +35.2% | +26.6% | 0.0 |
| buy and hold TQQQ | +39.1% | 61% | -82% | -79% | $249.08 | +50.9% | +28.4% | 0.0 |


## Stress test, 2000 to early 2010

Leveraged funds did not exist yet. These rows rebuild daily-reset 2x, 3x and inverse Nasdaq-100 returns with financing and fees. They are a model, not fund history.

| Variant | Return / yr | Volatility | Max drawdown | Worst year | $1 became |
|---|---:|---:|---:|---:|---:|
| synthetic 2x / short=none | -1.2% | 37% | -77% | -26% | $0.88 |
| synthetic 2x / short=trend | -0.3% | 47% | -75% | -31% | $0.97 |
| synthetic 3x / short=none | -7.5% | 55% | -91% | -37% | $0.46 |
| synthetic 3x / short=trend | -26.5% | 103% | -99% | -54% | $0.04 |
| buy and hold QQQ | -6.5% | 34% | -83% | -42% | $0.50 |
| buy and hold synthetic 2x | -25.1% | 69% | -99% | -72% | $0.05 |
| buy and hold synthetic 3x | -46.2% | 103% | -100% | -89% | $0.00 |


## Limits

- This history was already observed. Twelve variants were compared, so the best row is partly luck.
- 2010–2026 was mostly a rising market. The stress table shows what the same rules did in a falling one.
- Leveraged funds reset daily and lose value in choppy markets even when the index ends flat.
- The 3-month VIX starts in 2007, so the stress trigger has no test before then.
- Taxes, borrowing limits and intraday moves are excluded.
