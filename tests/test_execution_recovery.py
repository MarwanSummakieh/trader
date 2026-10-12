"""Regressions for the canceled partial entry observed in the paper account."""
from dataclasses import replace

import pytest

import config
from src.broker import AlpacaBroker, Fill
from src.ledger import Ledger
from src.portfolio import Portfolio
from tests.test_broker import FakeManagedBroker
from tests.test_portfolio import make_analysis


@pytest.mark.parametrize("actual_reason,expected_reason", [
    ("manual_close", "partial_fill_exit"), ("stop_loss", "stop_loss"),
    ("take_profit", "take_profit"),
])
def test_retried_liquidation_preserves_strategy_reason_without_overwriting_bracket(
    monkeypatch, actual_reason, expected_reason,
):
    broker = AlpacaBroker("test", "test", "https://paper-api.alpaca.markets")
    monkeypatch.setattr(broker, "_req", lambda *args, **kwargs:
                        (200, [{"id": "pending-exit", "side": "sell", "type": "market"}]))
    monkeypatch.setattr(broker, "_poll_filled", lambda *args: None)
    monkeypatch.setattr(broker, "detect_exit", lambda *args, **kwargs: Fill(99, 2, actual_reason))
    fill = broker.close("TEST", 100, "partial_fill_exit", expected_qty=2,
                        opened_after="2026-09-04T13:40:00+00:00")
    assert fill.reason == expected_reason


class PartialBroker(FakeManagedBroker):
    def __init__(self, fail_close=False):
        super().__init__()
        self.fail_close = fail_close

    def open(self, ticker, qty, entry_hint, stop, tp):
        super().open(ticker, 1, entry_hint, stop, tp)
        return Fill(entry_hint, 1, requires_liquidation=True)

    def close(self, ticker, price_hint, reason):
        if self.fail_close:
            return None
        return super().close(ticker, 99, reason)


def test_partial_entry_is_recorded_before_liquidation(ledger, clean_config):
    pf = Portfolio(ledger, broker=PartialBroker())
    assert pf.open_position(make_analysis()) is None
    assert not pf.open_trades
    (trade,) = ledger.get_recent_trades()
    assert trade.quantity == 1
    assert trade.entry_price == 100
    assert trade.pnl == -1
    assert trade.exit_reason == "partial_fill_exit"


def test_partial_entry_failed_close_survives_restart(ledger, clean_config):
    broker = PartialBroker(fail_close=True)
    pf = Portfolio(ledger, broker=broker)
    assert pf.open_position(make_analysis()) is None
    (trade,) = pf.open_trades
    assert trade.quantity == 1 and trade.requires_liquidation
    # A fresh DB connection and portfolio must retain the recovery request.
    db_path = ledger._conn.execute("PRAGMA database_list").fetchone()[2]
    restored_ledger = Ledger(db_path)
    restarted = Portfolio(restored_ledger, broker=broker)
    assert restarted.open_trades[0].requires_liquidation
    broker.fail_close = False
    # No quote is needed for a broker-side market liquidation.
    assert restarted.check_exits({})[0].exit_reason == "partial_fill_exit"
    assert not restarted.open_trades
    restored_ledger._conn.close()


def test_swing_risk_is_capped_and_persisted(portfolio, monkeypatch):
    monkeypatch.setattr(config, "RISK_PER_TRADE_PCT", 0.005)
    analysis = replace(make_analysis(stop=90), strategy="swing")
    trade = portfolio.open_position(analysis)
    assert trade.quantity == pytest.approx(5)
    assert trade.initial_risk == 10
    assert portfolio.open_risk == pytest.approx(50)
    # Both strategy and immutable initial risk must survive ledger hydration.
    restored = portfolio.ledger.get_trade(trade.id)
    assert restored.strategy == "swing"
    assert restored.initial_risk == 10


def recovering_broker(ledger, monkeypatch, response):
    """Real entry/recovery code with every HTTP operation replaced by memory."""
    broker = AlpacaBroker("fake", "fake")
    calls = []
    state = {"response": response, "post_response": (200, {"id": "entry"})}

    def request(method, path, json=None, params=None):
        calls.append((method, path, json, params))
        if path == "/v2/account":
            return 200, {"equity": "10000", "cash": "10000", "buying_power": "10000"}
        if path == "/v2/positions":
            return 200, [{"symbol": trade.ticker, "qty": str(trade.quantity),
                          "avg_entry_price": str(trade.entry_price)}
                         for trade in ledger.get_open_trades()]
        if path == "/v2/positions/TEST":
            return 404, None
        if method == "POST":
            intent, = ledger.get_pending_entries()
            assert json["client_order_id"] == intent["client_order_id"]
            assert intent["stop_loss"] == 95
            return state["post_response"]
        if path == "/v2/orders:by_client_order_id":
            return state["response"]
        if path == "/v2/orders":
            return 200, []
        if method == "DELETE":
            return 204, None
        return state["response"]

    monkeypatch.setattr(broker, "_req", request)
    monkeypatch.setattr(broker, "_poll_filled", lambda order_id: None)
    monkeypatch.setattr(broker, "detect_exit", lambda *args, **kwargs: None)
    monkeypatch.setattr(broker, "close", lambda *args, **kwargs: None)
    return broker, state, calls


