"""Tests added after the original engine tests (which are frozen in test_fx_paper.py).

Every change the bot makes to its own code adds a test here.
"""
import pandas as pd
import pytest

import fx_paper as fx
import fx_review as rv
from test_fx_paper import BASE, T0, bars, fresh


def closed_trade(overrides, minutes=12, **kw):
    """Open a long EURUSD at T0, replay the given bars, return (state, bars, the closed trade)."""
    s = fresh()
    fx.open_position(s, "EURUSD", "long", dict(BASE), T0, units=2000, **kw)
    b = bars({"EURUSD": overrides}, minutes=minutes)
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=minutes))
    assert len(s["closed"]) == 1
    return s, b, s["closed"][0]


def test_stopped_out_then_target_reached_is_flagged():
    flat = (1.0800,) * 4
    s, b, t = closed_trade([flat, (1.0800, 1.0801, 1.0778, 1.0780), flat, (1.0800, 1.0835, 1.0800, 1.0830)],
                           sl_pips=20, tp_pips=30)
    r = rv.trade_review(t, b, dict(BASE))
    assert t["reason"] == "stop-loss" and t["sl0"] == pytest.approx(1.08005 - 0.0020)
    assert r["risk_pips"] == pytest.approx(20) and r["r"] == pytest.approx(-1.0)
    assert r["target_after"] and r["verdict"].startswith("Stopped out, then")


def test_winner_records_best_point_and_share_kept():
    s, b, t = closed_trade([(1.0800, 1.0840, 1.0800, 1.0838), (1.0838, 1.0839, 1.0820, 1.0822)],
                           sl_pips=20, trail=10, trail_after=15)
    r = rv.trade_review(t, b, dict(BASE))
    assert t["reason"] == "trailing stop" and t["sl0"] == pytest.approx(1.08005 - 0.0020)   # initial stop kept
    assert r["mfe"] == pytest.approx(39.0, abs=0.01) and r["pips"] == pytest.approx(29.0, abs=0.01)
    assert r["kept"] == pytest.approx(29.0 / 39.0, abs=0.01) and r["r"] == pytest.approx(1.45, abs=0.01)


def test_summary_counts_and_entry_kind_from_order():
    s = fresh()
    fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, sl_pips=10, tp_pips=10)
    b = bars({"EURUSD": [(1.0800, 1.0812, 1.0800, 1.0811), (1.0811, 1.0825, 1.0810, 1.0824)]})
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=6))
    out = rv.build(s, b, dict(BASE), T0 + pd.Timedelta(minutes=6))
    assert out["summary"]["n"] == 1 and out["summary"]["wins"] == 1
    assert out["summary"]["by_entry"] == {"stop": {"n": 1, "wins": 1, "pnl": pytest.approx(1.0, abs=0.01)}}
    assert "closed, 1 winners" in rv.text(out)


def test_forecast_is_scored_in_the_direction_called():
    idx = pd.date_range(T0, periods=5 * 60 + 1, freq="1min")
    px = [1.0800 - 0.0030 * i / (len(idx) - 1) for i in range(len(idx))]   # falls 30 pips in 5 hours
    b = {"EURUSD": pd.DataFrame({"Open": px, "High": px, "Low": px, "Close": px}, index=idx)}
    dec = {"n": 1, "t": T0.isoformat(), "pair": "EURUSD", "expect": "down", "price": 1.0800, "title": "t"}
    f = rv.forecast_review(dec, b, T0 + pd.Timedelta(hours=5))
    assert f["h4"] == pytest.approx(24.0, abs=0.2) and f["h4_final"] and f["result"] == "right"
    assert rv.forecast_review(dict(dec, expect="up"), b, T0 + pd.Timedelta(hours=5))["result"] == "wrong"
    assert rv.forecast_review(dict(dec, expect=None), b, T0) is None


def test_health_counts_late_runs_only_when_something_is_resting():
    s, b = fresh(), bars(minutes=6)
    ages = {"EURUSD": pd.Timedelta(minutes=1)}
    fx.note_health(s, b, T0, T0 + pd.Timedelta(minutes=6), False, ages)
    assert s["health"]["runs"] == 1 and "late_runs" not in s["health"]
    fx.note_health(s, b, T0, T0 + pd.Timedelta(minutes=6), True, ages)
    assert s["health"]["late_runs"] == 1 and s["health"]["worst_catchup"] == 6
    fx.note_health(s, b, T0 + pd.Timedelta(minutes=5), T0 + pd.Timedelta(minutes=6), True, ages)
    assert s["health"]["late_runs"] == 1 and s["health"]["runs"] == 3
