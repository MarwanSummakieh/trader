"""Market monitor, news pulse and the aggressive regime sleeve."""
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paper_rotation import PaperRotationRuntime, RuntimeSettings, strategy_switch_pending
import src.rotation_execution as execution
from src.macro_signals import inflation_regime, weekly_regimes
from src.market_monitor import MarketMonitor
from src.news_pulse import NewsPulse, classify
from src.rotation_dashboard import RotationDashboard, make_rotation_api
from src.strategies import SLEEVE_SYMBOLS, TACTICAL_UNIVERSE, tactical_target_weights
import tests.test_rotation_execution as helpers
from tests.test_paper_rotation import Clock, News, QuoteBroker

MONDAY = datetime(2026, 10, 12, 15, 0, tzinfo=timezone.utc)


def sessions(count, end="2026-10-09"):
    return pd.bdate_range(end=end, periods=count)


def price_panel(values, vix=15.0, vix_3m=18.0):
    index = sessions(len(values))
    return pd.DataFrame({"QQQ": values, "VIX": vix, "VIX3M": vix_3m}, index=index)


def cpi_series(annual_rates):
    """Monthly index built from one annualised rate per month, ending 2026-09."""
    index = pd.date_range(end="2026-09-01", periods=len(annual_rates), freq="MS")
    return pd.Series(100 * np.cumprod([(1 + rate) ** (1 / 12) for rate in annual_rates]), index=index)


# --- signals ---------------------------------------------------------------

def test_trend_follows_the_200_day_average_and_stress_needs_inverted_vix():
    rising = price_panel(np.linspace(100, 200, 300))
    up = weekly_regimes(rising["QQQ"], rising["VIX"], rising["VIX3M"]).iloc[-1]
    assert up["trend_up"] and not up["stress"]
    falling = price_panel(np.concatenate([np.linspace(100, 200, 250), np.linspace(198, 120, 50)]), vix=40, vix_3m=30)
    down = weekly_regimes(falling["QQQ"], falling["VIX"], falling["VIX3M"]).iloc[-1]
    assert not down["trend_up"] and down["stress"]
    missing = weekly_regimes(falling["QQQ"], falling["VIX"], falling["VIX3M"] * np.nan).iloc[-1]
    assert not missing["stress"]  # an unknown reading is never treated as a short trigger


def test_regimes_are_taken_at_the_last_session_of_each_week():
    panel = price_panel(np.linspace(100, 200, 300))
    weekly = weekly_regimes(panel["QQQ"], panel["VIX"], panel["VIX3M"])
    assert all(stamp.weekday() == 4 for stamp in weekly.index) and weekly.index[-1] == pd.Timestamp("2026-10-09")


def test_inflation_needs_a_high_and_accelerating_rate():
    calm = inflation_regime(cpi_series([0.02] * 36), date(2026, 11, 15))
    assert not calm["active"] and calm["yoy_pct"] == pytest.approx(2.0, abs=0.01)
    hot = inflation_regime(cpi_series([0.02] * 24 + [0.06] * 12), date(2026, 11, 15))
    assert hot["active"] and hot["yoy_pct"] > hot["yoy_6m_ago_pct"] and hot["data_month"] == "2026-09"
    cooling = inflation_regime(cpi_series([0.08] * 24 + [0.04] * 12), date(2026, 11, 15))
    assert not cooling["active"] and cooling["yoy_pct"] >= 3  # high but falling


def test_inflation_ignores_cpi_that_was_not_published_yet():
    series = cpi_series([0.02] * 35 + [0.60])  # a shock in the newest month
    early = inflation_regime(series, date(2026, 10, 1))   # September CPI appears mid-October
    assert early["data_month"] == "2026-08" and not early["active"]
    assert inflation_regime(series, date(2026, 10, 20))["data_month"] == "2026-09"
    assert inflation_regime(pd.Series(dtype=float), date(2026, 10, 20)) == {
        "active": False, "yoy_pct": None, "yoy_6m_ago_pct": None, "data_month": None}


