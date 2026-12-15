"""Tests beside the frozen engine tests in test_st_paper.py.

Every change the bot makes to its own code adds a test here.
"""
import pandas as pd
import pytest

import st_chart
import st_paper as fx
import st_review as rv
from test_st_paper import BASE, T0, bars, fresh

PP = 1.00025      # one percent of the entry price of a long in AAA (100.025)


def closed_trade(overrides, minutes=12, **kw):
    """Open a long AAA at T0, replay the given bars, return (state, bars, the closed trade)."""
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, units=2, **kw)
    b = bars({"AAA": overrides}, minutes=minutes)
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=minutes))
    assert len(s["closed"]) == 1
    return s, b, s["closed"][0]


def test_stopped_out_then_target_reached_is_flagged():
    flat = (100.00,) * 4
    s, b, t = closed_trade([flat, (100.00, 100.10, 97.80, 98.00), flat, (100.00, 103.50, 100.00, 103.00)],
                           sl_pct=2, tp_pct=3)
    r = rv.trade_review(t, b, dict(BASE))
    assert t["reason"] == "stop-loss" and t["sl0"] == pytest.approx(100.025 * 0.98, abs=1e-4)
    assert r["risk_pips"] == pytest.approx(2.0) and r["r"] == pytest.approx(-1.0)
    assert r["target_after"] and r["verdict"].startswith("Stopped out, then")


def test_winner_records_best_point_and_share_kept():
    s, b, t = closed_trade([(100.00, 104.00, 100.00, 103.80), (103.80, 103.90, 102.00, 102.20)],
                           sl_pct=2, trail=1, trail_after=1.5)
    r = rv.trade_review(t, b, dict(BASE))
    best, got = (104.00 - 0.025 - 100.025) / PP, (104.00 - 0.025 - PP - 100.025) / PP   # percent of the entry
    assert t["reason"] == "trailing stop" and t["sl0"] == pytest.approx(100.025 * 0.98, abs=1e-4)   # initial stop kept
    assert r["mfe"] == pytest.approx(best, abs=0.01) and r["pips"] == pytest.approx(got, abs=0.01)
    assert r["kept"] == pytest.approx(got / best, abs=0.01) and r["r"] == pytest.approx(got / 2, abs=0.01)
    assert r["session"] == "first hour"


def test_summary_counts_and_entry_kind_from_order():
    s = fresh()
    fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, sl_pct=1, tp_pct=1)
    b = bars({"AAA": [(100.00, 101.20, 100.00, 101.10), (101.10, 102.50, 101.00, 102.40)]})
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=6))
    out = rv.build(s, b, dict(BASE), T0 + pd.Timedelta(minutes=6))
    assert out["summary"]["n"] == 1 and out["summary"]["wins"] == 1
    assert out["summary"]["by_entry"] == {"stop": {"n": 1, "wins": 1, "pnl": pytest.approx(1.01, abs=0.01)}}
    text = rv.text(out)
    assert "closed, 1 winners" in text and "pips" not in text


