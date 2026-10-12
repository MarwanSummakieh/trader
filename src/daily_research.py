"""Offline, cash-accounted daily rotation diagnostics; never imports a broker.

Adjusted OHLC are synthetic total-return units, not reconstructed broker shares.
Targets are computed from prior completed calendar months and fill next open.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class RotationSpec:
    lookback_months: int = 6
    top_n: int = 3
    max_position_weight: float = 1.0

    @property
    def name(self) -> str:
        return f"rotation_{self.lookback_months}m_top{self.top_n}"


def rebalance_cash_account(
    cash: float, quantities: np.ndarray, prices: np.ndarray,
    weights: np.ndarray, cost_rate: float,
) -> tuple[float, np.ndarray, float, float]:
    """Self-financing fractional-unit rebalance including costs on BOTH sides.

    Solve target net equity = gross equity minus costs of turnover. This avoids
    an all-in purchase spending more than available cash once costs are charged.
    """
    quantities, prices, weights = (np.asarray(a, dtype=float) for a in
                                  (quantities, prices, weights))
    if quantities.shape != prices.shape or prices.shape != weights.shape:
        raise ValueError("prices, quantities and weights must have equal shapes")
    if not all(np.isfinite(a).all() for a in (quantities, prices, weights)):
        raise ValueError("rebalance inputs must be finite")
    if not math.isfinite(cash) or np.any(prices <= 0) or np.any(quantities < -1e-10) or cash < -1e-8:
        raise ValueError("cash account requires positive prices and no borrowing")
    if np.any(weights < 0) or weights.sum() > 1 + 1e-12 or not 0 <= cost_rate < 1:
        raise ValueError("weights must be long-only, unlevered; invalid cost rate")
    values = quantities * prices
    gross_equity = float(cash + values.sum())
    lo, hi = 0.0, gross_equity
    for _ in range(64):
        net_equity = (lo + hi) / 2
        residual = net_equity + cost_rate * np.abs(weights * net_equity - values).sum()
        if residual > gross_equity:
            hi = net_equity
        else:
            lo = net_equity
    target_values = weights * ((lo + hi) / 2)
    traded = float(np.abs(target_values - values).sum())
    fee = traded * cost_rate
    new_cash = float(gross_equity - target_values.sum() - fee)
    if new_cash < -1e-7:
        raise AssertionError("rebalance borrowed cash")
    return max(0.0, new_cash), target_values / prices, fee, traded


def simulate_daily_rotation(
    opens: pd.DataFrame, closes: pd.DataFrame, *, start: str, end: str,
    spec: RotationSpec = RotationSpec(), cost_rate: float = 0.001,
    starting_capital: float = 10_000.0,
    fixed_weights: dict[str, float] | None = None,
    decision_fn: Callable | None = None,
    liquidate_terminal: bool = True,
) -> dict:
    """Independent flat-start segment; terminal close liquidation is costed.

    A fixed-weights benchmark buys once at first open, holds, then sells at the
    same terminal close as rotation. Cash earns zero. No leverage or shorting.
    ``liquidate_terminal=False`` instead returns a marked open paper account.
    """
    if decision_fn is None:
        from .strategies import monthly_rotation_targets
        decision_fn = monthly_rotation_targets
    if not opens.index.equals(closes.index) or list(opens.columns) != list(closes.columns):
        raise ValueError("open and close panels must align exactly")
    if not opens.index.is_monotonic_increasing or not opens.index.is_unique:
        raise ValueError("dates must be unique and ordered")
    if opens.index.tz is not None:
        raise ValueError("daily session labels must be timezone-naive")
    for frame in (opens, closes):
        if not np.isfinite(frame.to_numpy()).all() or (frame <= 0).any().any():
            raise ValueError("missing, nonfinite or nonpositive prices")
    if not math.isfinite(starting_capital) or starting_capital <= 0 or not 0 < spec.max_position_weight <= 1:
        raise ValueError("positive capital and position cap required")
    session_dates = closes.loc[start:end].index
    if not len(session_dates):
        raise ValueError("segment requires at least one session")
    symbols = list(closes.columns)
    cash, quantities = starting_capital, np.zeros(len(symbols))
    curve, records = [], []
    fee_total = traded_total = invested_sum = 0.0
    last_period = None
    for session in session_dates:
        period = session.to_period("M")
        rebalance = last_period != period
        if fixed_weights is not None:
            rebalance = last_period is None
        if rebalance:
            if fixed_weights is None:
                # Truncate input as well as requiring the shared signal's as_of.
                decision = decision_fn(
                    closes.loc[closes.index < session], as_of=session,
                    lookback_months=spec.lookback_months, top_n=spec.top_n,
                )
                if not decision.ready:
                    raise ValueError(f"signal not ready at {session}: {decision}")
                if pd.Timestamp(decision.signal_date) >= session:
                    raise AssertionError("decision used current/future session")
                target = decision.target_weights
                signal_date = str(decision.signal_date)
            else:
                target, signal_date = fixed_weights, None
            if set(target) - set(symbols):
                raise ValueError("target contains a symbol outside the frozen price universe")
            weights = np.array([min(spec.max_position_weight, target.get(ticker, 0.0))
                                for ticker in symbols])
            cash, quantities, fee, traded = rebalance_cash_account(
                cash, quantities, opens.loc[session].to_numpy(), weights, cost_rate)
            fee_total += fee
            traded_total += traded
            records.append({"fill_date": session.date().isoformat(),
                            "signal_date": signal_date,
                            "target_weights": dict(zip(symbols, weights.tolist())),
                            "cost": fee, "traded_notional": traded})
        close_values = quantities * closes.loc[session].to_numpy()
        equity = float(cash + close_values.sum())
        invested_sum += float(close_values.sum() / equity)
        curve.append({"date": session.date().isoformat(), "equity": equity})
        last_period = period
    # An explicit, matched terminal liquidation, never a free exit.
    terminal_values = quantities * closes.loc[session_dates[-1]].to_numpy()
    terminal_notional = float(terminal_values.sum())
    terminal_fee = terminal_notional * cost_rate if liquidate_terminal else 0.0
    fee_total += terminal_fee
    traded_total += terminal_notional if liquidate_terminal else 0.0
    final_equity = cash + terminal_notional - terminal_fee
    curve[-1]["equity"] = float(final_equity)
    equities = np.array([starting_capital] + [point["equity"] for point in curve])
    years = (session_dates[-1] - session_dates[0]).days / 365.25
    peaks = np.maximum.accumulate(equities)
    daily_returns = equities[1:] / equities[:-1] - 1
    daily_std = float(np.std(daily_returns, ddof=1)) if len(daily_returns) > 1 else 0.0
    annual_vol = daily_std * np.sqrt(252)
    sharpe = float(np.mean(daily_returns) / daily_std * np.sqrt(252)) if daily_std > 0 else 0.0
    return {
        "metrics": {"start": session_dates[0].date().isoformat(),
                    "end": session_dates[-1].date().isoformat(),
                    "sessions": len(session_dates), "starting_equity": starting_capital,
                    "ending_equity": float(final_equity),
                    "return_pct": float((final_equity / starting_capital - 1) * 100),
                    "cagr_pct": (float(((final_equity / starting_capital) ** (1 / years) - 1) * 100)
                                 if years > 0 else None),
                    "max_drawdown_pct": float(np.min(equities / peaks - 1) * 100),
                    "annualized_volatility_pct": annual_vol * 100,
                    "sharpe_zero_cash": sharpe,
                    "total_cost": fee_total,
                    "traded_notional": traded_total,
                    "annual_traded_notional_to_equity": (traded_total / float(np.mean(equities)) / years
                                                         if years > 0 else None),
                    "mean_exposure_pct": invested_sum / len(session_dates) * 100,
                    "rebalance_count": len(records), "terminal_exit_cost": terminal_fee},
        "equity_curve": curve, "rebalances": records,
        "final_cash": float(final_equity) if liquidate_terminal else float(cash),
        "final_holdings": {} if liquidate_terminal else {
            ticker: float(quantity) for ticker, quantity in zip(symbols, quantities) if quantity > 0},
        "liquidate_terminal": liquidate_terminal,
    }
