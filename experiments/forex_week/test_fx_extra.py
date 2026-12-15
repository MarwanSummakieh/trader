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


def test_entry_slip_is_measured_against_the_order_price():
    s = fresh()
    fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, sl_pips=30)
    fx.place_order(s, "GBPUSD", "short", "limit", 1.2520, dict(BASE), T0, units=1000, sl_pips=30)
    b = bars({"EURUSD": [(1.0800,) * 4, (1.0815,) * 4],            # jumps over the stop price: fills at the open
              "GBPUSD": [(1.2500, 1.2525, 1.2500, 1.2522)]})      # trades through the limit: fills at its price
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=6))
    eur, gbp = sorted(s["positions"], key=lambda p: p["pair"])
    assert eur["entry"] == pytest.approx(1.08155) and eur["order_price"] == 1.0810   # the fill itself is unchanged
    out = rv.build(s, b, dict(BASE), T0 + pd.Timedelta(minutes=6))
    slips = {e["pair"]: e for e in out["entries"]}
    assert slips["EURUSD"]["slip"] == pytest.approx(5.5) and slips["EURUSD"]["cost_usd"] == pytest.approx(0.55)
    assert slips["GBPUSD"]["slip"] == pytest.approx(0.0) and slips["EURUSD"]["open"]
    assert "stop entries: 1, average slip +5.5 pips" in rv.text(out)

    # a fill from before the order price was stored on the position is read from the account log
    del eur["order_price"]
    s["log"].append({"t": "x", "text": f"Placed order #{eur['from_order']} long stop EURUSD at 1.08100 (100x), SL 1.07800"})
    assert rv.entry_review(eur, s, dict(BASE))["slip"] == pytest.approx(5.5)
    market = fx.open_position(fresh(), "EURUSD", "long", dict(BASE), T0, units=1000, sl_pips=20)
    assert rv.entry_review(market, s, dict(BASE)) is None            # market entries have no order price


def test_file_swap_outlasts_a_brief_lock_and_a_cache_failure_does_not_stop_the_run(tmp_path, monkeypatch):
    real, calls = fx.os.replace, []

    def locked(times):
        def swap(src, dst):
            calls.append(dst)
            if len(calls) <= times:
                raise PermissionError(5, "Access is denied")   # what Windows raises while the file is open elsewhere
            return real(src, dst)
        return swap

    monkeypatch.setattr(fx.time, "sleep", lambda s: None)
    src, dst = tmp_path / "state.tmp", tmp_path / "state.json"
    src.write_text("new"), dst.write_text("old")
    monkeypatch.setattr(fx.os, "replace", locked(2))            # locked for two tries, free on the third
    fx.replace_file(src, dst)
    assert dst.read_text() == "new" and len(calls) == 3 and not src.exists()

    calls.clear()
    src.write_text("newer")
    monkeypatch.setattr(fx.os, "replace", locked(99))           # a lock that never clears
    with pytest.raises(PermissionError):                        # the account file must not be lost silently
        fx.replace_file(src, dst, tries=4)
    assert len(calls) == 4 and dst.read_text() == "new"

    # the price cache is only a shortcut: the run goes on and the failure is written to tick.log
    monkeypatch.setattr(fx, "CACHE_PATH", tmp_path / "bars_cache.pkl")
    monkeypatch.setattr(fx, "LOG_PATH", tmp_path / "tick.log")
    assert fx.save_cache(bars(minutes=3), T0) is False
    assert "price cache not saved, run continued: PermissionError" in (tmp_path / "tick.log").read_text()
    monkeypatch.setattr(fx.os, "replace", real)
    assert fx.save_cache(bars(minutes=3), T0) is True
    assert set(pd.read_pickle(tmp_path / "bars_cache.pkl")) == set(bars(minutes=3))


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