@pytest.mark.parametrize("regime,leverage,short,expected", [
    (dict(trend_up=True, stress=False, inflation=False), 2, False, {"QLD": 1.0}),
    (dict(trend_up=True, stress=False, inflation=False), 3, False, {"TQQQ": 1.0}),
    (dict(trend_up=True, stress=True, inflation=True), 2, True, {"QLD": 0.5, "GLD": 0.25, "DBC": 0.25}),
    (dict(trend_up=False, stress=True, inflation=True), 2, False, {"SGOV": 1.0}),
    (dict(trend_up=False, stress=False, inflation=False), 3, True, {"SGOV": 1.0}),
    (dict(trend_up=False, stress=True, inflation=False), 2, True, {"PSQ": 1.0}),
    (dict(trend_up=False, stress=True, inflation=False), 3, True, {"SQQQ": 1.0}),
])
def test_regime_maps_to_one_allocation(regime, leverage, short, expected):
    weights = tactical_target_weights(**regime, leverage=leverage, allow_short=short)
    assert weights == expected and sum(weights.values()) == pytest.approx(1.0)
    assert set(weights) <= set(TACTICAL_UNIVERSE) <= set(SLEEVE_SYMBOLS)


def test_unknown_leverage_is_rejected():
    with pytest.raises(ValueError, match="2 or 3"):
        tactical_target_weights(trend_up=True, stress=False, inflation=False, leverage=5)
    with pytest.raises(ValueError):
        RuntimeSettings(strategy="tactical", tactical_leverage=4)
    assert len(SLEEVE_SYMBOLS) == len(set(SLEEVE_SYMBOLS))


# --- news pulse ------------------------------------------------------------

@pytest.mark.parametrize("headline,topic", [
    ("US inflation jumps to 4.1% as consumer prices rise again", "inflation"),
    ("Fed signals another rate hike as Treasury yields climb", "interest rates"),
    ("Tech layoffs spread as recession fears grow", "recession and jobs"),
    ("Stocks tumble in worst sell-off since March", "market selloff"),
    ("Regional lender collapses after bank run", "banking stress"),
    ("Oil prices surge as new tariffs hit imports", "geopolitics and trade"),
])
def test_headlines_are_sorted_into_topics(headline, topic):
    assert topic in classify(headline)
    assert classify("Ronaldinho makes comeback in Ravenna win") == []


class Feed:
    def __init__(self, items=None, status=200):
        self.status_code = status
        body = "".join(f"<item><title>{title}</title><link>https://example.com/a</link>"
                       f"<pubDate>{format_datetime(stamp)}</pubDate></item>" for title, stamp in items or [])
        self.content = f"<rss><channel>{body}</channel></rss>".encode()


class FeedSession:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response


def test_pulse_counts_recent_topics_and_survives_a_dead_feed():
    session = FeedSession({
        "good": Feed([("Inflation jumps as consumer prices rise", MONDAY - timedelta(hours=2)),
                      ("Stocks tumble on rate hike fears", MONDAY - timedelta(hours=5)),
                      ("Inflation was the story last week", MONDAY - timedelta(hours=40)),
                      ("Local team wins the cup", MONDAY - timedelta(hours=1))]),
        "dead": RuntimeError("connection refused"), "empty": Feed(status=503)})
    pulse = NewsPulse(session=session, feeds={"Good": "good", "Dead": "dead", "Empty": "empty"})
    extra = [{"headline": "Fed holds interest rates steady", "published_at": (MONDAY - timedelta(hours=3)).isoformat(),
              "source": "Alpaca/Benzinga", "url": "javascript:alert(1)"}]
    reading = pulse.read(MONDAY, extra)
    assert reading["topics"]["inflation"] == 1 and reading["topics"]["market selloff"] == 1
    assert reading["topics"]["interest rates"] == 2 and reading["headline_count"] == 4
    assert [row["available"] for row in reading["sources"]] == [True, False, False]
    assert all(row["topics"] for row in reading["headlines"])
    assert next(row for row in reading["headlines"] if row["source"] == "Alpaca/Benzinga")["url"] == ""
    assert pulse.read(MONDAY + timedelta(minutes=5)) is reading and len(session.calls) == 3  # cached ten minutes


# --- monitor ---------------------------------------------------------------