def test_entry_slip_is_measured_against_the_order_price():
    s = fresh()
    fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, sl_pct=3)
    fx.place_order(s, "BBB", "short", "limit", 50.50, dict(BASE), T0, units=1, sl_pct=3)
    b = bars({"AAA": [(100.00,) * 4, (101.50,) * 4],              # jumps over the stop price: fills at the open
              "BBB": [(50.00, 50.60, 50.00, 50.55)]})            # trades through the limit: fills at its price
    fx.process_bars(s, b, T0 + pd.Timedelta(minutes=6))
    aaa, bbb = sorted(s["positions"], key=lambda p: p["pair"])
    assert aaa["entry"] == pytest.approx(101.525) and aaa["order_price"] == 101.00
    out = rv.build(s, b, dict(BASE), T0 + pd.Timedelta(minutes=6))
    slips = {e["pair"]: e for e in out["entries"]}
    assert slips["AAA"]["slip"] == pytest.approx(0.517, abs=0.001) and slips["AAA"]["cost_usd"] == pytest.approx(0.525, abs=0.006)
    assert slips["BBB"]["slip"] == pytest.approx(0.0) and slips["AAA"]["open"]
    assert "stop entries: 1, average slip +0.517%" in rv.text(out)

    # a fill whose order price is not on the position is read from the account log
    del aaa["order_price"]
    s["log"].append({"t": "x", "text": f"Placed order #{aaa['from_order']} long stop AAA at 101.00 (1 units), SL 98.00"})
    assert rv.entry_review(aaa, s, dict(BASE))["slip"] == pytest.approx(0.517, abs=0.001)
    market = fx.open_position(fresh(), "AAA", "long", dict(BASE), T0, units=1, sl_pct=2)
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
    px = [100.00 - 3.00 * i / (len(idx) - 1) for i in range(len(idx))]   # falls 3% in 5 hours
    b = {"AAA": pd.DataFrame({"Open": px, "High": px, "Low": px, "Close": px}, index=idx)}
    dec = {"n": 1, "t": T0.isoformat(), "pair": "AAA", "expect": "down", "price": 100.00, "title": "t"}
    f = rv.forecast_review(dec, b, T0 + pd.Timedelta(hours=5))
    assert f["h4"] == pytest.approx(2.4, abs=0.02) and f["h4_final"] and f["result"] == "right"
    assert rv.forecast_review(dict(dec, expect="up"), b, T0 + pd.Timedelta(hours=5))["result"] == "wrong"
    assert rv.forecast_review(dict(dec, expect=None), b, T0) is None


def test_health_counts_late_runs_only_when_something_is_resting():
    s, b = fresh(), bars(minutes=6)
    ages = {"SPY": pd.Timedelta(minutes=1)}
    fx.note_health(s, b, T0, T0 + pd.Timedelta(minutes=6), False, ages)
    assert s["health"]["runs"] == 1 and "late_runs" not in s["health"]
    fx.note_health(s, b, T0, T0 + pd.Timedelta(minutes=6), True, ages)
    assert s["health"]["late_runs"] == 1 and s["health"]["worst_catchup"] == 6
    fx.note_health(s, b, T0 + pd.Timedelta(minutes=5), T0 + pd.Timedelta(minutes=6), True, ages)
    assert s["health"]["late_runs"] == 1 and s["health"]["runs"] == 3


