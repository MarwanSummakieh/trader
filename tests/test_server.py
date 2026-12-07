"""Dashboard server: ONE process serves BOTH bot instances — `/` + `/api/*`
reads the stock ledger, `/crypto` + `/api/crypto/*` reads the crypto ledger.
A cross-wired router would show one instance's money under the other's page,
so these tests pin each router to its own DB and starting capital."""

import importlib
import sys

import pytest
from fastapi.testclient import TestClient

import config
from src.ledger import Ledger


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    """Import server.py against two fresh temp ledgers."""
    monkeypatch.setenv("DB_PATH", str(tmp_path / "stocks.db"))
    monkeypatch.setenv("CRYPTO_DB_PATH", str(tmp_path / "crypto.db"))
    monkeypatch.setenv("STARTING_CAPITAL", "10000")
    monkeypatch.setenv("CRYPTO_STARTING_CAPITAL", "1000")
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("STOCK_STRATEGY", "legacy")
    monkeypatch.setenv("FOREX_PUBLISH_TOKEN", "")
    monkeypatch.delenv("FOREX_PAGE_PATH", raising=False)
    importlib.reload(config)
    sys.modules.pop("server", None)
    server = importlib.import_module("server")
    # Positions/status quote open trades — never let tests touch the network.
    monkeypatch.setattr(
        server, "get_current_prices", lambda tickers: {t: 100.0 for t in tickers}
    )
    with TestClient(server.app) as client:
        yield server, client
    # Undo BEFORE the monkeypatch fixture's own teardown so config is
    # rebuilt from the real environment for later test files.
    sys.modules.pop("server", None)
    monkeypatch.undo()
    importlib.reload(config)


def _closed_trade(db_path: str, ticker: str, asset_type: str,
                  entry: float, exit_: float, qty: float):
    led = Ledger(db_path)
    t = led.open_trade(ticker=ticker, asset_type=asset_type, entry_price=entry,
                       quantity=qty, stop_loss=entry * 0.98,
                       take_profit=entry * 1.06, signals=[])
    led.close_trade(t.id, exit_, "take_profit")


def test_instances_read_separate_ledgers(srv):
    server, client = srv
    _closed_trade(config.DB_PATH, "NVDA", "stock", 100.0, 110.0, 10)   # +$100
    _closed_trade(config.CRYPTO_DB_PATH, "SOL-USD", "crypto", 50.0, 49.0, 5)  # -$5

    stock = client.get("/api/status").json()
    crypto = client.get("/api/crypto/status").json()
    assert stock["starting_capital"] == 10000
    assert stock["capital"] == 10100.0
    assert crypto["starting_capital"] == 1000
    assert crypto["capital"] == 995.0

    assert [t["ticker"] for t in client.get("/api/trades").json()] == ["NVDA"]
    assert [t["ticker"] for t in client.get("/api/crypto/trades").json()] == ["SOL-USD"]


def test_open_positions_stay_per_instance(srv):
    server, client = srv
    Ledger(config.CRYPTO_DB_PATH).open_trade(
        ticker="BTC-USD", asset_type="crypto", entry_price=90.0,
        quantity=1.0, stop_loss=88.0, take_profit=96.0, signals=[])

    assert client.get("/api/positions").json() == []
    crypto_pos = client.get("/api/crypto/positions").json()
    assert [p["ticker"] for p in crypto_pos] == ["BTC-USD"]
    assert crypto_pos[0]["current_price"] == 100.0   # stubbed quote


def test_crypto_market_is_always_open(srv):
    server, client = srv
    assert client.get("/api/crypto/status").json()["market_open"] is True
    # The stock pill follows US session hours — just prove it's independent.
    assert isinstance(client.get("/api/status").json()["market_open"], bool)


def test_pending_entry_recovery_is_visible_only_in_its_instance(srv):
    server, client = srv
    server._stock_ledger.create_pending_entry("test-client-id", {"ticker": "AMAT"})
    status = client.get("/api/status").json()
    assert status["pending_entry_count"] == 1
    assert status["entry_recovery_pending"] is True
    crypto = client.get("/api/crypto/status").json()
    assert crypto["pending_entry_count"] == 0
    assert crypto["entry_recovery_pending"] is False


def test_crypto_page_serves_the_spa(srv):
    server, client = srv
    for path in ("/", "/crypto", "/forex"):
        r = client.get(path)
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        assert 'id="nav-crypto"' in r.text   # instance switcher present
        assert 'id="nav-forex"' in r.text


