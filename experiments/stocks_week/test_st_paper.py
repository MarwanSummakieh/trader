"""Checks for the paper stock engine, using synthetic 1-minute bars. Frozen: the check-ins never edit this file."""
import pandas as pd
import pytest

import st_paper as fx

T0 = pd.Timestamp("2026-12-10 15:00", tz="UTC")     # a Thursday, half an hour into the session
LEV = fx.MAX_LEVERAGE
BASE = {"SPY": 600.00, "QQQ": 500.00, "AAA": 100.00, "BBB": 50.00}
for _sym, _px in BASE.items():
    fx.set_spread(_sym, _px)                        # 5 basis points: AAA 0.05, BBB 0.025
HS = {sym: fx.half_spread(sym) for sym in BASE}


def bars(overrides=None, minutes=6):
    """Flat bars at BASE for every symbol; overrides = {symbol: [(o, h, l, c), ...]} from T0+1m."""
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


def test_spread_is_basis_points_of_the_price_with_a_one_cent_floor():
    assert HS["AAA"] == pytest.approx(0.025) and HS["BBB"] == pytest.approx(0.0125)
    fx.set_spread("CHEAP", 8.00)
    assert fx.half_spread("CHEAP") == pytest.approx(0.005)          # one cent in total
    assert fx.half_spread("NEVERSEEN") == pytest.approx(fx.MIN_SPREAD / 2)


def test_shares_are_fractional_and_rounded_down():
    assert fx.shares(100, 333.33) == pytest.approx(0.3000)
    assert fx.shares(100, 600) == pytest.approx(0.1666)
    p = fx.open_position(fresh(), "SPY", "long", dict(BASE), T0, lev=1)
    assert p["units"] == pytest.approx(0.1666) and p["notional_usd"] == pytest.approx(100, abs=0.1)


def test_long_take_profit_pays_shares_times_move():
    s = fresh()
    p = fx.open_position(s, "AAA", "long", dict(BASE), T0, units=4, sl=98.00, tp=103.00)
    assert p["entry"] == pytest.approx(100.025)
    assert p["margin"] == pytest.approx(4 * 100.025 / LEV, abs=1e-4)
    ev = replay(s, {"AAA": [(100.00, 103.50, 99.90, 103.20)]})
    assert [e["reason"] for e in ev] == ["take-profit"]
    assert s["balance"] == pytest.approx(100 + 4 * (103.00 - 100.025))


def test_stop_is_checked_before_target_and_gap_fills_at_open():
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, units=2, sl=99.00, tp=101.00)
    ev = replay(s, {"AAA": [(100.00, 101.50, 98.50, 100.00)]})   # one bar touches both
    assert ev[0]["reason"] == "stop-loss" and ev[0]["exit"] == pytest.approx(99.00)

    s = fresh()
    p = fx.open_position(s, "AAA", "long", dict(BASE), T0, units=2, sl_pct=2)
    assert p["sl"] == pytest.approx(100.025 * 0.98, abs=1e-4)
    ev = replay(s, {"AAA": [(97.00, 97.20, 96.80, 97.00)]})
    assert ev[0]["exit"] == pytest.approx(97.00 - 0.025)  # gapped: bid at the open, worse than the stop


def test_short_profit_and_percent_stops_scale_with_the_price():
    s = fresh()
    p = fx.open_position(s, "BBB", "short", dict(BASE), T0, units=6, sl_pct=2, tp=49.00)
    assert p["entry"] == pytest.approx(50.00 - 0.0125)
    assert p["sl"] == pytest.approx(49.9875 * 1.02, abs=1e-4)      # 2% of a $50 stock is $1
    ev = replay(s, {"BBB": [(50.00, 50.05, 48.90, 49.00)]})
    assert ev[0]["reason"] == "take-profit"
    assert ev[0]["pnl"] == pytest.approx(6 * (49.9875 - 49.00), abs=1e-3)


def test_margin_limit_rejects_oversized_trade():
    s = fresh()
    with pytest.raises(fx.TradeError):
        fx.open_position(s, "AAA", "long", dict(BASE), T0, lev=LEV + 1)
    p = fx.open_position(s, "AAA", "long", dict(BASE), T0, lev=LEV)
    assert p["notional_usd"] == pytest.approx(100 * LEV, abs=1)
    with pytest.raises(fx.TradeError):
        fx.open_position(s, "BBB", "long", dict(BASE), T0, units=1)


def test_stop_out_liquidates_at_half_margin():
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, lev=LEV)  # no stop loss
    ev = replay(s, {"AAA": [(100.00, 100.00, 99.90, 99.90), (99.90, 99.90, 89.00, 89.50)]})
    assert [e["reason"] for e in ev] == ["margin stop-out"]
    assert not s["positions"] and 0 <= s["balance"] < 50


def test_a_gap_cannot_lose_more_than_the_account():
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, lev=LEV, sl=98.00)
    ev = replay(s, {"AAA": [(70.00, 70.50, 69.50, 70.00)]})       # opens 30% lower: 5x leverage loses 150%
    assert ev[0]["exit"] == pytest.approx(70.00 - 0.025) and ev[0]["pnl"] < -100
    assert s["balance"] == 0.0 and not s["positions"]


def test_bars_before_entry_are_ignored_and_window_is_enforced():
    s = fresh()
    later = T0 + pd.Timedelta(minutes=3)
    fx.open_position(s, "AAA", "long", dict(BASE), later, units=1, sl=99.00)
    ev = replay(s, {"AAA": [(100.00, 100.00, 90.00, 100.00)]})  # crash at T0+1m, before the entry
    assert ev == [] and len(s["positions"]) == 1
    for when in (fx.WINDOW_CLOSE, fx.WINDOW_OPEN - pd.Timedelta(minutes=1)):
        with pytest.raises(fx.TradeError):
            fx.open_position(fresh(), "AAA", "long", dict(BASE), when, units=1)
    with pytest.raises(fx.TradeError):
        fx.open_position(fresh(), "AAA", "long", dict(BASE), T0, units=1, sl=101.00)


