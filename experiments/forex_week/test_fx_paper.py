"""Checks for the paper forex engine, using synthetic 1-minute bars."""
import pandas as pd
import pytest

import fx_paper as fx

T0 = pd.Timestamp("2026-12-07 09:00", tz="UTC")
LEV = fx.MAX_LEVERAGE
BASE = {"EURUSD": 1.0800, "GBPUSD": 1.2500, "USDJPY": 160.00, "USDCHF": 0.9000, "USDCAD": 1.4000,
        "AUDUSD": 0.6500, "NZDUSD": 0.6000, "EURJPY": 172.80, "GBPJPY": 200.00, "EURGBP": 0.8640}


def bars(overrides=None, minutes=6):
    """Flat bars at BASE for every pair; overrides = {pair: [(o, h, l, c), ...]} from T0+1m."""
    idx = pd.date_range(T0, periods=minutes + 1, freq="1min")
    out = {}
    for pair, px in BASE.items():
        rows = [(px, px, px, px)] * (minutes + 1)
        for i, r in enumerate((overrides or {}).get(pair, [])):
            rows[i + 1] = r
        out[pair] = pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close"])
    return out


def replay(state, overrides=None):
    return fx.process_bars(state, bars(overrides), T0 + pd.Timedelta(minutes=6))[0]


def fresh():
    return fx.new_state(T0)


def test_long_take_profit_pays_units_times_move():
    s = fresh()
    p = fx.open_position(s, "EURUSD", "long", dict(BASE), T0, units=4000, sl=1.0770, tp=1.0850)
    assert p["entry"] == pytest.approx(1.08005)
    assert p["margin"] == pytest.approx(4000 * 1.08 / LEV)
    ev = replay(s, {"EURUSD": [(1.0800, 1.0860, 1.0795, 1.0855)]})
    assert [e["reason"] for e in ev] == ["take-profit"]
    assert s["balance"] == pytest.approx(100 + 4000 * (1.0850 - 1.08005))


def test_stop_is_checked_before_target_and_gap_fills_at_open():
    s = fresh()
    fx.open_position(s, "EURUSD", "long", dict(BASE), T0, units=2000, sl=1.0780, tp=1.0820)
    ev = replay(s, {"EURUSD": [(1.0800, 1.0830, 1.0770, 1.0800)]})   # one bar touches both
    assert ev[0]["reason"] == "stop-loss" and ev[0]["exit"] == pytest.approx(1.0780)

    s = fresh()
    fx.open_position(s, "EURUSD", "long", dict(BASE), T0, units=2000, sl_pips=20)
    ev = replay(s, {"EURUSD": [(1.0760, 1.0765, 1.0755, 1.0760)]})
    assert ev[0]["exit"] == pytest.approx(1.0760 - 0.00005)  # gapped: bid at the open, worse than the stop


def test_short_usdjpy_profit_converts_to_usd():
    s = fresh()
    p = fx.open_position(s, "USDJPY", "short", dict(BASE), T0, units=3000, sl=161.00, tp=159.00)
    assert p["entry"] == pytest.approx(160.00 - 0.006)
    ev = replay(s, {"USDJPY": [(160.00, 160.05, 158.90, 159.00)]})
    assert ev[0]["reason"] == "take-profit"
    assert ev[0]["pnl"] == pytest.approx(3000 * (159.994 - 159.00) / 160.00, abs=1e-3)


def test_cross_pair_uses_usdjpy_for_pnl_and_eurusd_for_margin():
    s = fresh()
    p = fx.open_position(s, "EURJPY", "long", dict(BASE), T0, units=1000)
    assert p["margin"] == pytest.approx(1000 * 1.08 / LEV)
    mids = dict(BASE, EURJPY=173.80)
    assert fx.pnl_usd(p, fx.exit_price(p, 173.80), mids) == pytest.approx(1000 * (173.791 - 172.809) / 160.0)


def test_margin_limit_rejects_oversized_trade():
    s = fresh()
    with pytest.raises(fx.TradeError):
        fx.open_position(s, "EURUSD", "long", dict(BASE), T0, lev=LEV + 1)
    p = fx.open_position(s, "EURUSD", "long", dict(BASE), T0, lev=LEV)
    assert p["notional_usd"] == pytest.approx(100 * LEV, abs=2)
    with pytest.raises(fx.TradeError):
        fx.open_position(s, "GBPUSD", "long", dict(BASE), T0, units=100)


def test_stop_out_liquidates_at_half_margin():
    s = fresh()
    fx.open_position(s, "EURUSD", "long", dict(BASE), T0, lev=LEV)  # no stop loss
    ev = replay(s, {"EURUSD": [(1.0800, 1.0800, 1.0798, 1.0798), (1.0798, 1.0798, 1.0700, 1.0710)]})
    assert [e["reason"] for e in ev] == ["margin stop-out"]
    assert not s["positions"] and 0 <= s["balance"] < 50


