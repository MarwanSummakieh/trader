"""Fixed-weight income sleeve: planning, strategy switch and credited distributions."""
from datetime import date, datetime, timedelta, timezone
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from paper_rotation import PaperRotationRuntime, RuntimeSettings, strategy_switch_pending
import src.rotation_execution as execution
from src.distributions import read_distributions, trailing_rates
from src.rotation_dashboard import RotationDashboard, make_rotation_api, read_book
from src.strategies import INCOME_PROFILES, INCOME_UNIVERSE, income_target_weights
import tests.test_rotation_execution as helpers
from tests.test_paper_rotation import Clock, News, QuoteBroker, Reader


class Payments:
    def __init__(self):
        self.history = {symbol: [] for symbol in INCOME_UNIVERSE}
        self.calls = []
        self.error = None

    def __call__(self, symbols, *, today):
        self.calls.append((tuple(symbols), today))
        if self.error:
            raise self.error
        return {symbol: list(self.history.get(symbol, [])) for symbol in symbols}


@pytest.fixture
def parts(tmp_path, clean_config, monkeypatch):
    clock = Clock()
    clock.value = datetime(2026, 10, 12, 15, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(execution, "_utc_now", lambda: clock.value)
    monkeypatch.setattr(helpers, "now", lambda: clock.value.isoformat())
    return tmp_path / "sleeve.sqlite", QuoteBroker(), News(), Payments(), clock


def income_runtime(parts, *, profile="steady", withholding=0.0, allow_cap_change=False):
    path, broker, news, payments, _ = parts
    settings = RuntimeSettings(strategy="income", income_profile=profile)
    executor = execution.RotationExecutor(path, broker, position_cap_pct=settings.position_cap,
                                          universe=settings.universe, allow_cap_change=allow_cap_change)

    def no_signals(*args):
        raise AssertionError("An income sleeve must not download momentum signals")

    return PaperRotationRuntime(executor, settings, path.parent / "signals", data_reader=no_signals,
                                news_provider=news, distribution_reader=payments, withholding_pct=withholding)


def run(runtime, clock, limit=14):
    result = None
    for _ in range(limit):
        result = runtime.cycle(execute=True, now=clock.value)
        if result["state"] == "complete":
            return result
    raise AssertionError(f"Rebalance did not complete: {result['state']} {result['error']}")


@pytest.mark.parametrize("profile", sorted(INCOME_PROFILES))
def test_profiles_are_fully_allocated_within_the_income_universe(profile):
    weights = income_target_weights(profile)
    assert sum(weights.values()) == pytest.approx(1.0) and set(weights) <= set(INCOME_UNIVERSE)


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="Unknown income profile"):
        RuntimeSettings(strategy="income", income_profile="moonshot")
    with pytest.raises(ValueError, match="Unknown sleeve strategy"):
        RuntimeSettings(strategy="day_trading")


def test_income_plan_buys_fixed_weights_in_whole_shares_without_borrowing(parts):
    _, broker, _, _, clock = parts
    result = run(income_runtime(parts), clock)
    bought = {order["symbol"]: int(order["qty"]) for order in broker.posts}
    assert bought == {"SGOV": 49, "JPST": 19, "JEPI": 14, "SCHD": 14}
    assert all(order["side"] == "buy" and order["time_in_force"] == "ioc" for order in broker.posts)
    assert result["plan"]["decision_key"] == "income:steady:2026-10"
    assert 0 <= result["strategy_cash"] < 500 and result["strategy_equity"] == pytest.approx(10000)


def test_completed_month_is_not_traded_again(parts):
    _, broker, _, _, clock = parts
    runtime = income_runtime(parts)
    run(runtime, clock)
    clock.value += timedelta(days=3)
    for _ in range(3):
        assert runtime.cycle(execute=True, now=clock.value)["state"] == "complete"
    assert len(broker.posts) == 4


def test_switching_from_rotation_sells_old_holdings_into_the_income_allocation(parts):
    path, broker, news, _, clock = parts
    rotation = RuntimeSettings()
    executor = execution.RotationExecutor(path, broker, position_cap_pct=rotation.position_cap)
    run(PaperRotationRuntime(executor, rotation, path.parent / "signals", data_reader=Reader(), news_provider=news), clock)
    assert set(executor.status()["holdings"]) == {"QQQ", "GLD", "IWM"}

    income = RuntimeSettings(strategy="income")
    profile_path = path.with_name(path.name + ".profile.json")
    assert strategy_switch_pending(profile_path, income) and not strategy_switch_pending(profile_path, rotation)
    with pytest.raises(ValueError, match="position_cap_pct cannot be changed"):
        execution.RotationExecutor(path, broker, position_cap_pct=income.position_cap, universe=income.universe)
    clock.value += timedelta(days=1)
    result = run(income_runtime(parts, allow_cap_change=True), clock)
    switch = broker.posts[3:]
    assert [order["side"] for order in switch[:3]] == ["sell"] * 3
    assert {order["symbol"] for order in switch[3:]} == set(INCOME_UNIVERSE)
    assert set(result["holdings"]) == set(INCOME_UNIVERSE) and result["strategy_cash"] >= 0
    assert json.loads(profile_path.read_text(encoding="utf-8"))["strategy"] == "income"
    assert len(list(path.parent.glob("*.profile.json.*.bak"))) == 1