@pytest.mark.parametrize("response", [(0, None), (200, {
    "id": "entry", "status": "pending_cancel", "filled_qty": "1", "filled_avg_price": "100",
})])
def test_pending_cancel_survives_restart_and_adopts_once(ledger, clean_config, monkeypatch, response):
    broker, state, calls = recovering_broker(ledger, monkeypatch, response)
    pf = Portfolio(ledger, broker=broker)
    assert pf.open_position(make_analysis()) is None
    assert not pf.open_trades and len(ledger.get_pending_entries()) == 1
    assert pf.open_position(make_analysis("OTHER")) is None
    state["response"] = (200, {"id": "entry", "status": "canceled", "filled_qty": "1",
                                "filled_avg_price": "100.25", "filled_at": "2026-09-14T13:35:00Z"})
    db_path = ledger._conn.execute("PRAGMA database_list").fetchone()[2]
    restored = Ledger(db_path)
    restarted = Portfolio(restored, broker=broker)
    restarted.reconcile_pending_entries()
    restarted.reconcile_pending_entries()
    trade, = restarted.open_trades
    assert trade.quantity == 1 and trade.entry_price == 100.25 and trade.requires_liquidation
    assert trade.entry_time == "2026-09-14T09:35:00-04:00"
    assert not restored.get_pending_entries()
    assert len([call for call in calls if call[0] == "POST"]) == 1
    restored._conn.close()


def test_lost_post_response_and_unknown_lookup_never_resubmit(ledger, clean_config, monkeypatch):
    broker, state, calls = recovering_broker(ledger, monkeypatch, (404, None))
    state["post_response"] = (0, None)
    pf = Portfolio(ledger, broker=broker)
    assert pf.open_position(make_analysis()) is None
    pf.reconcile_pending_entries()
    assert len(ledger.get_pending_entries()) == 1
    assert not pf.can_open()
    state["response"] = (200, {"id": "entry", "status": "filled", "filled_qty": "2",
                                "filled_avg_price": "100", "filled_at": "2026-09-15T13:35:00Z"})
    pf.reconcile_pending_entries()
    assert pf.open_trades[0].quantity == 2
    assert not pf.open_trades[0].requires_liquidation
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_crash_after_broker_fill_before_ledger_adoption_is_recoverable(ledger, clean_config, monkeypatch):
    filled = {"id": "entry", "status": "filled", "filled_qty": "2", "filled_avg_price": "100"}
    broker, state, calls = recovering_broker(ledger, monkeypatch, (200, filled))
    monkeypatch.setattr(broker, "_poll_filled", lambda order_id: filled)
    pf = Portfolio(ledger, broker=broker)
    monkeypatch.setattr(pf, "_record_entry", lambda *args: (_ for _ in ()).throw(SystemExit("crash")))
    with pytest.raises(SystemExit):
        pf.open_position(make_analysis())
    assert len(ledger.get_pending_entries()) == 1 and not pf.open_trades
    restarted = Portfolio(ledger, broker=broker)
    restarted.reconcile_pending_entries()
    assert len(restarted.open_trades) == 1 and not ledger.get_pending_entries()
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_pending_entry_does_not_starve_existing_position_exits(ledger, clean_config, monkeypatch):
    broker, state, calls = recovering_broker(ledger, monkeypatch, (0, None))
    pf = Portfolio(ledger, broker=broker)
    ledger.open_trade("HELD", "stock", 100, 1, 95, 115, [])
    pf.open_position(make_analysis())
    monkeypatch.setattr(broker, "detect_exit", lambda ticker, **kwargs: Fill(105, 1, "take_profit"))
    assert pf.check_exits({})[0].ticker == "HELD"
    assert len(ledger.get_pending_entries()) == 1


def test_recovered_terminal_zero_fill_clears_pending_without_trade(ledger, clean_config, monkeypatch):
    broker, state, calls = recovering_broker(ledger, monkeypatch, (0, None))
    pf = Portfolio(ledger, broker=broker)
    pf.open_position(make_analysis())
    state["response"] = (200, {"id": "entry", "status": "canceled", "filled_qty": "0"})
    pf.reconcile_pending_entries()
    assert not ledger.get_pending_entries() and not pf.open_trades


def test_alpaca_quantity_mismatch_never_falls_back_to_simulated_exit(ledger, clean_config, monkeypatch):
    broker = AlpacaBroker("fake", "fake")

    def request(method, path, json=None, params=None):
        if path.startswith("/v2/positions"):
            return 404, None
        if params["status"] == "open":
            return 200, []
        return 200, [{"side": "sell", "type": "market", "status": "filled", "filled_qty": "1",
                       "filled_avg_price": "90", "filled_at": "2026-09-15T15:00:00Z"}]

    monkeypatch.setattr(broker, "_req", request)
    pf = Portfolio(ledger, broker=broker)
    ledger.open_trade("TEST", "stock", 100, 2, 95, 115, [], entry_time="2026-09-15T13:35:00Z")
    for _ in range(5):
        assert pf.check_exits({"TEST": 80}) == []
    assert pf.eod_close_stocks({"TEST": 80}) == []
    assert len(pf.open_trades) == 1
    assert not ledger.get_recent_trades()