def monitor_with(panel, cpi, **kwargs):
    calls = []

    def prices(today):
        calls.append(today)
        if isinstance(panel, Exception):
            raise panel
        return panel.loc[panel.index < pd.Timestamp(today)]

    return MarketMonitor(price_reader=prices, cpi_reader=lambda: cpi, **kwargs), calls


def test_monitor_reports_the_last_completed_week():
    monitor, calls = monitor_with(price_panel(np.linspace(100, 200, 300)), cpi_series([0.02] * 24 + [0.06] * 12))
    for moment in (MONDAY - timedelta(days=2), MONDAY, MONDAY + timedelta(days=3)):  # Saturday, Monday, Thursday
        reading = monitor.read(moment)
        assert reading["available"] and reading["week_ending"] == "2026-10-09"
        assert reading["trend_up"] and not reading["stress"] and not reading["downturn"]
        assert reading["inflation"]["active"] and reading["distance_pct"] > 0
    assert len(calls) == 3  # one download per calendar day


def test_monitor_flags_a_downturn_and_never_raises():
    falling = price_panel(np.concatenate([np.linspace(100, 200, 250), np.linspace(198, 120, 50)]), vix=40, vix_3m=30)
    monitor, _ = monitor_with(falling, cpi_series([0.02] * 36))
    reading = monitor.read(MONDAY)
    assert reading["downturn"] and not reading["trend_up"] and not reading["inflation"]["active"]
    broken, calls = monitor_with(RuntimeError("yahoo down"), cpi_series([0.02] * 36))
    first = broken.read(MONDAY)
    assert not first["available"] and "refresh failed" in first["error"]
    broken.read(MONDAY + timedelta(minutes=5))
    assert len(calls) == 1  # retried after fifteen minutes, not every cycle


def test_monitor_refuses_stale_prices():
    old = price_panel(np.linspace(100, 200, 300))
    monitor, _ = monitor_with(old, cpi_series([0.02] * 36))
    reading = monitor.read(MONDAY + timedelta(days=30))
    assert not reading["available"] and "stale" in reading["error"]


# --- runtime ---------------------------------------------------------------

class Monitor:
    def __init__(self):
        self.reading = {"available": True, "error": None, "week_ending": "2026-10-09", "trend_up": True,
                        "stress": False, "downturn": False, "inflation": {"active": False, "yoy_pct": 2.0},
                        "news": {"topics": {"inflation": 3}, "headlines": []}}

    def read(self, now, headlines=()):
        if isinstance(self.reading, Exception):
            raise self.reading
        return dict(self.reading)


@pytest.fixture
def parts(tmp_path, clean_config, monkeypatch):
    clock = Clock()
    clock.value = MONDAY
    monkeypatch.setattr(execution, "_utc_now", lambda: clock.value)
    monkeypatch.setattr(helpers, "now", lambda: clock.value.isoformat())
    return tmp_path / "sleeve.sqlite", QuoteBroker(), News(), Monitor(), clock


def tactical_runtime(parts, *, leverage=2, short=False, allow_cap_change=False):
    path, broker, news, monitor, _ = parts
    settings = RuntimeSettings(strategy="tactical", tactical_leverage=leverage, tactical_short=short)
    executor = execution.RotationExecutor(path, broker, position_cap_pct=settings.position_cap,
                                          universe=settings.universe, allow_cap_change=allow_cap_change)

    def no_signals(*args):
        raise AssertionError("The tactical sleeve must not download rotation signals")

    return PaperRotationRuntime(executor, settings, path.parent / "signals", data_reader=no_signals,
                                news_provider=news, monitor=monitor)


def settle(runtime, clock, limit=12):
    result = None
    for _ in range(limit):
        result = runtime.cycle(execute=True, now=clock.value)
        if result["state"] == "complete":
            return result
    raise AssertionError(f"Did not settle: {result['state']} {result['error']}")