def test_distributions_are_credited_once_for_shares_held_before_the_ex_date(parts):
    _, _, _, payments, clock = parts
    runtime = income_runtime(parts, withholding=0.15)
    run(runtime, clock)
    payments.history["SGOV"] = [(date(2026, 10, 1), 0.31),   # before the sleeve owned it
                                (date(2026, 10, 12), 0.50),  # bought on the ex-date: not entitled
                                (date(2026, 11, 2), 0.30)]
    payments.history["JEPI"] = [(date(2026, 11, 3), 0.40), (date(2026, 12, 1), 0.40)]  # December is in the future
    clock.value = datetime(2026, 11, 4, 15, tzinfo=timezone.utc)
    before = runtime.executor.status(refresh=False)["strategy_cash"]
    result = runtime.cycle(execute=False, now=clock.value)
    gross = 49 * 0.30 + 14 * 0.40
    assert result["distributions"]["count"] == 2
    assert result["distributions"]["gross"] == pytest.approx(gross)
    assert result["distributions"]["net"] == pytest.approx(gross * 0.85)
    assert result["strategy_cash"] == pytest.approx(before + gross * 0.85)
    clock.value += timedelta(days=1)
    again = runtime.cycle(execute=False, now=clock.value)
    assert again["distributions"]["count"] == 2 and len(payments.calls) >= 3
    income = again["runtime"]["income"]
    assert income["received_net"] == pytest.approx(gross * 0.85)
    assert income["projected_annual"] == pytest.approx(49 * 1.11 + 14 * 0.40)
    assert "simulated" in income["source"]


def test_distribution_feed_failure_never_blocks_the_rebalance(parts):
    _, broker, _, payments, clock = parts
    payments.error = RuntimeError("dividend feed down")
    runtime = income_runtime(parts)
    result = run(runtime, clock)
    assert len(broker.posts) == 4 and len(payments.calls) == 1  # retried hourly, not every cycle
    assert "unavailable" in result["runtime"]["income"]["error"]


def test_dashboard_reports_income_strategy_cash_and_payments(parts):
    path, broker, _, payments, clock = parts
    runtime = income_runtime(parts)
    run(runtime, clock)
    payments.history["SGOV"] = [(date(2026, 11, 2), 0.30)]
    clock.value = datetime(2026, 11, 4, 15, tzinfo=timezone.utc)
    runtime.cycle(execute=False, now=clock.value)
    book = read_book(path)
    assert book["available"] and book["income"] == pytest.approx(14.70)
    assert book["cash"] == pytest.approx(runtime.executor.status(refresh=False)["strategy_cash"])
    app = FastAPI()
    app.include_router(make_rotation_api(RotationDashboard(path, None)), prefix="/api")
    status = TestClient(app).get("/api/status").json()
    assert status["strategy"] == "income" and status["sleeve"] is True
    assert status["strategy_details"]["name"] == "Income ETFs (steady)"
    assert status["strategy_income"]["received_net"] == pytest.approx(14.70)
    assert status["strategy_income"]["payments"] == 1
    assert status["capital"] == pytest.approx(10014.70)


def test_distribution_reader_keeps_recent_positive_payments():
    import pandas as pd

    class Ticker:
        def __init__(self, symbol):
            index = pd.DatetimeIndex(["2025-01-02", "2026-09-01", "2026-10-01", "2026-11-02"], tz="America/New_York")
            self.dividends = pd.Series([0.2, 0.3, 0.0, 0.31], index=index)

    history = read_distributions(["SGOV"], today=date(2026, 11, 15), ticker_factory=Ticker)
    assert history == {"SGOV": [(date(2026, 9, 1), 0.3), (date(2026, 11, 2), 0.31)]}
    rates = trailing_rates(history, today=date(2026, 11, 15))
    assert rates["SGOV"]["per_share_12m"] == pytest.approx(0.61) and rates["SGOV"]["payments_12m"] == 2
    assert rates["SGOV"]["last_ex_date"] == "2026-11-02"
