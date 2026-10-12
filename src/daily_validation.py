"""Chronological selection and accounting helpers for offline daily diagnostics.

These utilities do not fetch prices, import a broker or write trading state.
Annual test accounts deliberately start flat and pay terminal liquidation costs;
stitching compounds their returns rather than pretending holdings were continuous.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
import math
from typing import Mapping, Sequence

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class YearFold:
    train_start: str
    train_end: str
    test_start: str
    test_end: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def expanding_year_folds(
    train_start: str = "2016-01-01", first_test_year: int = 2019,
    last_session: str = "2026-10-09", minimum_train_years: int = 3,
) -> list[YearFold]:
    """Return nonoverlapping calendar-year tests with earlier expanding trains."""
    first, last = date.fromisoformat(train_start), date.fromisoformat(last_session)
    if first.month != 1 or first.day != 1:
        raise ValueError("expanding yearly training must start January 1")
    if minimum_train_years < 1 or isinstance(minimum_train_years, bool):
        raise ValueError("minimum_train_years must be positive")
    if first_test_year < first.year + minimum_train_years:
        raise ValueError("insufficient preceding full training years")
    if last < date(first_test_year, 1, 1):
        raise ValueError("last session precedes the first test year")
    return [YearFold(train_start, f"{year-1}-12-31", f"{year}-01-01",
                     min(last, date(year, 12, 31)).isoformat())
            for year in range(first_test_year, last.year + 1)]


def select_training_winner(training_metrics: Mapping[str, Mapping[str, float]]) -> str:
    """Choose highest finite training net return; lexical rule name breaks ties.

    This function intentionally has no test-result parameter. Callers must save
    its result before simulating the following period and disclose all trials.
    """
    if not training_metrics:
        raise ValueError("at least one training candidate required")
    scored = []
    for name, metrics in training_metrics.items():
        score = float(metrics["return_pct"])
        if not isinstance(name, str) or not math.isfinite(score):
            raise ValueError("training names and returns must be valid")
        scored.append((score, name))
    return sorted(scored, key=lambda item: (-item[0], item[1]))[0][1]


def stitch_disjoint_curves(segments: Sequence[dict], starting_capital: float = 10000.0) -> dict:
    """Compound flat-start fold curves without reusing any test date.

    Each input uses ``equity_curve=[{date, equity}]`` and
    ``metrics.starting_equity``. Curve dates must be unique, chronological and
    strictly after the preceding segment. Existing annual terminal costs are
    retained; no extra synthetic fees are added by this bookkeeping helper.
    """
    if not math.isfinite(starting_capital) or starting_capital <= 0:
        raise ValueError("starting capital must be positive and finite")
    if not segments:
        raise ValueError("at least one fold curve required")
    previous_end, capital = None, float(starting_capital)
    curve, fold_returns = [], []
    for segment in segments:
        source = segment.get("equity_curve", [])
        initial = float(segment["metrics"]["starting_equity"])
        if not source or not math.isfinite(initial) or initial <= 0:
            raise ValueError("fold requires a curve and positive initial equity")
        dates = pd.DatetimeIndex([point["date"] for point in source])
        if dates.hasnans or dates.tz is not None or dates.has_duplicates or not dates.is_monotonic_increasing:
            raise ValueError("fold dates must be unique ordered daily session labels")
        if previous_end is not None and dates[0] <= previous_end:
            raise ValueError("test curves overlap or are out of order")
        equities = np.array([point["equity"] for point in source], dtype=float)
        if not np.isfinite(equities).all() or (equities <= 0).any():
            raise ValueError("equity must be positive and finite")
        scaled = equities * (capital / initial)
        curve.extend({"date": stamp.date().isoformat(), "equity": float(value)}
                     for stamp, value in zip(dates, scaled))
        fold_returns.append(float((equities[-1] / initial - 1) * 100))
        capital, previous_end = float(scaled[-1]), dates[-1]
    values = np.array([starting_capital] + [point["equity"] for point in curve])
    returns = values[1:] / values[:-1] - 1
    first, last = pd.Timestamp(curve[0]["date"]), pd.Timestamp(curve[-1]["date"])
    years = (last-first).days / 365.25
    std = float(np.std(returns, ddof=1)) if len(returns) > 1 else 0.0
    return {"metrics": {
        "start": first.date().isoformat(), "end": last.date().isoformat(),
        "sessions": len(curve), "folds": len(segments),
        "starting_equity": starting_capital, "ending_equity": capital,
        "return_pct": float((capital / starting_capital - 1) * 100),
        "cagr_pct": float(((capital / starting_capital)**(1 / years)-1)*100) if years else None,
        "max_drawdown_pct": float(np.min(values / np.maximum.accumulate(values)-1)*100),
        "annualized_volatility_pct": std*np.sqrt(252)*100,
        "sharpe_zero_cash": float(np.mean(returns)/std*np.sqrt(252)) if std else 0.0,
        "positive_folds": sum(value > 0 for value in fold_returns),
        "fold_returns_pct": fold_returns,
    }, "equity_curve": curve,
        "accounting": "Compound disjoint annual flat-start, costed-terminal fold accounts; holdings do not carry across folds."}