def test_rising_trend_buys_the_leveraged_fund_and_then_holds(parts):
    _, broker, _, _, clock = parts
    runtime = tactical_runtime(parts)
    result = settle(runtime, clock)
    assert [(order["side"], order["symbol"], order["qty"]) for order in broker.posts] == [("buy", "QLD", "99")]
    assert result["plan"]["decision_key"] == "tactical:2x:2026-W42"
    assert result["runtime"]["selection"]["regime"] == {"trend_up": True, "stress": False, "inflation": False}
    assert result["runtime"]["market"]["news"]["topics"]["inflation"] == 3
    for days in (1, 7, 14):  # the same regime in later weeks trades nothing
        clock.value = MONDAY + timedelta(days=days)
        assert runtime.cycle(execute=True, now=clock.value)["state"] == "complete"
    assert len(broker.posts) == 1


def test_broken_trend_moves_the_sleeve_to_treasury_bills(parts):
    _, broker, _, monitor, clock = parts
    runtime = tactical_runtime(parts)
    settle(runtime, clock)
    clock.value = MONDAY + timedelta(days=7)
    monitor.reading.update(trend_up=False, stress=True, downturn=True, week_ending="2026-10-16")
    result = settle(runtime, clock)
    assert [(order["side"], order["symbol"]) for order in broker.posts[1:]] == [("sell", "QLD"), ("buy", "SGOV")]
    assert set(result["holdings"]) == {"SGOV"} and result["plan"]["decision_key"] == "tactical:2x:2026-W43"
    assert result["strategy_cash"] >= 0


def test_inflation_splits_the_sleeve_with_gold_and_commodities(parts):
    _, broker, _, monitor, clock = parts
    monitor.reading["inflation"] = {"active": True, "yoy_pct": 4.1}
    result = settle(tactical_runtime(parts, leverage=3), clock)
    assert {order["symbol"]: order["qty"] for order in broker.posts} == {"TQQQ": "49", "GLD": "24", "DBC": "24"}
    assert result["plan"]["decision_key"] == "tactical:3x:2026-W42"


@pytest.mark.parametrize("short,expected", [(True, "PSQ"), (False, "SGOV")])
def test_shorting_is_opt_in_and_needs_stress(parts, short, expected):
    _, broker, _, monitor, clock = parts
    monitor.reading.update(trend_up=False, stress=True, downturn=True)
    settle(tactical_runtime(parts, short=short), clock)
    assert [order["symbol"] for order in broker.posts] == [expected]


@pytest.mark.parametrize("reading", [{"available": False, "error": "Market data is stale"}, RuntimeError("monitor crashed")])
def test_missing_signals_keep_the_current_holdings(parts, reading):
    _, broker, _, monitor, clock = parts
    runtime = tactical_runtime(parts)
    settle(runtime, clock)
    clock.value = MONDAY + timedelta(days=7)
    monitor.reading = reading
    result = runtime.cycle(execute=True, now=clock.value)
    assert result["state"] == "blocked" and "Market signals unavailable" in result["error"]
    assert len(broker.posts) == 1 and set(result["holdings"]) == {"QLD"}


def test_changing_leverage_is_a_deliberate_switch_on_the_same_book(parts):
    path, broker, _, _, clock = parts
    settle(tactical_runtime(parts), clock)
    profile = path.with_name(path.name + ".profile.json")
    triple = RuntimeSettings(strategy="tactical", tactical_leverage=3)
    assert strategy_switch_pending(profile, triple)
    assert not strategy_switch_pending(profile, RuntimeSettings(strategy="tactical"))
    clock.value = MONDAY + timedelta(days=1)
    result = settle(tactical_runtime(parts, leverage=3, allow_cap_change=True), clock)
    assert [(order["side"], order["symbol"]) for order in broker.posts[1:]] == [("sell", "QLD"), ("buy", "TQQQ")]
    assert set(result["holdings"]) == {"TQQQ"}


def test_dashboard_shows_the_market_monitor(parts):
    path, _, _, _, clock = parts
    settle(tactical_runtime(parts), clock)
    app = FastAPI()
    app.include_router(make_rotation_api(RotationDashboard(path, None)), prefix="/api")
    status = TestClient(app).get("/api/status").json()
    assert status["strategy"] == "tactical" and status["strategy_details"]["name"] == "Tactical 2x Nasdaq"
    assert status["market"]["trend_up"] is True and status["market"]["news"]["topics"]["inflation"] == 3
    assert status["strategy_details"]["runtime"]["selection"]["target_weights"] == {"QLD": 1.0}
