"""Account reconciliation is read-only and broker evidence bounds new risk."""
import pytest

import config
from src.broker import AlpacaBroker, Fill
from src.portfolio import Portfolio
from tests.test_portfolio import make_analysis


def account_broker(monkeypatch, *, equity=100000, cash=100000, positions=None, orders=None):
    broker = AlpacaBroker("fake", "fake")
    calls = []
    state = {
        "account": {"equity": str(equity), "cash": str(cash), "buying_power": str(cash * 2),
                    "last_equity": str(equity - 10), "status": "ACTIVE", "currency": "USD"},
        "positions": [] if positions is None else positions,
        "orders": [] if orders is None else orders,
        "account_status": 200, "positions_status": 200, "orders_status": 200,
    }

    def request(method, path, json=None, params=None):
        calls.append((method, path))
        assert method == "GET", "Account reconciliation must never mutate broker state"
        key = {"/v2/account": "account", "/v2/positions": "positions", "/v2/orders": "orders"}.get(path)
        if key:
            return state[key + "_status"], state[key]
        return 404, None

    monkeypatch.setattr(broker, "_req", request)
    return broker, state, calls


def position(symbol="TEST", quantity=2, entry=100, current=105):
    return {"symbol": symbol, "side": "long", "qty": str(quantity),
            "avg_entry_price": str(entry), "current_price": str(current),
            "market_value": str(quantity * current), "cost_basis": str(quantity * entry),
            "unrealized_pl": str(quantity * (current - entry))}


def test_snapshot_normalizes_numbers_and_caches_without_mutation(monkeypatch):
    broker, state, calls = account_broker(monkeypatch, positions=[position()])
    snapshot = broker.account_snapshot(refresh=False)
    assert snapshot["available"]
    assert snapshot["account"]["equity"] == 100000.0
    assert snapshot["positions"][0]["qty"] == 2.0
    assert snapshot["fetched_at"] and snapshot["mode"] == "paper"
    assert broker.account_snapshot(refresh=False) is snapshot
    assert len(calls) == 3
    state["positions_status"] = 503
    unavailable = broker.account_snapshot(refresh=True)
    assert not unavailable["available"]
    assert broker.account_snapshot(refresh=False) is unavailable
    assert unavailable["account"] is None  # do not reuse last known buying power


@pytest.mark.parametrize("field,value", [("equity", "NaN"), ("cash", "Infinity"), ("buying_power", None)])
def test_malformed_account_fails_closed(monkeypatch, ledger, clean_config, field, value):
    broker, state, calls = account_broker(monkeypatch)
    state["account"][field] = value
    portfolio = Portfolio(ledger, broker=broker)
    assert not portfolio.can_open()
    report = portfolio.account_status(refresh=False)
    assert report["status"] == "unavailable" and report["entry_blocked"]
    assert report["available_capital"] == report["sizing_capital"] == 0


def test_matching_positions_use_broker_marks_and_separate_account_from_allocation(monkeypatch, ledger, clean_config):
    broker, state, calls = account_broker(monkeypatch, positions=[position()])
    ledger.open_trade("TEST", "stock", 100, 2, 95, 115, [])
    portfolio = Portfolio(ledger, broker=broker)
    report = portfolio.account_status(current_prices={"TEST": 999})
    assert report["status"] == "ok" and not report["entry_blocked"]
    assert report["broker_equity"] == 100000
    assert report["ledger_equity"] == 10010  # broker's $105 mark wins
    assert report["equity_difference"] == 89990
    assert report["sizing_capital"] == portfolio.capital == 10000


@pytest.mark.parametrize("positions,code", [
    ([], "missing_at_broker"),
    ([position(quantity=3)], "quantity_mismatch"),
    ([position(entry=101)], "cost_basis_mismatch"),
    ([position(), position("EXTERNAL", 1)], "untracked_broker_position"),
])
def test_account_mismatches_block_entries_without_repairing_holdings(monkeypatch, ledger, clean_config, positions, code):
    broker, state, calls = account_broker(monkeypatch, positions=positions)
    ledger.open_trade("TEST", "stock", 100, 2, 95, 115, [])
    portfolio = Portfolio(ledger, broker=broker)
    before = ledger.get_open_trades()
    report = portfolio.account_status()
    assert code in {issue["code"] for issue in report["issues"]}
    assert not portfolio.can_open()
    assert portfolio.open_position(make_analysis("OTHER")) is None
    assert ledger.get_open_trades() == before
    assert not ledger.get_pending_entries()