def test_order_with_active_from_sleeps_until_its_time_then_behaves_like_any_order(capsys):
    wake = T0 + pd.Timedelta(minutes=4)
    spike = [(1.0800, 1.0815, 1.0800, 1.0800),      # T0+1: through the buy stop while the order sleeps
             (1.0800,) * 4, (1.0800,) * 4,
             (1.0800, 1.0803, 1.0800, 1.0802),      # T0+4: awake, price under the stop: nothing yet
             (1.0802, 1.0813, 1.0802, 1.0812)]      # T0+5: breakout while awake: fills at its price

    def bracket(state, **kw):
        up = fx.place_order(state, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, sl_pips=10,
                            oco="news", **kw)
        dn = fx.place_order(state, "EURUSD", "short", "stop", 1.0790, dict(BASE), T0, units=1000, sl_pips=10,
                            oco="news", **kw)
        return up, dn

    # without the flag nothing changes: the first spike fills the order, and no new key is stored
    s = fresh()
    up, _ = bracket(s)
    assert "active_from" not in up and "armed" not in up
    fx.process_bars(s, bars({"EURUSD": spike}), T0 + pd.Timedelta(minutes=1))
    assert [p["opened_at"] for p in s["positions"]] == [(T0 + pd.Timedelta(minutes=1)).isoformat()]

    # with the flag the same spike is ignored, and the order fills on the breakout after it woke
    s = fresh()
    bracket(s, active_from=wake)
    assert fx.process_bars(s, bars({"EURUSD": spike}), T0 + pd.Timedelta(minutes=3))[0] == []
    assert len(s["orders"]) == 2 and not s["positions"]
    fx.print_status(s, dict(BASE), {"EURUSD": pd.Timedelta(minutes=1)}, T0)
    assert "ASLEEP until 2026-12-07T09:04" in capsys.readouterr().out
    ev = fx.process_bars(s, bars({"EURUSD": spike}), T0 + pd.Timedelta(minutes=5))[0]
    pos = s["positions"][0]
    assert pos["opened_at"] == (T0 + pd.Timedelta(minutes=5)).isoformat() and pos["entry"] == pytest.approx(1.0810)
    assert [e["reason"] for e in ev] == ["filled", "cancelled: other side filled"] and not s["orders"]

    # price already past the order when it wakes: that side is cancelled, not filled late; the other side stays
    s = fresh()
    bracket(s, active_from=wake)
    drift = [(1.0800,) * 4, (1.0806,) * 4, (1.0812,) * 4, (1.0814, 1.0816, 1.0813, 1.0815)]
    ev = fx.process_bars(s, bars({"EURUSD": drift}), T0 + pd.Timedelta(minutes=6))[0]
    assert [(e["side"], e["reason"]) for e in ev] == [("long", "cancelled: price was already past it when it switched on")]
    assert [o["side"] for o in s["orders"]] == ["short"] and s["orders"][0]["armed"] and not s["positions"]
    assert "cancelled: price was already past it" in fx.describe_event(ev[0])

    # a sleeping order still expires, and the times given have to make sense
    s = fresh()
    fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, active_from=wake,
                   expire=T0 + pd.Timedelta(minutes=10))
    ev = fx.process_bars(s, bars(minutes=12), T0 + pd.Timedelta(minutes=12))[0]
    assert [e["reason"] for e in ev] == ["expired"]
    with pytest.raises(fx.TradeError, match="earlier than --expire"):
        fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, active_from=wake, expire=wake)
    with pytest.raises(fx.TradeError, match="after the experiment ends"):
        fx.place_order(s, "EURUSD", "long", "stop", 1.0810, dict(BASE), T0, units=1000, active_from=fx.WINDOW_CLOSE)
    args = fx.build_parser().parse_args(["order", "EURUSD", "long", "stop", "1.081", "--lev", "5",
                                         "--active-from", "2026-12-09T18:55"])
    assert args.active_from == "2026-12-09T18:55"


def test_quotes_daily_shows_the_trend_that_five_days_of_bars_cannot(capsys):
    days = pd.date_range("2026-09-08", periods=66, freq="B", tz="UTC")

    def frame(closes):
        return pd.DataFrame({"High": [c + 0.002 for c in closes], "Low": [c - 0.002 for c in closes],
                             "Close": closes}, index=days)

    falling = [1.1600 - 0.0012 * i for i in range(66)]                     # three months straight down
    down = fx.daily_trend(frame(falling))
    assert down["trend"] == "down" and down["streak"] == -65 and down["pos"] < 5
    assert down["m3"] == pytest.approx((falling[-1] / falling[0] - 1) * 100)
    assert down["m1"] == pytest.approx((falling[-1] / falling[-22] - 1) * 100)
    bounce = fx.daily_trend(frame(falling[:-2] + [falling[-3] + 0.001, falling[-3] + 0.002]))
    assert bounce["trend"] == "down" and bounce["streak"] == 2                # a two-day bounce inside a downtrend
    up = fx.daily_trend(frame(falling[::-1]))
    assert up["trend"] == "up" and up["streak"] == 65 and up["pos"] > 95
    assert fx.daily_trend(frame(falling).tail(10)) is None and fx.daily_trend(None) is None   # too little history

    fx.print_quotes(bars(minutes=3), T0 + pd.Timedelta(minutes=3))            # plain `quotes` is unchanged
    assert "trendD" not in capsys.readouterr().out
    fx.print_daily({"EURUSD": frame(falling)})                                # `quotes --daily` adds the second table
    out = capsys.readouterr().out
    eur = next(l for l in out.splitlines() if l.startswith("EURUSD"))
    assert "down" in eur and "-65" in eur and "USDJPY  no daily data" in out
    assert fx.build_parser().parse_args(["quotes", "--daily"]).daily is True
    assert fx.build_parser().parse_args(["quotes"]).daily is False
