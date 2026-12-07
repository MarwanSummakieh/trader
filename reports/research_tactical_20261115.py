"""Aggressive regime-switching research, 2026-11-15. Read-only: downloads data, writes a report.

Question: do a market-downturn ("short") signal and an inflation signal add
return to a leveraged equity sleeve after costs? Every predeclared variant is
reported, including the ones that lose. No broker connection or orders.

    .venv/Scripts/python.exe reports/research_tactical_20261115.py
"""
from __future__ import annotations

import io
import itertools
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.macro_signals import inflation_regime, weekly_regimes  # noqa: E402
from src.strategies import tactical_target_weights  # noqa: E402

COST = 0.0010          # per side, on traded notional
PRICES = ["QQQ", "SPY", "TQQQ", "SQQQ", "QLD", "PSQ", "BIL", "GLD", "DBC", "^VIX", "^VIX3M", "^IRX"]
START = "2010-03-01"   # first full month with TQQQ and SQQQ


def download():
    import yfinance as yf
    frames = {}
    for symbol in PRICES:
        frame = yf.Ticker(symbol).history(start="1999-03-10", auto_adjust=True)
        if frame.empty:
            raise RuntimeError(f"No data for {symbol}")
        frames[symbol] = pd.Series(frame["Close"].to_numpy(dtype=float),
                                   index=pd.DatetimeIndex([stamp.date() for stamp in frame.index]))
    closes = pd.DataFrame(frames)
    response = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL", timeout=30)
    response.raise_for_status()
    cpi = pd.read_csv(io.StringIO(response.text), index_col=0, parse_dates=True).iloc[:, 0].astype(float)
    return closes, cpi


def synthetic(closes: pd.DataFrame, multiple: float) -> pd.Series:
    """Daily-reset leveraged or inverse QQQ before the real funds existed.

    Financing uses the 13-week bill yield; 0.95% is the funds' expense ratio.
    """
    daily = closes["QQQ"].pct_change()
    bill = (closes["^IRX"].ffill() / 100 / 252).reindex(daily.index).fillna(0.0)
    return (1 + multiple * daily - (multiple - 1) * bill - 0.0095 / 252).fillna(1.0).cumprod()


def targets(regimes: pd.DataFrame, leg: str, short: str, inflation: bool, hedge: str) -> pd.DataFrame:
    """Weekly target weights for one variant, from the rule the bot itself runs.

    BIL stands in for SGOV, which only started trading in 2020.
    """
    rows = []
    for _, row in regimes.iterrows():
        weights = tactical_target_weights(
            trend_up=bool(row["trend_up"]), stress=bool(row["stress"]) or short == "trend",
            inflation=inflation and bool(row["inflation"]), leverage=2 if leg == "QLD" else 3,
            allow_short=short != "none")
        rows.append({"BIL" if symbol == "SGOV" else symbol: weight for symbol, weight in weights.items()})
    return pd.DataFrame(rows, index=regimes.index).fillna(0.0)


def simulate(returns: pd.DataFrame, weekly: pd.DataFrame, start, end) -> pd.Series:
    """Decide at the week's last close, trade at the next session's close."""
    daily = weekly.reindex(returns.index).ffill().shift(2).reindex(columns=returns.columns).fillna(0.0)
    daily = daily.loc[start:end]
    window = returns.loc[start:end]
    turnover = daily.diff().abs().sum(axis=1).fillna(daily.abs().sum(axis=1))
    net = (daily * window).sum(axis=1) - turnover * COST
    return (1 + net).cumprod()


def metrics(curve: pd.Series) -> dict:
    years = (curve.index[-1] - curve.index[0]).days / 365.25
    daily = curve.pct_change().dropna()
    yearly = curve.resample("YE").last().pct_change().dropna()
    return {"cagr_pct": (curve.iloc[-1] ** (1 / years) - 1) * 100,
            "volatility_pct": daily.std() * np.sqrt(252) * 100,
            "max_drawdown_pct": (curve / curve.cummax() - 1).min() * 100,
            "worst_year_pct": yearly.min() * 100 if len(yearly) else None,
            "final_multiple": float(curve.iloc[-1])}


