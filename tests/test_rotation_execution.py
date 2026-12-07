"""Broker-free tests of durable paper order ownership and cash constraints."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from src.rotation_execution import (
    ExecutionBlocked, PAPER_URL, PaperAlpacaREST, RebalancePlan, RotationExecutor,
)


def now():
    return datetime.now(timezone.utc).isoformat()


class FakeBroker:
    mode = "paper"
    base_url = PAPER_URL

    def __init__(self):
        self.account = {"id": "paper-test", "status": "ACTIVE", "cash": "100000",
                        "equity": "100000", "buying_power": "400000", "trading_blocked": False,
                        "account_blocked": False, "trade_suspended_by_user": False}
        self.positions = {}
        self.orders = {}
        self.posts = []
        self.reads = []
        self.is_open = True
        self.available = True
        self.quotes = {}
        self.next_fill = None
        self.timeout_accept = False
        self.timeout_absent = False
        self.before_post = None

    def snapshot(self):
        return {"mode": "paper", "available": self.available, "account": deepcopy(self.account),
                "positions": deepcopy(list(self.positions.values())),
                "orders": deepcopy([o for o in self.orders.values() if o["status"] not in {"filled", "canceled", "expired", "rejected"}]),
                "clock": {"is_open": self.is_open, "timestamp": now()}}

    def latest_quote(self, symbol):
        return deepcopy(self.quotes.get(symbol, {"symbol": symbol, "bid": 99.9, "ask": 100, "timestamp": now()}))

    def request(self, method, path, *, json=None, params=None):
        if method == "GET":
            assert path == "/v2/orders:by_client_order_id"
            client_id = params["client_order_id"]
            self.reads.append(client_id)
            return (200, deepcopy(self.orders[client_id])) if client_id in self.orders else (404, None)
        assert method == "POST" and path == "/v2/orders"
        if self.before_post:
            self.before_post(json)
        self.posts.append(deepcopy(json))
        if self.timeout_absent:
            return 0, None
        quantity = int(json["qty"])
        filled, status = self.next_fill or (quantity, "filled")
        self.next_fill = None
        order = {"id": f"id-{len(self.posts)}", "client_order_id": json["client_order_id"],
                 "symbol": json["symbol"], "qty": json["qty"], "side": json["side"],
                 "status": status, "filled_qty": str(filled),
                 "filled_avg_price": json["limit_price"] if filled else None}
        self.orders[json["client_order_id"]] = order
        self.apply_fill(order, filled)
        if self.timeout_accept:
            self.timeout_accept = False
            return 0, None
        return 200, deepcopy(order)

    def apply_fill(self, order, amount):
        if not amount:
            return
        symbol, price = order["symbol"], float(order["filled_avg_price"])
        previous = self.positions.get(symbol)
        old_qty = float(previous["qty"]) if previous else 0
        old_avg = float(previous["avg_entry_price"]) if previous else 0
        if order["side"] == "buy":
            qty = old_qty + amount
            avg = (old_qty * old_avg + amount * price) / qty
            self.account["cash"] = str(float(self.account["cash"]) - amount * price)
        else:
            qty, avg = old_qty - amount, old_avg
            self.account["cash"] = str(float(self.account["cash"]) + amount * price)
        if qty:
            self.positions[symbol] = {"symbol": symbol, "side": "long", "qty": str(qty),
                                      "avg_entry_price": str(avg), "current_price": str(price)}
        else:
            self.positions.pop(symbol, None)


@pytest.fixture
def setup(tmp_path, clean_config):
    broker = FakeBroker()
    executor = RotationExecutor(tmp_path / "rotation.sqlite", broker)
    return broker, executor


def plan(key="2026-10", targets=None, prices=None, capital=10000):
    targets = {"QQQ": 10} if targets is None else targets
    prices = {symbol: 101 for symbol, qty in targets.items() if qty} if prices is None else prices
    return RebalancePlan(key, "2026-09-30", targets, prices, capital)


@pytest.mark.parametrize("url", ["https://api.alpaca.markets", "http://paper-api.alpaca.markets",
    "https://paper-api.alpaca.markets.evil.test", "https://paper-api.alpaca.markets:443",
    "https://user@paper-api.alpaca.markets", "https://paper-api.alpaca.markets/v2",
    "https://paper-api.alpaca.markets?x=1", "https://paper-api.alpaca.markets#x"])
def test_exact_paper_endpoint_required(url):
    with pytest.raises(ValueError, match="exact official"):
        PaperAlpacaREST("key", "secret", url)


def test_paper_endpoint_rechecked_after_construction(setup):
    broker, executor = setup
    broker.base_url = "https://api.alpaca.markets"
    with pytest.raises(ValueError):
        executor.step(plan())
    assert not broker.posts


def test_prepare_is_read_only_at_broker_and_plan_is_immutable(setup):
    broker, executor = setup
    result = executor.prepare(plan())
    assert result["state"] == "ready" and result["strategy_cash"] == 10000
    assert not broker.posts
    assert executor.prepare(plan())["state"] == "ready"
    changed = executor.prepare(plan(targets={"QQQ": 9}))
    assert changed["state"] == "blocked" and "immutable" in changed["error"]
    assert not broker.posts


def test_plan_copies_input_maps():
    quantities, prices = {"QQQ": 10}, {"QQQ": 101.0}
    result = plan(targets=quantities, prices=prices)
    quantities["QQQ"], prices["QQQ"] = 200, 500
    assert result.target_quantities["QQQ"] == 10
    assert result.reference_prices["QQQ"] == 101
    with pytest.raises(TypeError):
        result.target_quantities["QQQ"] = 20


@pytest.mark.parametrize("targets,prices", [({"QQQ": -1}, {}), ({"QQQ": 1.5}, {"QQQ": 100}),
    ({"QQQ": True}, {"QQQ": 100}), ({"QQQ": 1}, {"QQQ": float("nan")}),
    ({"AAPL": 1}, {"AAPL": 100}), ({"QQQ": 1}, {})])
def test_invalid_plan(targets, prices):
    with pytest.raises((ValueError, TypeError)):
        plan(targets=targets, prices=prices)


def test_intent_is_committed_before_post_and_buy_is_bounded_ioc(setup):
    broker, executor = setup
    def inspect_intent(payload):
        with sqlite3.connect(executor.db_path) as db:
            row = db.execute("SELECT status, qty FROM orders WHERE client_order_id=?", (payload["client_order_id"],)).fetchone()
        assert row == ("intent", 10)
    broker.before_post = inspect_intent
    result = executor.step(plan())
    assert result["state"] == "pending" and result["snapshot"] is None
    order = broker.posts[0]
    assert order["type"] == "limit" and order["time_in_force"] == "ioc"
    assert order["extended_hours"] is False and float(order["limit_price"]) <= 101
    done = executor.step()
    assert done["state"] == "complete" and done["holdings"]["QQQ"]["qty"] == 10
    assert done["strategy_cash"] == pytest.approx(10000 - 10 * float(order["limit_price"]))
    assert len(broker.posts) == 1


def test_timeout_with_accepted_order_is_resolved_without_reposting(setup):
    broker, executor = setup
    broker.timeout_accept = True
    executor.step(plan())
    assert executor.status(refresh=False)["orders"][0]["status"] == "intent"
    recovered = executor.step()
    assert recovered["state"] == "complete"
    assert len(broker.posts) == 1 and len(broker.reads) == 1


def test_timeout_without_visible_order_never_reposts_even_after_restart(setup):
    broker, executor = setup
    broker.timeout_absent = True
    executor.step(plan())
    restarted = RotationExecutor(executor.db_path, broker)
    for _ in range(3):
        result = restarted.step()
        assert result["state"] == "blocked" and "no duplicate" in result["error"]
    assert len(broker.posts) == 1


def test_crash_after_intent_before_post_never_reposts(setup):
    broker, executor = setup
    def crash(_):
        raise RuntimeError("simulated process crash")
    broker.before_post = crash
    with pytest.raises(RuntimeError, match="process crash"):
        executor.step(plan())
    broker.before_post = None
    restarted = RotationExecutor(executor.db_path, broker)
    assert restarted.step()["state"] == "blocked"
    assert not broker.posts


def test_confirmed_partial_ioc_retries_only_remaining_qty(setup):
    broker, executor = setup
    broker.next_fill = (4, "canceled")
    executor.step(plan())
    assert executor.status(refresh=False)["holdings"]["QQQ"]["qty"] == 4
    executor.step()
    assert [p["qty"] for p in broker.posts] == ["10", "6"]
    assert broker.posts[0]["client_order_id"] != broker.posts[1]["client_order_id"]
    assert executor.step()["state"] == "complete"
    assert executor.status(refresh=False)["holdings"]["QQQ"]["qty"] == 10


def test_nonterminal_partial_fill_waits_for_terminal_confirmation(setup):
    broker, executor = setup
    broker.next_fill = (4, "partially_filled")
    executor.step(plan())
    assert executor.step()["state"] == "pending"
    assert len(broker.posts) == 1
    list(broker.orders.values())[0]["status"] = "canceled"
    executor.step()
    assert [p["qty"] for p in broker.posts] == ["10", "6"]


def test_restart_reproves_historical_ownership(setup):
    broker, executor = setup
    executor.step(plan())
    executor.step()
    restarted = RotationExecutor(executor.db_path, broker)
    assert restarted.status()["state"] == "complete"
    assert broker.reads
    list(broker.orders.values())[0]["symbol"] = "SPY"
    another = RotationExecutor(executor.db_path, broker)
    result = another.status()
    assert result["state"] == "blocked" and "identity" in result["error"]


def test_missing_owned_shares_blocks_new_entries(setup):
    broker, executor = setup
    executor.step(plan())
    executor.step()
    broker.positions.clear()
    assert executor.step(plan("2026-11", {"IWM": 5}))["state"] == "blocked"
    assert len(broker.posts) == 1


@pytest.mark.parametrize("field,value", [("qty", "11"), ("avg_entry_price", "90"), ("side", "short")])
def test_modified_owned_position_blocks(setup, field, value):
    broker, executor = setup
    executor.step(plan())
    executor.step()
    broker.positions["QQQ"][field] = value
    assert executor.step()["state"] == "blocked"
    assert len(broker.posts) == 1


def test_external_universe_position_never_adopted_or_sold(setup):
    broker, executor = setup
    broker.positions["QQQ"] = {"symbol": "QQQ", "side": "long", "qty": "3", "avg_entry_price": "80", "current_price": "100"}
    result = executor.step(plan(targets={}))
    assert result["state"] == "blocked" and "Unmanaged broker quantity" in result["error"]
    assert not broker.posts


def test_external_unrelated_position_is_not_touched(setup):
    broker, executor = setup
    broker.positions["MSFT"] = {"symbol": "MSFT", "side": "long", "qty": "3", "avg_entry_price": "80", "current_price": "100"}
    executor.step(plan())
    assert {order["symbol"] for order in broker.posts} == {"QQQ"}
    assert broker.positions["MSFT"]["qty"] == "3"


def test_external_gross_holdings_consume_unlevered_account_budget(setup):
    broker, executor = setup
    broker.positions["MSFT"] = {"symbol": "MSFT", "side": "long", "qty": "999", "avg_entry_price": "80", "current_price": "100"}
    result = executor.step(plan())
    assert result["state"] == "blocked" and "sleeve cash" in result["error"]
    assert not broker.posts and broker.positions["MSFT"]["qty"] == "999"


def test_external_short_proceeds_cannot_finance_leverage(setup):
    broker, executor = setup
    broker.positions["MSFT"] = {"symbol": "MSFT", "side": "short", "qty": "-999", "avg_entry_price": "80", "current_price": "100"}
    assert executor.step(plan())["state"] == "blocked"
    assert not broker.posts


def test_news_pause_stops_only_new_buys(setup):
    broker, executor = setup
    result = executor.step(plan(), allow_buys=False)
    assert result["state"] == "waiting_news" and not broker.posts
    executor.step(allow_buys=True)
    assert len(broker.posts) == 1
    assert executor.step(allow_buys=False)["state"] == "complete"
    executor.step(plan("2026-11", {"IWM": 5}), allow_buys=False)
    assert broker.posts[-1]["side"] == "sell" and len(broker.posts) == 2
    result = executor.step(allow_buys=False)
    assert result["state"] == "waiting_news" and len(broker.posts) == 2


def test_news_pause_still_recovers_uncertain_fills(setup):
    broker, executor = setup
    broker.timeout_accept = True
    executor.step(plan())
    result = executor.step(allow_buys=False)
    assert result["state"] == "complete" and result["holdings"]["QQQ"]["qty"] == 10
    assert len(broker.posts) == 1


def test_any_unmanaged_open_order_blocks_cash_authorization(setup):
    broker, executor = setup
    broker.orders["foreign"] = {"client_order_id": "foreign", "symbol": "MSFT", "status": "new"}
    result = executor.step(plan())
    assert result["state"] == "blocked" and "Unmanaged open" in result["error"]
    assert not broker.posts


def test_sells_confirmed_before_buys(setup):
    broker, executor = setup
    executor.step(plan())
    executor.step()
    broker.next_fill = (0, "new")
    executor.step(plan("2026-11", {"IWM": 5}))
    assert broker.posts[-1]["side"] == "sell" and broker.posts[-1]["symbol"] == "QQQ"
    assert executor.step()["state"] == "pending"
    assert len(broker.posts) == 2
    order = list(broker.orders.values())[-1]
    order.update(filled_qty="10", filled_avg_price=broker.posts[-1]["limit_price"], status="filled")
    broker.apply_fill(order, 10)
    executor.step()
    assert broker.posts[-1]["side"] == "buy" and broker.posts[-1]["symbol"] == "IWM"
    assert executor.step()["state"] == "complete"


def test_sleeve_cash_cannot_borrow_large_account_buying_power(setup):
    broker, executor = setup
    result = executor.prepare(plan(targets={"QQQ": 140}, capital=100000))
    assert result["state"] == "blocked" and "sleeve equity" in result["error"]
    assert not broker.posts


def test_account_cash_not_margin_buying_power_limits_purchase(setup):
    broker, executor = setup
    broker.account["cash"] = "100"
    result = executor.step(plan())
    assert result["state"] == "blocked" and "sleeve cash" in result["error"]
    assert not broker.posts


def test_position_cap_preserved_and_explicit_profile_supported(setup, tmp_path):
    broker, executor = setup
    assert executor.prepare(plan(targets={"QQQ": 20}))["state"] == "blocked"
    other = RotationExecutor(tmp_path / "larger.sqlite", broker, position_cap_pct=1 / 3)
    assert other.prepare(plan(targets={"QQQ": 30}))["state"] == "ready"
    with pytest.raises(ValueError, match="cannot be changed"):
        RotationExecutor(other.db_path, broker, position_cap_pct=.15)


def test_plan_allocation_sum_never_exceeds_capital(setup):
    broker, executor = setup
    executor.position_cap_pct = 1
    result = executor.prepare(plan(targets={"QQQ": 60, "SPY": 60}))
    assert result["state"] == "blocked" and "unlevered" in result["error"]


def test_purchase_price_never_increases_above_immutable_reference(setup):
    broker, executor = setup
    broker.quotes["QQQ"] = {"bid": 109.9, "ask": 110, "timestamp": now()}
    result = executor.step(plan(prices={"QQQ": 101}))
    assert result["state"] == "waiting_price" and "ceiling" in result["error"]
    assert not broker.posts
    broker.quotes["QQQ"] = {"bid": 100.8, "ask": 100.9, "timestamp": now()}
    executor.step()
    assert float(broker.posts[0]["limit_price"]) == 101


@pytest.mark.parametrize("quote", [
    {"bid": 99, "ask": 100, "timestamp": (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()},
    {"bid": 99, "ask": 100, "timestamp": (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat()},
    {"bid": 100, "ask": 99, "timestamp": now()},
    {"bid": 90, "ask": 100, "timestamp": now()},
    {"bid": 99, "ask": float("nan"), "timestamp": now()},
])
def test_invalid_quotes_never_authorize_purchase(setup, quote):
    broker, executor = setup
    broker.quotes["QQQ"] = quote
    assert executor.step(plan())["state"] == "blocked"
    assert not broker.posts


def test_closed_exchange_waits_without_posting(setup):
    broker, executor = setup
    broker.is_open = False
    assert executor.step(plan())["state"] == "waiting_market"
    assert not broker.posts


def test_unavailable_snapshot_blocks_without_ledger_adoption(setup):
    broker, executor = setup
    broker.available = False
    assert executor.step(plan())["state"] == "blocked"
    assert not broker.posts


def test_account_binding_persists_across_restart(setup):
    broker, executor = setup
    executor.prepare(plan())
    broker.account["id"] = "another-paper-account"
    restarted = RotationExecutor(executor.db_path, broker)
    result = restarted.step()
    assert result["state"] == "blocked" and "different paper account" in result["error"]
    assert not broker.posts


def test_os_lock_prevents_overlapping_process_operations(setup):
    broker, executor = setup
    with executor._locked():
        with pytest.raises(ExecutionBlocked, match="Another rotation executor"):
            executor.step(plan())
    assert not broker.posts


def test_terminal_fill_accounting_idempotent_on_repeated_restarts(setup):
    broker, executor = setup
    executor.step(plan())
    expected = executor.status(refresh=False)
    for _ in range(3):
        result = RotationExecutor(executor.db_path, broker).status()
        assert result["strategy_cash"] == pytest.approx(expected["strategy_cash"])
        assert result["holdings"] == expected["holdings"]


def test_rejected_order_requires_review_instead_of_repeated_post(setup):
    broker, executor = setup
    broker.next_fill = (0, "rejected")
    executor.step(plan())
    assert executor.step()["state"] == "blocked"
    assert len(broker.posts) == 1


def test_regulatory_sell_fees_are_deducted_once(setup, monkeypatch):
    import config
    broker, executor = setup
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", .0001)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_PER_SHARE", .001)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_CAP", 100)
    # New books freeze their estimated rates; later configuration changes do
    # not rewrite historical cash accounting after a restart.
    executor = RotationExecutor(executor.db_path.parent / "fee-book.sqlite", broker)
    executor.step(plan())
    executor.step()
    executor.step(plan("2026-11", {}))
    done = executor.step()
    orders = done["orders"]
    sell = orders[-1]
    assert sell["fee"] == pytest.approx(sell["filled_notional"] * .0001 + sell["filled_qty"] * .001)
    assert done["strategy_cash"] == pytest.approx(10000 - orders[0]["filled_notional"] + sell["filled_notional"] - sell["fee"])
    assert executor.step()["strategy_cash"] == done["strategy_cash"]
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", .5)
    restarted = RotationExecutor(executor.db_path, broker)
    assert restarted.status()["strategy_cash"] == done["strategy_cash"]
    assert restarted.estimate_sell_fee(100, 10) == pytest.approx(.11)


@pytest.mark.parametrize("price,qty", [(float("nan"), 1), (1, float("inf")), (-1, 1), (1, -1)])
def test_sell_fee_estimate_rejects_invalid_budget_inputs(setup, price, qty):
    _, executor = setup
    with pytest.raises(ValueError):
        executor.estimate_sell_fee(price, qty)


def test_adapter_does_not_follow_redirect_or_log_credentials():
    class Session:
        headers = {}
        def request(self, method, url, **kwargs):
            self.observed = method, url, kwargs
            class Response:
                status_code = 302
                def json(self):
                    return {"message": "redirect"}
            return Response()
    session = Session()
    broker = PaperAlpacaREST("secret-key", "secret-value", session=session)
    code, _ = broker.request("GET", "/v2/account")
    assert code == 302
    assert session.observed[1] == PAPER_URL + "/v2/account"
    assert session.observed[2]["allow_redirects"] is False


def test_unfilled_ioc_attempts_are_throttled_then_resume(setup, monkeypatch):
    import src.rotation_execution as execution
    broker, executor = setup
    clock = [datetime.now(timezone.utc)]
    monkeypatch.setattr(execution, "_utc_now", lambda: clock[0])
    monkeypatch.setattr("tests.test_rotation_execution.now", lambda: clock[0].isoformat())
    broker.next_fill = (0, "canceled")
    result = executor.step(plan())
    for _ in range(25):
        broker.next_fill = (0, "canceled")
        result = executor.step()
    assert result["state"] == "waiting_retry" and len(broker.posts) == 20
    clock[0] += timedelta(hours=21)
    broker.next_fill = None
    executor.step()
    assert len(broker.posts) == 21 and executor.step()["state"] == "complete"


def test_rejection_pauses_one_session_instead_of_forever(setup, monkeypatch):
    import src.rotation_execution as execution
    broker, executor = setup
    clock = [datetime.now(timezone.utc)]
    monkeypatch.setattr(execution, "_utc_now", lambda: clock[0])
    monkeypatch.setattr("tests.test_rotation_execution.now", lambda: clock[0].isoformat())
    broker.next_fill = (0, "rejected")
    executor.step(plan())
    assert executor.step()["state"] == "blocked" and len(broker.posts) == 1
    clock[0] += timedelta(hours=21)
    executor.step()
    assert len(broker.posts) == 2 and executor.step()["state"] == "complete"


def test_unfinished_plan_is_superseded_only_when_no_order_is_live(setup):
    broker, executor = setup
    broker.next_fill = (0, "new")
    executor.step(plan("2026-10"))
    blocked = executor.step(plan("2026-11", targets={"SPY": 5}))
    assert blocked["state"] == "blocked" and "unresolved order" in blocked["error"]
    broker.orders[broker.posts[0]["client_order_id"]]["status"] = "canceled"
    executor.step(plan("2026-11", targets={"SPY": 5}))
    result = executor.step()
    assert result["state"] == "complete" and result["plan"]["decision_key"] == "2026-11"
    with sqlite3.connect(executor.db_path) as db:
        assert dict(db.execute("SELECT decision_key, state FROM plans")) == {"2026-10": "superseded", "2026-11": "complete"}


@pytest.mark.parametrize("quote,expected", [
    ({"bid": 99.9, "ask": 100, "age": 300}, (99.9, 100, "quote")),
    ({"bid": 99.9, "ask": 100, "age": -3}, (99.9, 100, "quote")),
    ({"bid": 0, "ask": 0, "age": 5, "trade_price": 100.2, "trade_age": 240}, (100.2, 100.2, "trade")),
    ({"bid": 95, "ask": 100, "age": 5, "trade_price": 98, "trade_age": 30}, (98, 98, "trade")),
    ({"bid": None, "ask": None, "age": 5, "trade_price": 98, "trade_age": 30}, (98, 98, "trade")),
])
def test_reference_price_prefers_quote_then_last_trade(quote, expected):
    from src.rotation_execution import reference_prices
    moment = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    value = {"symbol": "DBC", "bid": quote["bid"], "ask": quote["ask"],
             "timestamp": (moment - timedelta(seconds=quote["age"])).isoformat()}
    if "trade_price" in quote:
        value.update(trade_price=quote["trade_price"],
                     trade_timestamp=(moment - timedelta(seconds=quote["trade_age"])).isoformat())
    assert reference_prices(value, moment) == expected


def test_reference_price_failure_names_every_defect():
    from src.rotation_execution import reference_prices
    moment = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
    stale = (moment - timedelta(hours=2)).isoformat()
    with pytest.raises(ExecutionBlocked) as failure:
        reference_prices({"symbol": "DBC", "bid": 33.1, "ask": 34.4, "timestamp": moment.isoformat(),
                          "trade_price": 33.6, "trade_timestamp": stale}, moment)
    assert "DBC" in str(failure.value) and "spread 3.8%" in str(failure.value) and "7200s old" in str(failure.value)


def test_adapter_reads_snapshot_and_falls_back_to_latest_quote():
    class Session:
        headers = {}
        def __init__(self, responses):
            self.responses, self.urls = responses, []
        def request(self, method, url, **kwargs):
            self.urls.append(url)
            code, payload = self.responses[url.rsplit("/", 1)[-1]]
            class Response:
                status_code = code
                def json(self):
                    return payload
            return Response()
    snapshot = {"latestQuote": {"bp": 0, "ap": 0, "t": "2026-11-02T15:00:00Z"},
                "latestTrade": {"p": 33.6, "t": "2026-11-02T14:58:00.123456789Z"}}
    session = Session({"snapshot": (200, snapshot)})
    quote = PaperAlpacaREST("key", "secret", session=session).latest_quote("DBC")
    assert quote["trade_price"] == 33.6 and quote["bid"] == 0 and len(session.urls) == 1
    session = Session({"snapshot": (404, None), "latest": (200, {"quote": {"bp": 33.5, "ap": 33.6, "t": "2026-11-02T15:00:00Z"}})})
    quote = PaperAlpacaREST("key", "secret", session=session).latest_quote("DBC")
    assert (quote["bid"], quote["ask"]) == (33.5, 33.6) and len(session.urls) == 2
    session = Session({"snapshot": (500, None), "latest": (403, None)})
    with pytest.raises(ExecutionBlocked, match="snapshot HTTP 500, quote HTTP 403"):
        PaperAlpacaREST("key", "secret", session=session).latest_quote("DBC")