def test_external_pending_order_and_broker_restriction_block_new_risk(monkeypatch, ledger, clean_config):
    broker, state, calls = account_broker(monkeypatch, orders=[{"symbol": "EXTERNAL", "side": "buy"}])
    state["account"]["trading_blocked"] = True
    report = Portfolio(ledger, broker=broker).account_status()
    assert {issue["code"] for issue in report["issues"]} == {"untracked_broker_order", "account_restricted"}
    assert report["entry_blocked"]


def test_entry_budget_never_expands_to_full_broker_equity_or_simulated_leverage(monkeypatch, ledger, clean_config):
    broker, state, calls = account_broker(monkeypatch)
    monkeypatch.setattr(config, "LEVERAGE", 10)
    # Execution is replaced by an in-memory fill; no real order is submitted.
    monkeypatch.setattr(broker, "open", lambda ticker, qty, **kwargs: Fill(100, qty))
    portfolio = Portfolio(ledger, broker=broker)
    trade = portfolio.open_position(make_analysis())
    assert trade.quantity == 15  # 15% of $10k sleeve; no leverage multiplier
    assert portfolio.capital_deployed == 1500


def test_lower_broker_equity_and_cash_constrain_entry_budget(monkeypatch, ledger, clean_config):
    broker, state, calls = account_broker(monkeypatch, equity=5000, cash=500)
    monkeypatch.setattr(broker, "open", lambda ticker, qty, **kwargs: Fill(100, qty))
    portfolio = Portfolio(ledger, broker=broker)
    report = portfolio.account_status()
    assert report["sizing_capital"] == 5000
    assert report["available_capital"] == 500
    trade = portfolio.open_position(make_analysis())
    assert trade.quantity == pytest.approx(4.75)  # cash including sizing reserve


@pytest.mark.parametrize("quantity,entry", [(3, 100), (1, 100), (2, 101)])
def test_mismatched_position_cannot_be_liquidated_or_have_its_stop_replaced(monkeypatch, quantity, entry):
    broker, state, calls = account_broker(monkeypatch)

    def request(method, path, json=None, params=None):
        calls.append((method, path))
        assert method == "GET"
        if path.startswith("/v2/positions/"):
            return 200, position(quantity=quantity, entry=entry)
        return 200, []

    monkeypatch.setattr(broker, "_req", request)
    assert broker.close("TEST", 100, "eod_close", expected_qty=2, expected_entry_price=100) is None
    assert not broker.raise_stop("TEST", 101, expected_qty=2, expected_entry_price=100)


def test_three_share_broker_exit_cannot_fabricate_a_two_share_ledger_close(monkeypatch, ledger, clean_config):
    broker, state, calls = account_broker(monkeypatch)
    ledger.open_trade("AMAT", "stock", 452.50, 2, 408, 589, [], entry_time="2026-09-18T13:35:00Z")
    portfolio = Portfolio(ledger, broker=broker)

    def request(method, path, json=None, params=None):
        calls.append((method, path))
        assert method == "GET"
        if path.startswith("/v2/positions/"):
            return 404, None
        if path == "/v2/orders" and params.get("status") == "closed":
            return 200, [{"side": "sell", "type": "market", "status": "filled", "filled_qty": "3",
                          "filled_avg_price": "438.52", "filled_at": "2026-09-18T15:00:00Z"}]
        key = {"/v2/account": "account", "/v2/positions": "positions", "/v2/orders": "orders"}[path]
        return 200, state[key]

    monkeypatch.setattr(broker, "_req", request)
    for _ in range(4):
        assert portfolio.check_exits({"AMAT": 400}) == []
    assert portfolio.eod_close_stocks({"AMAT": 400}) == []
    assert not ledger.get_recent_trades()
    assert portfolio.account_status()["issues"][0]["code"] == "missing_at_broker"