def test_bars_before_entry_are_ignored_and_window_is_enforced():
    s = fresh()
    later = T0 + pd.Timedelta(minutes=3)
    fx.open_position(s, "EURUSD", "long", dict(BASE), later, units=1000, sl=1.0790)
    ev = replay(s, {"EURUSD": [(1.0800, 1.0800, 1.0700, 1.0800)]})  # crash at T0+1m, before the entry
    assert ev == [] and len(s["positions"]) == 1
    with pytest.raises(fx.TradeError):
        fx.open_position(fresh(), "EURUSD", "long", dict(BASE), fx.WINDOW_CLOSE, units=1000)
    with pytest.raises(fx.TradeError):
        fx.open_position(fresh(), "EURUSD", "long", dict(BASE), T0, units=1000, sl=1.0900)


def test_breakout_order_fills_sizes_at_fill_and_cancels_its_oco_partner():
    s = fresh()
    fx.place_order(s, "EURUSD", "long", "stop", 1.0820, dict(BASE), T0, lev=20, sl_pips=15, tp_pips=40, oco="brk")
    fx.place_order(s, "EURUSD", "short", "stop", 1.0780, dict(BASE), T0, lev=20, sl_pips=15, oco="brk")
    with pytest.raises(fx.TradeError):   # a buy stop must sit above the market
        fx.place_order(s, "EURUSD", "long", "stop", 1.0790, dict(BASE), T0, lev=5)
    ev = replay(s, {"EURUSD": [(1.0800, 1.0825, 1.0800, 1.0822)] + [(1.0822,) * 4] * 5})
    assert [e["reason"] for e in ev] == ["filled", "cancelled: other side filled"]
    pos = s["positions"][0]
    assert pos["entry"] == pytest.approx(1.0820) and pos["units"] == int(100 * 20 / 1.08)
    assert pos["sl"] == pytest.approx(1.0805) and pos["tp"] == pytest.approx(1.0860)
    assert s["orders"] == []


def test_limit_order_fills_on_pullback_and_expired_order_is_cancelled():
    s = fresh()
    fx.place_order(s, "EURUSD", "long", "limit", 1.0790, dict(BASE), T0, units=1000, sl=1.0770)
    fx.place_order(s, "GBPUSD", "short", "limit", 1.2600, dict(BASE), T0, units=1000,
                   expire=T0 + pd.Timedelta(minutes=2))
    ev = replay(s, {"EURUSD": [(1.0800, 1.0800, 1.0788, 1.0792)]})
    assert sorted(e["reason"] for e in ev) == ["expired", "filled"]
    assert s["positions"][0]["entry"] == pytest.approx(1.0790)


def test_order_is_shrunk_to_the_margin_that_is_left():
    s = fresh()
    fx.open_position(s, "USDJPY", "long", dict(BASE), T0, lev=LEV * 0.9)
    fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, lev=LEV)
    replay(s, {"EURUSD": [(1.0800, 1.0812, 1.0800, 1.0811)]})
    assert len(s["positions"]) == 2
    assert fx.used_margin(s) <= fx.equity(s, dict(BASE, EURUSD=1.0811)) + 0.5


def test_trailing_stop_follows_price_then_exits_with_a_profit():
    s = fresh()
    fx.open_position(s, "EURUSD", "long", dict(BASE), T0, units=2000, sl_pips=20, trail=10, trail_after=15)
    ev = replay(s, {"EURUSD": [(1.0800, 1.0810, 1.0799, 1.0810),    # +10 pips: not trailing yet
                               (1.0810, 1.0840, 1.0809, 1.0838),    # +40: stop trails to 1.08295
                               (1.0838, 1.0839, 1.0825, 1.0826)]})  # falls through the trailed stop
    assert [e["reason"] for e in ev] == ["trailing stop"]
    assert ev[0]["exit"] == pytest.approx(1.0840 - 0.00005 - 0.0010)
    assert ev[0]["pnl"] > 0


def test_timed_exit_closes_at_the_bar_open():
    s = fresh()
    fx.open_position(s, "EURUSD", "short", dict(BASE), T0, units=1000,
                     close_at=(T0 + pd.Timedelta(minutes=2)).isoformat())
    ev = replay(s, {"EURUSD": [(1.0800, 1.0800, 1.0790, 1.0790), (1.0790, 1.0795, 1.0785, 1.0790)]})
    assert ev[0]["reason"] == "timed exit" and ev[0]["exit"] == pytest.approx(1.0790 + 0.00005)
