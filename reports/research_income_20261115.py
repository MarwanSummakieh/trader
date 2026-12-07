"""Income-allocation research, 2026-11-15. Read-only: downloads prices, writes a report.

Compares fixed-weight income ETF blends with monthly rebalancing. Total return
uses Yahoo adjusted closes (distributions reinvested); the yield column is the
trailing-twelve-month cash distribution divided by the last price. No broker
connection, no orders, no ledger writes.

    .venv/Scripts/python.exe reports/research_income_20261115.py
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.strategies import INCOME_PROFILES  # noqa: E402

COST_PER_SIDE = 0.0010  # 10 bp on traded notional at each monthly rebalance
BENCHMARKS = {
    "SPY 100%": {"SPY": 1.0},
    "BND 100%": {"BND": 1.0},
    "rotation holdings today (EEM/QQQ/SPY)": {"EEM": 1 / 3, "QQQ": 1 / 3, "SPY": 1 / 3},
}
# Pre-2020 stand-ins so the March 2020 crash is in the sample. SGOV and JEPI
# did not exist; BIL tracks the same T-bill exposure and DIVO is an older
# covered-call equity income fund. Proxy rows are a stress test, not history.
PROXY = {"SGOV": "BIL", "JEPI": "DIVO"}


def download(symbols):
    import yfinance as yf
    adjusted, raw, dividends = {}, {}, {}
    for symbol in symbols:
        frame = yf.Ticker(symbol).history(start="2016-01-01", auto_adjust=False)
        if frame.empty:
            raise RuntimeError(f"No data for {symbol}")
        frame.index = pd.DatetimeIndex([stamp.date() for stamp in frame.index])
        adjusted[symbol], raw[symbol] = frame["Adj Close"], frame["Close"]
        dividends[symbol] = frame["Dividends"]
    return pd.DataFrame(adjusted), pd.DataFrame(raw), pd.DataFrame(dividends)


def simulate(adjusted: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    prices = adjusted[list(weights)].dropna()
    target = pd.Series(weights)
    returns = prices.pct_change().fillna(0.0)
    months = prices.index.to_period("M")
    equity, holdings, curve = 1.0, target * (1 - COST_PER_SIDE), []
    equity = holdings.sum()
    for position, (day, row) in enumerate(returns.iterrows()):
        holdings = holdings * (1 + row)
        if position and months[position] != months[position - 1]:
            total = holdings.sum()
            turnover = (holdings - target * total).abs().sum()
            total -= turnover * COST_PER_SIDE
            holdings = target * total
        curve.append(holdings.sum())
    return pd.Series(curve, index=prices.index)


def metrics(curve: pd.Series) -> dict:
    years = (curve.index[-1] - curve.index[0]).days / 365.25
    daily = curve.pct_change().dropna()
    monthly = curve.resample("ME").last().pct_change().dropna()
    yearly = curve.resample("ME").last().pct_change(12).dropna()
    return {
        "start": str(curve.index[0].date()), "end": str(curve.index[-1].date()),
        "cagr_pct": ((curve.iloc[-1] / curve.iloc[0]) ** (1 / years) - 1) * 100,
        "volatility_pct": daily.std() * np.sqrt(252) * 100,
        "max_drawdown_pct": (curve / curve.cummax() - 1).min() * 100,
        "worst_month_pct": monthly.min() * 100,
        "worst_12_months_pct": yearly.min() * 100 if len(yearly) else None,
        "positive_months_pct": (monthly > 0).mean() * 100,
        "months": int(len(monthly)),
    }


def trailing_yield(raw, dividends, weights):
    last = raw.index[-1]
    window = dividends.loc[dividends.index > last - pd.Timedelta(days=365)]
    return sum(weight * window[symbol].sum() / raw[symbol].dropna().iloc[-1]
               for symbol, weight in weights.items()) * 100


def main():
    blends = {**{f"income:{name}": weights for name, weights in INCOME_PROFILES.items()}, **BENCHMARKS}
    symbols = sorted({s for w in blends.values() for s in w} | set(PROXY.values()))
    adjusted, raw, dividends = download(symbols)
    rows, proxy_rows = [], []
    for name, weights in blends.items():
        row = {"blend": name, "weights": weights, **metrics(simulate(adjusted, weights)),
               "trailing_yield_pct": trailing_yield(raw, dividends, weights)}
        rows.append(row)
        if name.startswith("income:"):
            swapped = {}
            for symbol, weight in weights.items():
                swapped[PROXY.get(symbol, symbol)] = swapped.get(PROXY.get(symbol, symbol), 0) + weight
            proxy_rows.append({"blend": name + " (proxy)", "weights": swapped,
                               **metrics(simulate(adjusted, swapped))})
    per_symbol = {symbol: {"last_price": float(raw[symbol].dropna().iloc[-1]),
                           "trailing_yield_pct": trailing_yield(raw, dividends, {symbol: 1.0}),
                           "payments_last_12m": int((dividends[symbol].loc[
                               dividends.index > raw.index[-1] - pd.Timedelta(days=365)] > 0).sum())}
                  for symbol in sorted({s for w in INCOME_PROFILES.values() for s in w})}
    result = {"created": "2026-11-15", "cost_per_side": COST_PER_SIDE, "blends": rows,
              "proxy_stress": proxy_rows, "symbols": per_symbol,
              "data": "Yahoo Finance via yfinance; adjusted closes; already-observed history"}
    (ROOT / "reports/income-allocation-20261115.json").write_text(
        json.dumps(result, indent=2, default=float) + "\n", encoding="utf-8")

    def table(items, with_yield=True):
        head = "| Blend | Period | Yield (TTM) | Total return / yr | Volatility | Max drawdown | Worst month | Worst 12 months | Positive months |\n"
        head += "|---|---|---:|---:|---:|---:|---:|---:|---:|\n"
        body = ""
        for r in items:
            worst = f"{r['worst_12_months_pct']:+.2f}%" if r["worst_12_months_pct"] is not None else "n/a"
            income = f"{r['trailing_yield_pct']:.2f}%" if with_yield and "trailing_yield_pct" in r else "—"
            body += (f"| {r['blend']} | {r['start'][:7]}–{r['end'][:7]} | {income} | {r['cagr_pct']:+.2f}% | "
                     f"{r['volatility_pct']:.2f}% | {r['max_drawdown_pct']:.2f}% | {r['worst_month_pct']:+.2f}% | "
                     f"{worst} | {r['positive_months_pct']:.0f}% |\n")
        return head + body

    lines = ["# Income allocation research — November 15, 2026", "",
             "Fixed-weight ETF blends, rebalanced monthly, 10 bp per side on turnover. "
             "Total return includes reinvested distributions. Yield is trailing-twelve-month "
             "cash distributions over the last price; it moves with interest rates and is not a promise.", "",
             "## Profiles", ""]
    for name, weights in INCOME_PROFILES.items():
        lines.append(f"- `{name}`: " + ", ".join(f"{s} {w:.0%}" for s, w in weights.items()))
    lines += ["", "## Results on real fund history", "", table(rows), "",
              "## Stress test with older stand-in funds", "",
              "SGOV and JEPI start in mid-2020. Replacing them with BIL and DIVO extends the sample "
              "through the March 2020 crash. These are stand-ins, not the funds the bot buys.", "",
              table(proxy_rows, with_yield=False), "", "## Funds", "",
              "| ETF | Last price | Yield (TTM) | Payments in last 12 months |", "|---|---:|---:|---:|"]
    for symbol, row in per_symbol.items():
        lines.append(f"| {symbol} | ${row['last_price']:.2f} | {row['trailing_yield_pct']:.2f}% | {row['payments_last_12m']} |")
    lines += ["", "## Limits", "",
              "- This history was already observed; it shows how the blends behaved, not what they will do.",
              "- Yields follow short-term interest rates. If the Federal Reserve cuts rates, T-bill income falls with it.",
              "- JEPI and SCHD hold stocks. They fell in 2022 and would fall again in an equity bear market.",
              "- Taxes are excluded. Non-US residents normally have 15–30% withheld from US fund distributions.",
              "- Alpaca paper accounts do not pay dividends; the bot credits simulated distributions on paper.", ""]
    (ROOT / "reports/income-allocation-20261115.md").write_text("\n".join(lines), encoding="utf-8")
    print(table(rows))
    print(table(proxy_rows, with_yield=False))


if __name__ == "__main__":
    main()