def main():
    closes, cpi = download()
    regimes = weekly_regimes(closes["QQQ"], closes["^VIX"], closes["^VIX3M"])
    regimes["inflation"] = [inflation_regime(cpi, stamp.date())["active"] for stamp in regimes.index]
    real = closes[["TQQQ", "SQQQ", "QLD", "PSQ", "BIL", "GLD", "DBC", "QQQ"]].pct_change()
    end = closes.index[-1]
    middle = pd.Timestamp("2018-06-30")
    rows = []
    for leg, short, inflation in itertools.product(("QLD", "TQQQ"), ("none", "trend", "stress"), (False, True)):
        hedge = "PSQ" if leg == "QLD" else "SQQQ"
        weekly = targets(regimes, leg, short, inflation, hedge)
        full = simulate(real, weekly, START, end)
        rows.append({"variant": f"{leg} / short={short} / inflation={'on' if inflation else 'off'}",
                     **metrics(full),
                     "first_half_cagr_pct": metrics(simulate(real, weekly, START, middle))["cagr_pct"],
                     "second_half_cagr_pct": metrics(simulate(real, weekly, middle, end))["cagr_pct"],
                     "switches_per_year": float((weekly.loc[START:].diff().abs().sum(axis=1) > 0).sum()
                                                / ((end - pd.Timestamp(START)).days / 365.25))})
    for symbol in ("QQQ", "QLD", "TQQQ"):
        hold = pd.DataFrame({symbol: 1.0}, index=regimes.index)
        rows.append({"variant": f"buy and hold {symbol}", **metrics(simulate(real, hold, START, end)),
                     "first_half_cagr_pct": metrics(simulate(real, hold, START, middle))["cagr_pct"],
                     "second_half_cagr_pct": metrics(simulate(real, hold, middle, end))["cagr_pct"],
                     "switches_per_year": 0.0})

    # 1999-2010 with synthetic daily-reset funds: the dot-com bust and 2008.
    old = pd.DataFrame({"L2": synthetic(closes, 2), "L3": synthetic(closes, 3), "S1": synthetic(closes, -1),
                        "S3": synthetic(closes, -3), "QQQ": closes["QQQ"],
                        "BIL": (1 + (closes["^IRX"].ffill() / 100 / 252).fillna(0.0)).cumprod()}).pct_change()
    old_regimes = weekly_regimes(closes["QQQ"], closes["^VIX"], closes["^VIX"] * np.nan)
    stress_rows = []
    for leg, hedge, short in (("L2", "S1", "none"), ("L2", "S1", "trend"), ("L3", "S3", "none"), ("L3", "S3", "trend")):
        weekly = pd.DataFrame([{leg: 1.0} if up else ({hedge: 1.0} if short == "trend" else {"BIL": 1.0})
                               for up in old_regimes["trend_up"]], index=old_regimes.index).fillna(0.0)
        curve = simulate(old, weekly, "2000-01-03", "2010-02-26")
        stress_rows.append({"variant": f"synthetic {leg[1]}x / short={short}", **metrics(curve)})
    for name, column in (("buy and hold QQQ", "QQQ"), ("buy and hold synthetic 2x", "L2"), ("buy and hold synthetic 3x", "L3")):
        hold = pd.DataFrame({column: 1.0}, index=old_regimes.index)
        stress_rows.append({"variant": name, **metrics(simulate(old, hold, "2000-01-03", "2010-02-26"))})

    share = regimes.loc[START:]
    result = {"created": "2026-11-15", "cost_per_side": COST, "period": [START, str(end.date())],
              "variants": rows, "stress_2000_2010": stress_rows,
              "time_in_state_pct": {"trend_up": float(share["trend_up"].mean() * 100),
                                    "trend_down_with_stress": float((~share["trend_up"] & share["stress"]).mean() * 100),
                                    "inflation": float(share["inflation"].mean() * 100)},
              "data": "Yahoo Finance adjusted closes; FRED CPIAUCSL; already-observed history"}
    (ROOT / "reports/tactical-regimes-20261115.json").write_text(json.dumps(result, indent=2, default=float) + "\n", encoding="utf-8")

    def table(items, halves=True):
        head = "| Variant | Return / yr | Volatility | Max drawdown | Worst year | $1 became |"
        head += " 2010–2018 | 2018–2026 | Switches / yr |\n" if halves else "\n"
        head += "|---|---:|---:|---:|---:|---:|" + ("---:|---:|---:|\n" if halves else "\n")
        body = ""
        for r in items:
            body += (f"| {r['variant']} | {r['cagr_pct']:+.1f}% | {r['volatility_pct']:.0f}% | {r['max_drawdown_pct']:.0f}% | "
                     f"{r['worst_year_pct']:+.0f}% | ${r['final_multiple']:.2f} |")
            body += (f" {r['first_half_cagr_pct']:+.1f}% | {r['second_half_cagr_pct']:+.1f}% | {r['switches_per_year']:.1f} |\n"
                     if halves else "\n")
        return head + body

    state = result["time_in_state_pct"]
    text = ["# Aggressive regime research — November 15, 2026", "",
            "Weekly decisions at the last close of each week, traded at the next session's close, "
            "10 bp per side. All twelve predeclared variants are shown.", "",
            "## Signals", "",
            "- **Trend up**: QQQ closes above its 200-day average.",
            "- **Downturn stress** (the short trigger): trend is down and the VIX is above the 3-month VIX.",
            "- **Inflation**: latest published CPI is at least 3% above a year earlier and that rate is higher than six months before.",
            f"- Share of weeks since 2010: trend up {state['trend_up']:.0f}%, trend down with stress "
            f"{state['trend_down_with_stress']:.0f}%, inflation {state['inflation']:.0f}%.", "",
            "## Rules tested", "",
            "- Trend up: hold the leveraged fund (QLD is 2x Nasdaq-100, TQQQ is 3x).",
            "- Trend down: T-bills (`short=none`), the inverse fund every time (`short=trend`), "
            "or the inverse fund only under stress (`short=stress`). PSQ is -1x, SQQQ is -3x.",
            "- `inflation=on`: while inflation is active and the trend is up, half the leveraged fund is replaced by gold and commodities.", "",
            f"## Real funds, {START[:7]} to {str(end.date())[:7]}", "", table(rows), "",
            "## Stress test, 2000 to early 2010", "",
            "Leveraged funds did not exist yet. These rows rebuild daily-reset 2x, 3x and inverse "
            "Nasdaq-100 returns with financing and fees. They are a model, not fund history.", "",
            table(stress_rows, halves=False), "", "## Limits", "",
            "- This history was already observed. Twelve variants were compared, so the best row is partly luck.",
            "- 2010–2026 was mostly a rising market. The stress table shows what the same rules did in a falling one.",
            "- Leveraged funds reset daily and lose value in choppy markets even when the index ends flat.",
            "- The 3-month VIX starts in 2007, so the stress trigger has no test before then.",
            "- Taxes, borrowing limits and intraday moves are excluded.", ""]
    (ROOT / "reports/tactical-regimes-20261115.md").write_text("\n".join(text), encoding="utf-8")
    print(table(rows))
    print(table(stress_rows, halves=False))
    print(state)


if __name__ == "__main__":
    main()
