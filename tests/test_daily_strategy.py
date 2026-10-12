"""Monthly decisions must remain causal and distinguish missing data from cash."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.strategies import monthly_rotation_targets


def monthly_closes():
    # Exact month ends make the six-month horizon unambiguous.
    index = pd.to_datetime(["2025-03-31", "2025-09-30", "2025-10-31"])
    return pd.DataFrame({
        "SPY": [100.0, 110.0, 80.0],
        "QQQ": [100.0, 130.0, 200.0],
        "TLT": [100.0, 90.0, 150.0],
    }, index=index)


def test_monthly_ranking_and_fixed_slots():
    result = monthly_rotation_targets(monthly_closes(), date(2025, 10, 1), top_n=3)
    assert result.ready
    assert result.signal_date == date(2025, 9, 30)
    assert result.execution_month == "2025-10"
    assert result.momentum["QQQ"] == pytest.approx(0.30)
    assert result.target_weights == {"QQQ": 1 / 3, "SPY": 1 / 3}
    assert sum(result.target_weights.values()) == pytest.approx(2 / 3)


def test_future_prices_and_same_month_changes_cannot_change_signal():
    closes = monthly_closes()
    expected = monthly_rotation_targets(closes, date(2025, 10, 1))
    closes.loc[pd.Timestamp("2025-10-31")] = [1e9, 1.0, 1e8]
    closes.loc[pd.Timestamp("2026-03-31")] = [1e12, 1e6, 1e7]
    assert monthly_rotation_targets(closes, date(2025, 10, 29)) == expected
    assert monthly_rotation_targets(closes.iloc[:2], date(2025, 10, 1)) == expected


def test_completed_month_end_horizon_includes_march_31():
    closes = monthly_closes()
    closes.loc[pd.Timestamp("2025-03-28")] = [1.0, 1.0, 1.0]
    result = monthly_rotation_targets(closes.sort_index(), date(2025, 10, 1), top_n=1)
    assert result.momentum["SPY"] == pytest.approx(0.10)
    assert result.target_weights == {"QQQ": 1.0}


def test_tied_ranks_have_stable_ticker_order():
    closes = monthly_closes()[["SPY", "QQQ"]]
    closes.loc[pd.Timestamp("2025-09-30"), :] = 110.0
    result = monthly_rotation_targets(closes, date(2025, 10, 1), top_n=1)
    assert result.target_weights == {"QQQ": 1.0}
    assert monthly_rotation_targets(closes.iloc[:, ::-1], date(2025, 10, 1), top_n=1).target_weights == result.target_weights


def test_nonpositive_momentum_is_an_explicit_cash_signal():
    closes = monthly_closes()
    closes.loc[pd.Timestamp("2025-09-30")] = [100.0, 95.0, 90.0]
    result = monthly_rotation_targets(closes, date(2025, 10, 1))
    assert result.ready
    assert result.target_weights == {}


@pytest.mark.parametrize("bad_close", [np.nan, np.inf, -1.0, 0.0, "bad"])
def test_missing_constituent_does_not_change_ranking_or_trigger_cash_exit(bad_close):
    closes = monthly_closes().astype(object)
    closes.loc[pd.Timestamp("2025-09-30"), "TLT"] = bad_close
    result = monthly_rotation_targets(closes, date(2025, 10, 1))
    assert not result.ready
    assert result.target_weights == {}


def test_insufficient_history_and_stale_signal_fail_closed():
    assert not monthly_rotation_targets(monthly_closes().iloc[1:], date(2025, 10, 1)).ready
    closes = monthly_closes().rename(index={pd.Timestamp("2025-09-30"): pd.Timestamp("2025-09-20")})
    assert not monthly_rotation_targets(closes, date(2025, 10, 1)).ready


def test_weekend_month_end_uses_last_available_session():
    closes = pd.DataFrame({"SPY": [100.0, 120.0]}, index=pd.to_datetime(["2025-02-28", "2025-08-29"]))
    result = monthly_rotation_targets(closes, date(2025, 9, 2), top_n=1)
    assert result.ready
    assert result.signal_date == date(2025, 8, 29)
    assert result.target_weights == {"SPY": 1.0}


def test_twelve_month_lookback_and_fewer_assets_keep_fixed_slot_weight():
    closes = pd.DataFrame({"SPY": [100.0, 150.0]}, index=pd.to_datetime(["2024-09-30", "2025-09-30"]))
    result = monthly_rotation_targets(closes, date(2025, 10, 1), lookback_months=12, top_n=3)
    assert result.ready
    assert result.target_weights == {"SPY": 1 / 3}


def test_timezone_labels_keep_the_written_session_date():
    closes = monthly_closes()
    closes.index = closes.index.tz_localize("UTC")
    result = monthly_rotation_targets(closes, pd.Timestamp("2025-10-01", tz="America/New_York"))
    assert result.signal_date == date(2025, 9, 30)
    assert result.target_weights == {"QQQ": 1 / 3, "SPY": 1 / 3}


@pytest.mark.parametrize("kwargs", [{"top_n": 0}, {"top_n": 1.5}, {"top_n": True}, {"lookback_months": 0}])
def test_invalid_parameters_rejected(kwargs):
    with pytest.raises(ValueError):
        monthly_rotation_targets(monthly_closes(), date(2025, 10, 1), **kwargs)


def test_unsorted_or_duplicate_session_dates_rejected():
    with pytest.raises(ValueError):
        monthly_rotation_targets(monthly_closes().iloc[::-1], date(2025, 10, 1))
    with pytest.raises(ValueError):
        monthly_rotation_targets(pd.concat([monthly_closes(), monthly_closes()]), date(2025, 10, 1))
