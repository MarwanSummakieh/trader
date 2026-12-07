# Income allocation research — November 15, 2026

Fixed-weight ETF blends, rebalanced monthly, 10 bp per side on turnover. Total return includes reinvested distributions. Yield is trailing-twelve-month cash distributions over the last price; it moves with interest rates and is not a promise.

## Profiles

- `cash`: SGOV 100%
- `steady`: SGOV 50%, JPST 20%, JEPI 15%, SCHD 15%
- `yield`: SGOV 30%, JPST 20%, JEPI 30%, SCHD 20%

## Results on real fund history

| Blend | Period | Yield (TTM) | Total return / yr | Volatility | Max drawdown | Worst month | Worst 12 months | Positive months |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| income:cash | 2020-06–2026-11 | 3.63% | +3.01% | 0.23% | -0.03% | -0.00% | +0.04% | 97% |
| income:steady | 2020-06–2026-11 | 4.26% | +6.25% | 3.67% | -4.17% | -1.93% | -1.45% | 71% |
| income:yield | 2020-06–2026-11 | 4.86% | +8.11% | 5.90% | -7.14% | -3.30% | -2.75% | 66% |
| SPY 100% | 2016-01–2026-11 | 1.01% | +14.77% | 17.72% | -33.72% | -12.49% | -18.18% | 70% |
| BND 100% | 2016-01–2026-11 | 4.19% | +1.75% | 5.41% | -18.58% | -4.18% | -15.59% | 56% |
| rotation holdings today (EEM/QQQ/SPY) | 2016-01–2026-11 | 1.10% | +14.33% | 18.95% | -30.81% | -11.89% | -24.54% | 65% |


## Stress test with older stand-in funds

SGOV and JEPI start in mid-2020. Replacing them with BIL and DIVO extends the sample through the March 2020 crash. These are stand-ins, not the funds the bot buys.

| Blend | Period | Yield (TTM) | Total return / yr | Volatility | Max drawdown | Worst month | Worst 12 months | Positive months |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| income:cash (proxy) | 2016-01–2026-11 | — | +2.17% | 0.26% | -0.21% | -0.04% | -0.11% | 79% |
| income:steady (proxy) | 2017-05–2026-11 | — | +5.87% | 4.56% | -10.30% | -3.35% | -1.44% | 69% |
| income:yield (proxy) | 2017-05–2026-11 | — | +7.97% | 7.50% | -16.61% | -5.35% | -3.56% | 68% |


## Funds

| ETF | Last price | Yield (TTM) | Payments in last 12 months |
|---|---:|---:|---:|
| JEPI | $57.96 | 7.87% | 12 |
| JPST | $50.28 | 4.14% | 12 |
| SCHD | $36.12 | 2.92% | 4 |
| SGOV | $100.56 | 3.63% | 12 |

## Limits

- This history was already observed; it shows how the blends behaved, not what they will do.
- Yields follow short-term interest rates. If the Federal Reserve cuts rates, T-bill income falls with it.
- JEPI and SCHD hold stocks. They fell in 2022 and would fall again in an equity bear market.
- Taxes are excluded. Non-US residents normally have 15–30% withheld from US fund distributions.
- Alpaca paper accounts do not pay dividends; the bot credits simulated distributions on paper.
