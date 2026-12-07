"""Paper runtime orchestration, with synthetic signals and an in-memory broker."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pandas as pd
import pytest

import paper_rotation
from paper_rotation import PaperRotationRuntime, RuntimeSettings
import src.rotation_execution as execution
from src.strategies import ROTATION_UNIVERSE
from tests.test_rotation_execution import FakeBroker
import tests.test_rotation_execution as helpers


class Clock:
    value = datetime(2026, 10, 12, 15, 0, tzinfo=timezone.utc)


def history():
    dates = pd.to_datetime(["2025-09-30", "2026-03-31", "2026-04-30", "2026-09-30", "2026-10-30"])
    frame = pd.DataFrame(100.0, index=dates, columns=ROTATION_UNIVERSE)
    frame.loc["2026-09-30", ["QQQ", "GLD", "IWM"]] = [160, 150, 140]
    frame.loc["2026-10-30"] = 90
    frame.loc["2026-10-30", ["SPY", "IEF", "DBC"]] = [160, 150, 140]
    return frame


class Reader:
    def __init__(self):
        self.frame = history()
        self.calls = []
        self.error = None

    def __call__(self, as_of, cache):
        self.calls.append((as_of, cache))
        if self.error:
            raise self.error
        return self.frame.copy()


class News:
    def __init__(self):
        self.context = {"available": True, "allow_buys": True, "state": "clear", "reason": "test news"}
        self.calls = []
        self.error = None

    def get_context(self, symbols, *, now):
        self.calls.append((symbols, now))
        if self.error:
            raise self.error
        return dict(self.context) if isinstance(self.context, dict) else self.context


class QuoteBroker(FakeBroker):
    def __init__(self):
        super().__init__()
        self.quote_calls = []
        self.quote_error = None

    def latest_quote(self, symbol):
        self.quote_calls.append(symbol)
        if self.quote_error:
            raise self.quote_error
        return super().latest_quote(symbol)


@pytest.fixture
def system(tmp_path, clean_config, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(execution, "_utc_now", lambda: clock.value)
    monkeypatch.setattr(helpers, "now", lambda: clock.value.isoformat())
    broker, reader, news = QuoteBroker(), Reader(), News()
    settings = RuntimeSettings()
    executor = execution.RotationExecutor(tmp_path / "rotation.sqlite", broker, position_cap_pct=settings.position_cap)
    runtime = PaperRotationRuntime(executor, settings, tmp_path / "signals", data_reader=reader, news_provider=news)
    return runtime, broker, reader, news, clock


def cycle(system, execute=True):
    runtime, _, _, _, clock = system
    return runtime.cycle(execute=execute, now=clock.value)


def complete_month(system):
    result = None
    for _ in range(12):
        result = cycle(system)
        if result["state"] == "complete":
            return result
    raise AssertionError(f"Synthetic rebalance did not complete: {result}")


def test_preview_never_submits_or_persists_order_plan(system):
    runtime, broker, _, _, _ = system
    result = cycle(system, execute=False)
    assert not broker.posts and result["plan"] is None
    assert result["runtime"]["selection"]["signal_date"] == "2026-09-30"
    assert result["runtime"]["selection"]["whole_share_plan"]["decision_key"] == "rotation:6m:top3:2026-10"
    assert runtime.profile_path.exists() and runtime.heartbeat.exists()
    assert runtime.executor.status(refresh=False)["orders"] == []


def test_full_top_three_profile_is_whole_share_cash_bounded(system):
    _, broker, _, _, _ = system
    result = complete_month(system)
    assert result["state"] == "complete"
    assert {order["symbol"] for order in broker.posts} == {"QQQ", "GLD", "IWM"}
    assert len(broker.posts) == 3
    assert all(order["qty"] == "33" for order in broker.posts)
    assert all(float(order["qty"]) * float(order["limit_price"]) <= 10000 / 3 for order in broker.posts)
    assert result["strategy_cash"] >= 0
    assert result["strategy_equity"] == pytest.approx(10000)


def test_same_month_never_rebuilds_completed_plan_or_trades_again(system):
    _, broker, reader, news, _ = system
    initial = complete_month(system)
    calls = len(reader.calls)
    reader.error = RuntimeError("The monthly signal should already be frozen")
    news.context.update(allow_buys=False, state="risk_pause")
    for _ in range(3):
        result = cycle(system)
        assert result["state"] == "complete" and result["plan"] == initial["plan"]
    assert len(reader.calls) == calls and len(broker.posts) == 3
    assert result["runtime"]["selection"]["target_weights"] == initial["runtime"]["selection"]["target_weights"]


def test_next_month_uses_new_completed_signal_and_sells_before_buys(system):
    _, broker, reader, _, clock = system
    complete_month(system)
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    result = complete_month(system)
    subsequent = broker.posts[3:]
    assert [order["side"] for order in subsequent] == ["sell"] * 3 + ["buy"] * 3
    assert {order["symbol"] for order in subsequent[3:]} == {"SPY", "IEF", "DBC"}
    assert result["plan"]["signal_date"] == "2026-10-30"
    assert len(reader.calls) == 2


def test_rollover_with_retained_holdings_reserves_costs_without_liquidating_them(system):
    _, broker, reader, _, clock = system
    complete_month(system)
    reader.frame.loc["2026-10-30"] = 90
    reader.frame.loc["2026-10-30", ["QQQ", "GLD", "SPY"]] = [160, 150, 140]
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    result = complete_month(system)
    rollover = broker.posts[3:]
    sells = [order for order in rollover if order["side"] == "sell"]
    buys = [order for order in rollover if order["side"] == "buy"]
    assert {order["symbol"] for order in sells} == {"QQQ", "GLD", "IWM"}
    assert all(int(order["qty"]) < 33 for order in sells if order["symbol"] in {"QQQ", "GLD"})
    assert {order["symbol"] for order in buys} == {"SPY"}
    assert {order["symbol"] for order in rollover[:len(sells)]} == {"QQQ", "GLD", "IWM"}
    assert result["strategy_cash"] > 0 and result["plan"]["allocation_capital"] < 10000
    assert set(result["holdings"]) == {"QQQ", "GLD", "SPY"}


def test_closed_market_publishes_selection_without_quotes_or_order_plan(system):
    _, broker, _, _, _ = system
    broker.is_open = False
    broker.quote_error = AssertionError("Closed market must not size new purchases")
    result = cycle(system)
    assert result["state"] == "waiting_market" and result["plan"] is None
    assert result["runtime"]["selection"]["ready"] is True
    assert not broker.quote_calls and not broker.posts


def test_unavailable_snapshot_does_not_read_signals_or_news(system):
    _, broker, reader, news, _ = system
    broker.available = False
    result = cycle(system)
    assert result["state"] == "blocked"
    assert not broker.posts and not reader.calls and not news.calls


def test_missing_month_end_data_blocks_without_turning_into_cash_exit(system):
    _, broker, reader, _, _ = system
    reader.frame = reader.frame.drop(pd.Timestamp("2026-09-30"))
    result = cycle(system)
    assert result["state"] == "blocked" and "history" in result["error"]
    assert not broker.posts


def test_data_feed_exception_cannot_submit_orders(system):
    _, broker, reader, _, _ = system
    reader.error = RuntimeError("Historical feed unavailable")
    with pytest.raises(RuntimeError, match="feed unavailable"):
        cycle(system)
    assert not broker.posts


def test_missing_quote_cannot_submit_partial_initial_allocation(system):
    _, broker, _, _, _ = system
    broker.quote_error = execution.ExecutionBlocked("No current quote")
    with pytest.raises(execution.ExecutionBlocked, match="current quote"):
        cycle(system)
    assert not broker.posts


@pytest.mark.parametrize("age", [1000, -60])
def test_stale_and_future_quotes_do_not_create_plan(system, age):
    _, broker, _, _, clock = system
    broker.quotes["QQQ"] = {"bid": 99.9, "ask": 100,
                             "timestamp": (clock.value - timedelta(seconds=age)).isoformat()}
    with pytest.raises(execution.ExecutionBlocked, match="No usable price for QQQ"):
        cycle(system)
    assert not broker.posts


def test_thin_iex_book_uses_last_trade_instead_of_stalling_the_month(system):
    """November 2026: DBC entered the ranking and its IEX quote never passed."""
    _, broker, _, _, clock = system
    complete_month(system)
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    broker.quotes["DBC"] = {"bid": 0, "ask": 0, "timestamp": (clock.value - timedelta(hours=3)).isoformat(),
                            "trade_price": 100.0, "trade_timestamp": (clock.value - timedelta(minutes=4)).isoformat()}
    result = complete_month(system)
    assert result["holdings"]["DBC"]["qty"] > 0
    assert result["runtime"]["selection"]["price_sources"]["DBC"] == "trade"


def test_stalled_month_is_replaced_at_rollover_when_no_order_is_live(system):
    _, broker, _, news, clock = system
    news.context["allow_buys"] = False
    assert cycle(system)["state"] == "waiting_news"
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    news.context["allow_buys"] = True
    result = complete_month(system)
    assert result["plan"]["decision_key"] == "rotation:6m:top3:2026-11"
    assert {order["symbol"] for order in broker.posts} == {"SPY", "IEF", "DBC"}


def test_blocked_prior_month_recovers_at_rollover(system):
    _, broker, _, _, clock = system
    broker.next_fill = (0, "rejected")
    cycle(system)
    assert cycle(system)["state"] == "blocked"
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    assert complete_month(system)["plan"]["decision_key"] == "rotation:6m:top3:2026-11"


def test_state_changes_are_journaled_across_quiet_cycles(system):
    runtime, broker, _, _, clock = system
    broker.quote_error = execution.ExecutionBlocked("No usable price for GLD: quote is empty or one-sided")
    with pytest.raises(execution.ExecutionBlocked):
        cycle(system)
    runtime._publish({"state": "blocked", "error": str(broker.quote_error)}, clock.value)
    broker.quote_error, broker.is_open = None, False
    clock.value += timedelta(hours=8)
    result = cycle(system)
    result = cycle(system)
    events = result["runtime"]["recent_events"]
    assert [event["state"] for event in events] == ["blocked", "waiting_market"]
    assert "GLD" in events[0]["error"]


def test_unfinished_prior_month_cannot_be_silently_replaced(system):
    _, broker, _, _, clock = system
    broker.next_fill = (0, "new")
    cycle(system)
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    result = cycle(system)
    assert result["state"] == "blocked" and "unfinished" in result["error"]
    assert len(broker.posts) == 1


def test_existing_profile_cannot_be_silently_retuned(system):
    runtime, broker, reader, news, clock = system
    cycle(system, execute=False)
    changed = PaperRotationRuntime(runtime.executor, replace(runtime.settings, months=12), runtime.signal_cache,
                                   data_reader=reader, news_provider=news)
    with pytest.raises(ValueError, match="profile changed"):
        changed.cycle(execute=True, now=clock.value)
    assert not broker.posts


def test_missing_news_provider_pauses_first_purchase(system):
    runtime, broker, _, _, _ = system
    runtime.news_provider = None
    result = cycle(system)
    assert result["state"] == "waiting_news" and not broker.posts
    assert result["runtime"]["news"]["available"] is False


@pytest.mark.parametrize("context", [None, {}, {"available": False, "allow_buys": True},
    {"available": True, "allow_buys": "true"}, {"available": True, "allow_buys": False}])
def test_malformed_unavailable_or_paused_news_fails_closed_for_buys(system, context):
    _, broker, _, news, _ = system
    news.context = context
    assert cycle(system)["state"] == "waiting_news"
    assert not broker.posts


def test_news_exception_pauses_buys_and_can_recover_without_signal_retuning(system):
    _, broker, reader, news, _ = system
    news.error = RuntimeError("News feed unavailable")
    first = cycle(system)
    assert first["state"] == "waiting_news" and not broker.posts
    key = first["plan"]["decision_key"]
    news.error = None
    done = complete_month(system)
    assert done["state"] == "complete" and done["plan"]["decision_key"] == key
    assert len(reader.calls) == 1


def test_news_failure_does_not_stop_new_month_planned_exits(system):
    _, broker, _, news, clock = system
    complete_month(system)
    clock.value = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    news.error = RuntimeError("World news unavailable")
    for _ in range(4):
        result = cycle(system)
    assert result["state"] == "waiting_news"
    assert [order["side"] for order in broker.posts[3:]] == ["sell"] * 3
    assert result["holdings"] == {}


def test_news_failure_still_recovers_unknown_submission(system):
    _, broker, _, news, _ = system
    broker.timeout_accept = True
    cycle(system)
    news.error = RuntimeError("News outage after accepted order")
    result = cycle(system)
    assert result["state"] == "waiting_news"
    assert result["holdings"]["GLD"]["qty"] == 33
    assert len(broker.posts) == 1


def test_price_jump_beyond_frozen_ceiling_replans_instead_of_stalling(system):
    _, broker, _, news, clock = system
    news.context["allow_buys"] = False
    cycle(system)
    news.context["allow_buys"] = True
    broker.quotes["GLD"] = {"bid": 109.9, "ask": 110, "timestamp": clock.value.isoformat()}
    result = complete_month(system)
    assert result["plan"]["decision_key"] == "rotation:6m:top3:2026-10:r2"
    gold = [order for order in broker.posts if order["symbol"] == "GLD"]
    assert len(gold) == 1 and gold[0]["qty"] == "30"
    assert float(gold[0]["qty"]) * float(gold[0]["limit_price"]) <= 10000 / 3
    assert result["strategy_cash"] >= 0 and len(broker.posts) == 3


def test_all_cash_signal_can_complete_during_news_pause(system):
    _, broker, reader, news, _ = system
    reader.frame.loc["2026-09-30"] = 100
    news.context["allow_buys"] = False
    result = cycle(system)
    assert result["state"] == "complete" and not broker.posts
    assert not result["runtime"]["selection"]["target_weights"]


def test_all_cash_month_sells_holdings_despite_thin_quote_and_news_outage(system):
    """December 2026: every ETF had a negative six-month return, so the sleeve
    goes to cash. The first holding's IEX book was unusable and the news feed
    was down. Neither may keep the sells from going through."""
    _, broker, reader, news, clock = system
    held = set(complete_month(system)["holdings"])
    assert len(held) == 3
    reader.frame.loc[pd.Timestamp("2026-05-29")] = 100.0
    reader.frame.loc[pd.Timestamp("2026-11-30")] = 90.0
    reader.frame = reader.frame.sort_index()
    news.context = {"available": False, "allow_buys": False, "state": "unavailable",
                    "reason": "Required news source unavailable, stale or incomplete; new buys paused"}
    clock.value = datetime(2026, 12, 7, 15, 49, tzinfo=timezone.utc)
    thin = sorted(held)[0]
    broker.quotes[thin] = {"bid": 90.0, "ask": 99.0, "timestamp": (clock.value - timedelta(minutes=40)).isoformat(),
                           "trade_price": 95.0, "trade_timestamp": (clock.value - timedelta(minutes=3)).isoformat()}
    posted = len(broker.posts)
    result = complete_month(system)
    assert result["plan"]["decision_key"] == "rotation:6m:top3:2026-12"
    assert not result["runtime"]["selection"]["target_weights"]
    assert result["runtime"]["selection"]["price_sources"][thin] == "trade"
    assert not result["holdings"]
    assert {(order["symbol"], order["side"]) for order in broker.posts[posted:]} == {(s, "sell") for s in held}


def test_slow_feeds_do_not_make_fresh_quotes_look_future_dated(system):
    """December 2026: the first cycle after a restart spent seconds on news and
    the market monitor, then judged a brand-new SPY quote against the cycle's
    start time ("quote is -11s old") and blocked."""
    runtime, broker, _, _, clock = system
    started = clock.value
    clock.value = started + timedelta(seconds=30)  # quotes arrive stamped at this time
    result = runtime.cycle(execute=True, now=started)
    assert result["state"] == "pending" and broker.posts


def test_heartbeat_contains_current_news_and_frozen_selection(system):
    runtime, _, _, news, _ = system
    cycle(system)
    news.context.update(state="risk_pause", allow_buys=False)
    result = cycle(system)
    saved = json.loads(runtime.heartbeat.read_text(encoding="utf-8"))
    assert saved == result["runtime"]
    assert saved["news"]["state"] == "risk_pause"
    assert saved["selection"]["signal_date"] == "2026-09-30"


def test_naive_clock_is_rejected_before_order_work(system):
    runtime, broker, _, _, _ = system
    with pytest.raises(ValueError, match="timezone"):
        runtime.cycle(execute=True, now=datetime(2026, 10, 12, 15))
    assert not broker.posts


@pytest.mark.parametrize("months,top_n", [(6, 1), (6, 3), (12, 1), (12, 3)])
def test_all_four_researched_profiles_can_build_a_plan(system, months, top_n):
    runtime, broker, _, _, _ = system
    runtime.settings = RuntimeSettings(months=months, top_n=top_n)
    result = cycle(system, execute=False)
    proposed = result["runtime"]["selection"]["whole_share_plan"]
    assert proposed["decision_key"] == f"rotation:{months}m:top{top_n}:2026-10"
    assert len([qty for qty in proposed["target_quantities"].values() if qty]) == top_n
    assert not broker.posts


@pytest.mark.parametrize("kwargs", [{"months": 3}, {"top_n": 2}, {"capital": -1},
    {"capital": float("nan")}, {"position_cap": 1.1}, {"price_buffer": 0}])
def test_unsupported_profile_values_rejected(kwargs):
    with pytest.raises(ValueError):
        RuntimeSettings(**kwargs)