def test_only_loaded_us_symbols_can_be_traded():
    for bad in ("aaa", "TOOLONGX", "", "AA A", "1AA"):
        with pytest.raises(fx.TradeError):
            fx.check_pair_side(bad, "long")
    fx.check_pair_side("BRK-B", "short")
    with pytest.raises(fx.TradeError, match="no price loaded"):
        fx.open_position(fresh(), "ZZZ", "long", dict(BASE), T0, units=1)
    with pytest.raises(fx.TradeError):
        fx.check_pair_side("AAA", "sideways")


def test_liquidity_rule_uses_the_recorded_check():
    s = fresh()
    s["universe"] = {"AAA": {"price": 100.0, "dollar_volume": 5e9, "ok": True},
                     "PENNY": {"price": 1.2, "dollar_volume": 4e6, "ok": False}}
    fx.admit(s, "AAA")
    with pytest.raises(fx.TradeError, match="liquidity rule"):
        fx.admit(s, "PENNY")


def test_breakout_order_fills_sizes_at_fill_and_cancels_its_oco_partner():
    s = fresh()
    fx.place_order(s, "AAA", "long", "stop", 102.00, dict(BASE), T0, lev=2, sl_pct=1.5, tp_pct=4, oco="brk")
    fx.place_order(s, "AAA", "short", "stop", 98.00, dict(BASE), T0, lev=2, sl_pct=1.5, oco="brk")
    with pytest.raises(fx.TradeError):   # a buy stop must sit above the market
        fx.place_order(s, "AAA", "long", "stop", 99.00, dict(BASE), T0, lev=2)
    ev = replay(s, {"AAA": [(100.00, 102.50, 100.00, 102.20)] + [(102.20,) * 4] * 5})
    assert [e["reason"] for e in ev] == ["filled", "cancelled: other side filled"]
    pos = s["positions"][0]
    assert pos["entry"] == pytest.approx(102.00) and pos["units"] == pytest.approx(1.9607)
    assert pos["sl"] == pytest.approx(102.00 * 0.985) and pos["tp"] == pytest.approx(102.00 * 1.04)
    assert s["orders"] == []


def test_limit_order_fills_on_pullback_and_expired_order_is_cancelled():
    s = fresh()
    fx.place_order(s, "AAA", "long", "limit", 99.00, dict(BASE), T0, units=1, sl=97.00)
    fx.place_order(s, "BBB", "short", "limit", 51.00, dict(BASE), T0, units=1,
                   expire=T0 + pd.Timedelta(minutes=2))
    ev = replay(s, {"AAA": [(100.00, 100.00, 98.80, 99.20)]})
    assert sorted(e["reason"] for e in ev) == ["expired", "filled"]
    assert s["positions"][0]["entry"] == pytest.approx(99.00)


def test_order_is_shrunk_to_the_margin_that_is_left():
    s = fresh()
    fx.open_position(s, "BBB", "long", dict(BASE), T0, lev=LEV * 0.9)
    fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, lev=LEV)
    replay(s, {"AAA": [(100.00, 101.20, 100.00, 101.10)]})
    assert len(s["positions"]) == 2
    assert fx.used_margin(s) <= fx.equity(s, dict(BASE, AAA=101.10)) + 0.5


def test_trailing_stop_follows_price_then_exits_with_a_profit():
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, units=2, sl_pct=2, trail=1, trail_after=1.5)
    ev = replay(s, {"AAA": [(100.00, 101.00, 99.90, 101.00),     # +1%: not trailing yet
                            (101.00, 104.00, 100.90, 103.80),    # +4%: stop trails 1% of entry under the high
                            (103.80, 103.90, 102.50, 102.60)]})  # falls through the trailed stop
    assert [e["reason"] for e in ev] == ["trailing stop"]
    assert ev[0]["exit"] == pytest.approx(104.00 - 0.025 - 1.00025)
    assert ev[0]["pnl"] > 0


def test_timed_exit_closes_at_the_bar_open():
    s = fresh()
    fx.open_position(s, "BBB", "short", dict(BASE), T0, units=1,
                     close_at=(T0 + pd.Timedelta(minutes=2)).isoformat())
    ev = replay(s, {"BBB": [(50.00, 50.00, 49.90, 49.90), (49.90, 49.95, 49.85, 49.90)]})
    assert ev[0]["reason"] == "timed exit" and ev[0]["exit"] == pytest.approx(49.90 + 0.0125)


def test_market_hours_and_timed_exits_inside_them():
    day = pd.Timestamp("2026-12-10", tz="UTC")
    at = lambda h, m: day + pd.Timedelta(hours=h, minutes=m)
    assert fx.in_session(at(14, 30)) and fx.in_session(at(20, 59)) and fx.in_session(at(14, 25))
    assert not fx.in_session(at(14, 15)) and not fx.in_session(at(21, 20)) and not fx.in_session(at(3, 0))
    assert not fx.in_session(pd.Timestamp("2026-12-12 16:00", tz="UTC"))          # Saturday
    assert fx.session_time("2026-12-10T20:55") == at(20, 55).isoformat()
    for bad in ("2026-12-10T21:00", "2026-12-10T14:29", "2026-12-12T16:00"):
        with pytest.raises(fx.TradeError, match="outside US regular hours"):
            fx.session_time(bad)
