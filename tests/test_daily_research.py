"""Accounting checks for offline monthly rotation, independent of market data."""
import numpy as np
import pandas as pd
import pytest

from src.daily_research import RotationSpec, rebalance_cash_account, simulate_daily_rotation


def test_all_in_buy_and_exit_charge_both_sides_without_borrowing():
    cash, units, fee, traded = rebalance_cash_account(10_000, np.zeros(1), np.array([100]), np.ones(1), .01)
    assert cash == pytest.approx(0, abs=1e-8)
    assert units[0] == pytest.approx(10_000 / 101)
    assert fee == pytest.approx(traded * .01)
    assert cash + units[0] * 100 + fee == pytest.approx(10_000)
    cash2, units2, fee2, traded2 = rebalance_cash_account(cash, units, np.array([100]), np.zeros(1), .01)
    assert cash2 == pytest.approx(10_000 * .99 / 1.01)
    assert units2[0] == 0
    assert fee2 == pytest.approx(traded2 * .01)


def test_rotation_sell_and_buy_conserve_equity_less_fees():
    cash, units, fee, traded = rebalance_cash_account(100, np.array([10, 0]), np.array([90, 100]), np.array([0, 1]), .01)
    assert cash == pytest.approx(0, abs=1e-8)
    assert traded == pytest.approx(900 + units[1] * 100)
    assert fee == pytest.approx(traded * .01)
    assert units @ np.array([90, 100]) + cash + fee == pytest.approx(1_000)


@pytest.mark.parametrize("bad_cash", [float("nan"), float("inf"), -1])
def test_invalid_cash_rejected(bad_cash):
    with pytest.raises(ValueError):
        rebalance_cash_account(bad_cash, np.zeros(1), np.array([100]), np.zeros(1), .001)


def _panels():
    dates = pd.to_datetime(["2023-12-29", "2024-01-31", "2024-02-01", "2024-02-02", "2024-02-29", "2024-03-01", "2024-03-04"])
    closes = pd.DataFrame({"A": [90, 100, 200, 200, 200, 220, 220],
                           "B": [100, 90, 100, 100, 90, 90, 90]}, index=dates)
    opens = closes.copy()
    return opens, closes


def test_signal_at_completed_close_fills_next_open_after_gap():
    opens, closes = _panels()
    result = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-02-29", spec=RotationSpec(1, 1), cost_rate=0)
    assert result["metrics"]["return_pct"] == pytest.approx(0)
    assert result["rebalances"][0]["signal_date"] == "2024-01-31"
    assert result["rebalances"][0]["fill_date"] == "2024-02-01"
    assert result["rebalances"][0]["target_weights"] == {"A": 1.0, "B": 0.0}


def test_future_and_current_prices_cannot_change_first_target():
    opens, closes = _panels()
    baseline = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", spec=RotationSpec(1, 1), cost_rate=0)
    changed = closes.copy()
    changed.loc[changed.index >= "2024-02-01", "B"] *= 100
    alternative = simulate_daily_rotation(opens, changed, start="2024-02-01", end="2024-03-04", spec=RotationSpec(1, 1), cost_rate=0)
    assert baseline["rebalances"][0] == alternative["rebalances"][0]


def test_position_cap_leaves_residual_cash_and_costs_reduce_terminal_equity():
    opens, closes = _panels()
    result = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-02-29", spec=RotationSpec(1, 1, .15), cost_rate=.01)
    expected_net = 10_000 / (1 + .15 * .01)
    expected_final = expected_net - expected_net * .15 * .01
    assert result["metrics"]["ending_equity"] == pytest.approx(expected_final)
    assert result["metrics"]["mean_exposure_pct"] == pytest.approx(15)
    assert result["metrics"]["total_cost"] == pytest.approx(10_000 - expected_final)


def test_flat_start_segment_does_not_inherit_previous_months_profit():
    opens, closes = _panels()
    result = simulate_daily_rotation(opens, closes, start="2024-03-01", end="2024-03-04", spec=RotationSpec(1, 1), cost_rate=0)
    assert result["metrics"]["return_pct"] == pytest.approx(0)
    assert result["rebalances"][0]["signal_date"] == "2024-02-29"


def test_fixed_buy_hold_and_cash_are_matched_and_terminal_fee_is_paid():
    opens, closes = _panels()
    held = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", fixed_weights={"A": 1}, cost_rate=.01)
    assert held["metrics"]["ending_equity"] == pytest.approx(10_000 / 1.01 * 1.1 * .99)
    assert held["metrics"]["rebalance_count"] == 1
    assert held["metrics"]["terminal_exit_cost"] > 0
    cash = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", fixed_weights={}, cost_rate=.01)
    assert cash["metrics"]["return_pct"] == 0
    assert cash["metrics"]["total_cost"] == 0


def test_missing_calendar_price_rejected_without_silent_drop():
    opens, closes = _panels()
    opens.iloc[2, 0] = float("nan")
    with pytest.raises(ValueError, match="missing"):
        simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", spec=RotationSpec(1, 1))


def test_open_paper_account_does_not_charge_a_hypothetical_exit():
    opens, closes = _panels()
    held = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", fixed_weights={"A": 1}, cost_rate=.01, liquidate_terminal=False)
    assert held["metrics"]["ending_equity"] == pytest.approx(10_000 / 1.01 * 1.1)
    assert held["metrics"]["terminal_exit_cost"] == 0
    assert held["final_holdings"] == {"A": pytest.approx(10_000 / 1.01 / 200)}
    assert held["final_cash"] == pytest.approx(0, abs=1e-8)
    assert held["final_cash"] + held["final_holdings"]["A"] * 220 == pytest.approx(held["metrics"]["ending_equity"])


def test_single_session_paper_mark_has_no_spurious_annualization():
    opens, closes = _panels()
    held = simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-02-01", fixed_weights={"A": 1}, cost_rate=.01, liquidate_terminal=False)
    assert held["metrics"]["sessions"] == 1
    assert held["metrics"]["ending_equity"] == pytest.approx(10_000 / 1.01)
    assert held["metrics"]["cagr_pct"] is None
    assert held["metrics"]["annual_traded_notional_to_equity"] is None
    assert held["metrics"]["annualized_volatility_pct"] == 0
    assert held["metrics"]["sharpe_zero_cash"] == 0


def test_unknown_fixed_target_cannot_silently_disappear():
    opens, closes = _panels()
    with pytest.raises(ValueError, match="outside"):
        simulate_daily_rotation(opens, closes, start="2024-02-01", end="2024-03-04", fixed_weights={"missing": 1})