def test_forex_page_is_wired_beside_the_ledgers_and_closed_by_default(srv, tmp_path):
    server, client = srv
    # Stored next to the stock ledger, so the NAS data volume keeps it.
    assert config.FOREX_PAGE_PATH == str(tmp_path / "forex" / "page.html")
    assert client.get("/api/forex/status").json()["available"] is False
    # No token configured: nobody can write to the public site.
    r = client.put("/api/forex/page", content=b"<!doctype html>", headers={"Authorization": "Bearer "})
    assert r.status_code == 503
    assert not (tmp_path / "forex").exists()
    # The ledgers' own routes are untouched by the extra router.
    assert client.get("/api/status").json()["starting_capital"] == 10000


def _alpaca(srv, monkeypatch, positions, *, available=True, orders=None):
    from src.broker import AlpacaBroker
    server, _ = srv
    broker = AlpacaBroker("test-key", "test-secret")
    account = {"equity": "99612.25", "cash": "98000", "buying_power": "398449",
               "last_equity": "99500", "currency": "USD", "status": "ACTIVE"}

    def request(method, path, **kwargs):
        assert method == "GET", "Dashboard must never submit or change an order"
        if not available:
            return 0, None
        return 200, {"/v2/account": account, "/v2/positions": positions,
                     "/v2/orders": orders or []}[path]

    monkeypatch.setattr(broker, "_req", request)
    server._stock_portfolio.broker = broker
    monkeypatch.setattr(server, "get_current_prices", lambda tickers: pytest.fail(
        "Alpaca dashboard must use broker valuations"))


def test_alpaca_equity_and_phantom_ledger_position_are_distinct(srv, monkeypatch):
    server, client = srv
    server._stock_ledger.open_trade(
        ticker="AMAT", asset_type="stock", entry_price=452.5, quantity=2,
        stop_loss=408.14, take_profit=589.54, signals=[])
    _alpaca(srv, monkeypatch, [])
    response = client.get("/api/status")
    assert response.status_code == 200
    status = response.json()
    assert status["capital"] == 10000
    assert status["equity"] == 99612.25
    assert status["valuation_source"] == "alpaca"
    assert status["position_count"] == 0
    assert status["ledger_position_count"] == 1
    assert status["account"]["entry_blocked"] is True
    assert status["account"]["issues"][0]["code"] == "missing_at_broker"
    assert client.get("/api/positions").json() == []
    assert len(server._stock_ledger.get_open_trades()) == 1
    assert "test-secret" not in response.text


def test_alpaca_positions_use_broker_quantity_cost_and_marks(srv, monkeypatch):
    server, client = srv
    server._stock_ledger.open_trade(
        ticker="AMAT", asset_type="stock", entry_price=452.5, quantity=2,
        stop_loss=408.14, take_profit=589.54, signals=[])
    _alpaca(srv, monkeypatch, [{
        "symbol": "AMAT", "side": "long", "qty": "3", "avg_entry_price": "452.33",
        "current_price": "438.52", "market_value": "1315.56", "unrealized_pl": "-41.43",
    }, {"symbol": "SPY", "side": "long", "qty": "1", "avg_entry_price": "600",
        "current_price": "610", "market_value": "610", "unrealized_pl": "10"}])
    positions = client.get("/api/positions").json()
    assert positions[0]["quantity"] == 3
    assert positions[0]["entry_price"] == 452.33
    assert positions[0]["current_price"] == 438.52
    assert positions[0]["unrealized_pnl"] == -41.43
    assert positions[0]["stop_loss"] is None
    assert positions[0]["ledger_matched"] is False
    assert positions[1]["ticker"] == "SPY"
    assert positions[1]["id"] is None
    assert client.get("/api/status").json()["unrealized_pnl"] == -31.43


def test_alpaca_unavailable_does_not_fallback_to_simulated_money(srv, monkeypatch):
    _, client = srv
    _alpaca(srv, monkeypatch, [], available=False)
    status = client.get("/api/status").json()
    assert status["equity"] is None
    assert status["unrealized_pnl"] is None
    assert status["position_count"] is None
    assert status["available_capital"] == 0
    assert status["account"]["status"] == "unavailable"
    assert status["account"]["entry_blocked"] is True


def test_crypto_remains_simulated_with_alpaca_stock_account(srv, monkeypatch):
    _, client = srv
    _alpaca(srv, monkeypatch, [])
    status = client.get("/api/crypto/status").json()
    assert status["valuation_source"] == "simulator"
    assert status["equity"] == 1000
    assert status["account"]["mode"] == "simulated"