def test_order_with_active_from_sleeps_until_its_time_then_behaves_like_any_order(capsys):
    wake = T0 + pd.Timedelta(minutes=4)
    spike = [(100.00, 101.50, 100.00, 100.00),      # T0+1: through the buy stop while the order sleeps
             (100.00,) * 4, (100.00,) * 4,
             (100.00, 100.30, 100.00, 100.20),      # T0+4: awake, price under the stop: nothing yet
             (100.20, 101.30, 100.20, 101.20)]      # T0+5: breakout while awake: fills at its price

    def bracket(state, **kw):
        up = fx.place_order(state, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, sl_pct=1,
                            oco="news", **kw)
        dn = fx.place_order(state, "AAA", "short", "stop", 99.00, dict(BASE), T0, units=1, sl_pct=1,
                            oco="news", **kw)
        return up, dn

    # without the flag the first spike fills the order, and no extra key is stored
    s = fresh()
    up, _ = bracket(s)
    assert "active_from" not in up and "armed" not in up
    fx.process_bars(s, bars({"AAA": spike}), T0 + pd.Timedelta(minutes=1))
    assert [p["opened_at"] for p in s["positions"]] == [(T0 + pd.Timedelta(minutes=1)).isoformat()]

    # with the flag the same spike is ignored, and the order fills on the breakout after it woke
    s = fresh()
    bracket(s, active_from=wake)
    assert fx.process_bars(s, bars({"AAA": spike}), T0 + pd.Timedelta(minutes=3))[0] == []
    assert len(s["orders"]) == 2 and not s["positions"]
    fx.print_status(s, dict(BASE), {"AAA": pd.Timedelta(minutes=1)}, T0)
    assert "ASLEEP until 2026-12-10T15:04" in capsys.readouterr().out
    ev = fx.process_bars(s, bars({"AAA": spike}), T0 + pd.Timedelta(minutes=5))[0]
    pos = s["positions"][0]
    assert pos["opened_at"] == (T0 + pd.Timedelta(minutes=5)).isoformat() and pos["entry"] == pytest.approx(101.00)
    assert [e["reason"] for e in ev] == ["filled", "cancelled: other side filled"] and not s["orders"]

    # price already past the order when it wakes: that side is cancelled, not filled late; the other side stays
    s = fresh()
    bracket(s, active_from=wake)
    drift = [(100.00,) * 4, (100.60,) * 4, (101.20,) * 4, (101.40, 101.60, 101.30, 101.50)]
    ev = fx.process_bars(s, bars({"AAA": drift}), T0 + pd.Timedelta(minutes=6))[0]
    assert [(e["side"], e["reason"]) for e in ev] == [("long", "cancelled: price was already past it when it switched on")]
    assert [o["side"] for o in s["orders"]] == ["short"] and s["orders"][0]["armed"] and not s["positions"]
    assert "cancelled: price was already past it" in fx.describe_event(ev[0])

    # a sleeping order still expires, and the times given have to make sense
    s = fresh()
    fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, active_from=wake,
                   expire=T0 + pd.Timedelta(minutes=10))
    ev = fx.process_bars(s, bars(minutes=12), T0 + pd.Timedelta(minutes=12))[0]
    assert [e["reason"] for e in ev] == ["expired"]
    with pytest.raises(fx.TradeError, match="earlier than --expire"):
        fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, active_from=wake, expire=wake)
    with pytest.raises(fx.TradeError, match="after the experiment ends"):
        fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1, active_from=fx.WINDOW_CLOSE)
    args = fx.build_parser().parse_args(["order", "AAPL", "long", "stop", "281", "--lev", "2",
                                         "--active-from", "2026-12-10T18:55"])
    assert args.active_from == "2026-12-10T18:55"


def test_quotes_and_the_daily_trend_table(capsys):
    days = pd.date_range("2026-09-08", periods=66, freq="B", tz="UTC")

    def frame(closes):
        return pd.DataFrame({"High": [c + 0.2 for c in closes], "Low": [c - 0.2 for c in closes],
                             "Close": closes}, index=days)

    falling = [160.0 - 0.5 * i for i in range(66)]                         # three months straight down
    down = fx.daily_trend(frame(falling))
    assert down["trend"] == "down" and down["streak"] == -65 and down["pos"] < 5
    assert down["m3"] == pytest.approx((falling[-1] / falling[0] - 1) * 100)
    assert down["m1"] == pytest.approx((falling[-1] / falling[-22] - 1) * 100)
    bounce = fx.daily_trend(frame(falling[:-2] + [falling[-3] + 0.1, falling[-3] + 0.2]))
    assert bounce["trend"] == "down" and bounce["streak"] == 2                # a two-day bounce inside a downtrend
    up = fx.daily_trend(frame(falling[::-1]))
    assert up["trend"] == "up" and up["streak"] == 65 and up["pos"] > 95
    assert fx.daily_trend(frame(falling).tail(10)) is None and fx.daily_trend(None) is None   # too little history

    # the scan: yesterday closed at 100, today opened 2% higher and added 1% more
    idx = pd.DatetimeIndex([T0 - pd.Timedelta(days=1), T0, T0 + pd.Timedelta(minutes=1)])
    gap = pd.DataFrame({"Open": [100.0, 102.0, 102.0], "High": [100.0, 102.0, 103.1], "Low": [100.0, 102.0, 102.0],
                        "Close": [100.0, 102.0, 103.02]}, index=idx)
    fx.print_quotes({"AAA": gap, "BBB": bars()["BBB"]}, T0 + pd.Timedelta(minutes=2))
    out = capsys.readouterr().out
    rows = [l for l in out.splitlines() if l.startswith(("AAA", "BBB"))]
    assert rows[0].startswith("AAA") and "+3.02" in rows[0] and "+2.00" in rows[0]   # biggest mover first
    assert "trendD" not in out
    fx.print_daily({"AAA": frame(falling), "BBB": None})                      # `quotes --daily` adds the second table
    out = capsys.readouterr().out
    aaa = next(l for l in out.splitlines() if l.startswith("AAA"))
    assert "down" in aaa and "-65" in aaa
    assert "no daily data" in next(l for l in out.splitlines() if l.startswith("BBB"))
    args = fx.build_parser().parse_args(["quotes", "--daily", "--add", "RIVN", "SOFI"])
    assert args.daily is True and args.add == ["RIVN", "SOFI"]
    assert fx.build_parser().parse_args(["quotes"]).add == []


