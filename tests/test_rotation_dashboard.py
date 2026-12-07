"""Rotation pages must show only the new execution book's own performance."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import json
import sqlite3
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
from src.rotation_dashboard import RotationDashboard, make_rotation_api, read_book
from src.rotation_execution import RotationExecutor


class ReadOnlyBroker:
    mode = "paper"
    base_url = "https://paper-api.alpaca.markets"

    def __init__(self, positions=None, *, available=True, orders=None):
        self.calls = 0
        self.observation = {
            "mode": "paper", "available": available,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "account": {"id": "paper-account-one", "equity": "99612.25", "cash": "98000",
                        "buying_power": "398449", "last_equity": "99500", "status": "ACTIVE",
                        "currency": "USD", "trading_blocked": False, "account_blocked": False},
            "positions": positions or [], "orders": orders or [], "clock": {"is_open": False},
        }

    def snapshot(self):
        self.calls += 1
        return deepcopy(self.observation)

    def request(self, method, *args, **kwargs):
        pytest.fail("Dashboard must not submit, reconcile, or cancel an order")


def _position(symbol="SPY", qty=6, entry=100, price=120):
    return {"symbol": symbol, "side": "long", "qty": str(qty), "avg_entry_price": str(entry),
            "current_price": str(price), "market_value": str(qty * price),
            "unrealized_pl": str(qty * (price - entry))}


def _heartbeat(path, **values):
    value = {"observed_at": datetime.now(timezone.utc).isoformat(), "state": "waiting_market",
             "paper_execution_mode": True, "month": "2026-10",
             "selection": {"SPY": 1 / 3}, "config": {"lookback_months": 6, "top_n": 3}}
    value.update(values)
    path.with_name(path.name + ".status.json").write_text(json.dumps(value), encoding="utf-8")


def _make_book(path, *, round_trip=True):
    RotationExecutor(path, ReadOnlyBroker(), position_cap_pct=1 / 3)
    stamp = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('account_id','paper-account-one')")
        db.execute("INSERT INTO orders (client_order_id,decision_key,symbol,side,qty,status,filled_qty,filled_notional,fee,terminal,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("buy-1", "2026-10", "SPY", "buy", 10, "filled", 10, 1000, 0, 1, stamp, stamp))
        if round_trip:
            db.execute("INSERT INTO orders (client_order_id,decision_key,symbol,side,qty,status,filled_qty,filled_notional,fee,terminal,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("sell-1", "2026-11", "SPY", "sell", 4, "filled", 4, 440, 1, 1, stamp, stamp))
        db.execute("INSERT INTO holdings VALUES ('SPY',?,100)", (6 if round_trip else 10,))
    _heartbeat(path)


def _client(path, broker):
    dashboard = RotationDashboard(path, broker)
    app = FastAPI()
    app.include_router(make_rotation_api(dashboard), prefix="/api")
    return dashboard, TestClient(app)


def test_read_only_book_cash_profit_and_average_cost_conserve_value(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    before = path.read_bytes()
    book = read_book(path)
    assert book["available"] is True
    assert book["cash"] == 9439
    assert book["capital"] == 10039
    assert book["realized_pnl"] == 39
    assert book["trades"][0]["pnl_pct"] == 9.75
    assert book["cash"] + 6 * 100 == book["capital"]
    assert path.read_bytes() == before


def test_broker_total_and_strategy_sleeve_are_separate(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    broker = ReadOnlyBroker([_position(), _position("AMAT", 1, 200, 180)])
    _, client = _client(path, broker)
    status = client.get("/api/status").json()
    assert status["equity"] == 99612.25
    assert status["capital"] == 10039
    assert status["strategy_cash"] == 9439
    assert status["strategy_equity"] == 10159
    assert status["strategy_realized_pnl"] == 39
    assert status["strategy_unrealized_pnl"] == 120
    assert status["unrealized_pnl"] == 100  # Entire broker account includes external AMAT.
    assert status["position_count"] == 2
    assert status["ledger_position_count"] == 1
    assert status["account"]["status"] == "ok"
    positions = client.get("/api/positions").json()
    assert positions[0]["strategy"] == "monthly_rotation"
    assert positions[0]["managed"] is True
    assert positions[0]["stop_loss"] is None
    assert positions[0]["take_profit"] is None
    assert positions[1]["ownership"] == "unmanaged"
    stats = client.get("/api/stats").json()
    assert stats["total_pnl"] == stats["today"]["total_pnl"] == 39
    assert stats["total_trades"] == 1
    assert stats["source"] == "rotation_execution"
    assert client.get("/api/trades").json()[0]["pnl"] == 39
    assert client.get("/api/scans").json() == []
    assert broker.calls == 1  # One coherent observation for the dashboard refresh.


@pytest.mark.parametrize("broker_position,code", [
    (None, "quantity_mismatch"),
    (_position(qty=7), "quantity_mismatch"),
    (_position(entry=101), "cost_basis_mismatch"),
])
def test_position_mismatch_keeps_actual_broker_exposure_and_unknown_sleeve_value(tmp_path, broker_position, code):
    path = tmp_path / "rotation.db"
    _make_book(path)
    _, client = _client(path, ReadOnlyBroker([broker_position] if broker_position else []))
    status = client.get("/api/status").json()
    assert status["equity"] == 99612.25
    assert status["strategy_equity"] is None
    assert status["account"]["entry_blocked"] is True
    assert code in {i["code"] for i in status["account"]["issues"]}
    positions = client.get("/api/positions").json()
    if broker_position:
        assert positions[0]["quantity"] == float(broker_position["qty"])
        assert positions[0]["managed"] is False
    else:
        assert positions == []


def test_blocked_runner_with_matched_holdings_is_on_hold_not_a_mismatch(tmp_path):
    """December 2026: a quote check paused the runner and the page said "needs reconciliation"."""
    path = tmp_path / "rotation.db"
    _make_book(path)
    _heartbeat(path, state="blocked", error="Fresh, valid broker quote is required: SPY")
    _, client = _client(path, ReadOnlyBroker([_position()]))
    account = client.get("/api/status").json()["account"]
    assert account["status"] == "on_hold" and account["entry_blocked"] is True
    assert [i["code"] for i in account["issues"]] == ["execution_blocked"]
    # A real disagreement still reads as a mismatch, whatever else is wrong.
    _, client = _client(path, ReadOnlyBroker([_position(qty=7)]))
    account = client.get("/api/status").json()["account"]
    assert account["status"] == "mismatch"
    assert {"quantity_mismatch", "execution_blocked"} <= {i["code"] for i in account["issues"]}


def test_unavailable_broker_never_becomes_flat_or_simulated_equity(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    _, client = _client(path, ReadOnlyBroker(available=False))
    status = client.get("/api/status").json()
    assert status["equity"] is None
    assert status["strategy_equity"] is None
    assert status["unrealized_pnl"] is None
    assert status["position_count"] is None
    assert status["account"]["status"] == "unavailable"
    assert status["available_capital"] == 0


def test_absent_book_is_not_created_and_does_not_invent_strategy_profit(tmp_path):
    path = tmp_path / "absent.db"
    _, client = _client(path, ReadOnlyBroker())
    status = client.get("/api/status").json()
    assert status["capital"] is None
    assert status["strategy_realized_pnl"] is None
    assert status["strategy_details"]["book_available"] is False
    assert client.get("/api/trades").json() == []
    assert client.get("/api/stats").json()["available"] is False
    assert not path.exists()


def test_corrupt_ownership_does_not_report_plausible_fake_profit(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE holdings SET qty=100")
    assert read_book(path)["available"] is False


def test_stale_and_invalid_runtime_heartbeat_block_without_http_error(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    _, client = _client(path, ReadOnlyBroker([_position()]))
    for value in ((datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat(), "bad-date"):
        _heartbeat(path, observed_at=value)
        response = client.get("/api/status")
        assert response.status_code == 200
        assert "runtime_stale" in {i["code"] for i in response.json()["account"]["issues"]}


def test_actual_runner_heartbeat_keys_and_profile_are_read_without_secrets(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    path.with_name(path.name + ".status.json").write_text(json.dumps({
        "observed_at_utc": datetime.now(timezone.utc).isoformat(), "state": "waiting_market",
        "paper_execution_mode": True, "profile": {"months": 6, "top_n": 3, "position_cap": 1 / 3,
                                                     "capital": 10000, "ALPACA_SECRET_KEY": "must-not-show"},
        "news": {"state": "clear", "available": True, "allow_buys": True, "secret": "must-not-show",
                 "sources": [{"source": "BBC World", "available": True, "token": "must-not-show"}],
                 "headlines": [{"headline": "Market update", "source": "BBC World", "secret": "must-not-show"}],
                 "risk_events": []}}), encoding="utf-8")
    _, client = _client(path, ReadOnlyBroker([_position()]))
    response = client.get("/api/status")
    assert response.json()["account"]["status"] == "ok"
    assert response.json()["strategy_details"]["runtime"]["profile"]["months"] == 6
    assert response.json()["strategy_details"]["runtime"]["news"]["sources"][0]["source"] == "BBC World"
    assert "must-not-show" not in response.text


def test_open_unmanaged_order_and_wrong_account_are_visible(tmp_path):
    path = tmp_path / "rotation.db"
    _make_book(path)
    broker = ReadOnlyBroker([_position()], orders=[{"symbol": "QQQ", "client_order_id": "other-bot"}])
    broker.observation["account"]["id"] = "another-account"
    _, client = _client(path, broker)
    codes = {i["code"] for i in client.get("/api/status").json()["account"]["issues"]}
    assert {"account_identity_mismatch", "untracked_broker_order"} <= codes


def test_live_endpoint_is_not_queried(tmp_path):
    broker = ReadOnlyBroker()
    broker.base_url = "https://api.alpaca.markets"
    _, client = _client(tmp_path / "absent.db", broker)
    assert client.get("/api/status").json()["account"]["status"] == "unavailable"
    assert broker.calls == 0


def test_monthly_server_does_not_open_legacy_stock_ledger_and_crypto_stays_isolated(tmp_path, monkeypatch):
    path = tmp_path / "rotation.db"
    _make_book(path)
    legacy = tmp_path / "legacy-must-not-exist.db"
    monkeypatch.setattr(config, "STOCK_STRATEGY", "monthly_rotation", raising=False)
    monkeypatch.setattr(config, "ROTATION_DB_PATH", str(path), raising=False)
    monkeypatch.setattr(config, "DB_PATH", str(legacy))
    monkeypatch.setattr(config, "CRYPTO_DB_PATH", str(tmp_path / "crypto.db"))
    import src.rotation_execution as execution
    monkeypatch.setattr(execution, "PaperAlpacaREST", lambda *args: ReadOnlyBroker([_position()]))
    sys.modules.pop("server", None)
    server = importlib.import_module("server")
    try:
        with TestClient(server.app) as client:
            assert client.get("/api/status").json()["strategy"] == "monthly_rotation"
            assert client.get("/api/stats").json()["total_pnl"] == 39
            assert client.get("/api/crypto/status").json()["valuation_source"] == "simulator"
            assert not legacy.exists()
            assert not hasattr(server, "_stock_ledger")
    finally:
        sys.modules.pop("server", None)