def test_liquidity_check_is_looked_up_once_and_remembered(monkeypatch):
    import yfinance

    calls = []

    class Fake:
        def __init__(self, symbol):
            self.symbol = symbol
            calls.append(symbol)

        def history(self, **kw):
            price, volume = {"BIG": (200.0, 3e6), "THIN": (40.0, 1e5), "PENNY": (2.0, 9e8)}[self.symbol]
            return pd.DataFrame({"Close": [price] * 21, "Volume": [volume] * 21})

    monkeypatch.setattr(yfinance, "Ticker", Fake)
    s = fresh()
    fx.admit(s, "BIG")                                   # $600M a day
    fx.admit(s, "BIG")
    assert calls == ["BIG"] and s["universe"]["BIG"]["ok"]
    for bad in ("THIN", "PENNY"):                        # $4M a day; under $5 a share
        with pytest.raises(fx.TradeError, match="liquidity rule"):
            fx.admit(s, bad)
    assert fx.active_symbols(s) == {"SPY", "QQQ"}
    fx.place_order(s, "AAA", "long", "stop", 101.00, dict(BASE), T0, units=1)
    assert fx.active_symbols(s) == {"SPY", "QQQ", "AAA"}


def test_dashboard_renders_a_stock_account():
    s = fresh()
    fx.open_position(s, "AAA", "long", dict(BASE), T0, units=2, sl_pct=2, tp_pct=1, note="test")
    fx.place_order(s, "BBB", "short", "stop", 49.00, dict(BASE), T0, lev=1, sl_pct=2, tp_pct=4)
    s["decisions"].append({"n": 1, "t": T0.isoformat(timespec="minutes"), "pair": "AAA", "title": "Buy the gap",
                           "text": "why", "equity": 100.0, "expect": "up", "price": 100.0})
    s["lessons"].append({"n": 1, "t": T0.isoformat(timespec="minutes"), "kind": "strategy", "title": "L",
                         "text": "x", "trades": [], "equity": 100.0})
    b = bars({"AAA": [(100.00, 100.40, 99.90, 100.30)] * 20 + [(100.30, 101.60, 100.20, 101.50)]}, minutes=90)
    now = T0 + pd.Timedelta(minutes=90)
    fx.process_bars(s, b, now)
    assert s["closed"] and s["closed"][0]["reason"] == "take-profit"
    mids = {k: float(v["Close"].iloc[-1]) for k, v in b.items()}
    page = st_chart.render(s, b, mids, now, live=False)
    assert "Stocks week" in page and "<h2>AAA</h2>" in page and "<h2>BBB</h2>" in page
    assert "Buy the gap" in page and "pips" not in page and "Forex" not in page
