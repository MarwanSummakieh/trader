"""Audited historical repair uses verified fills and never broker mutations."""

from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from uuid import UUID

import pytest

import config
import reconcile_account as repair


PARTIAL, RECORDED, EXIT, STOP, TARGET, STOP2, TARGET2, EXTRA = [
    str(UUID(int=index)) for index in range(1, 9)]


def order(order_id, side, quantity, price, filled_at, **overrides):
    result = {"id": order_id, "symbol": "AMAT", "asset_class": "us_equity",
              "side": side, "type": "market", "status": "filled",
              "qty": str(quantity), "filled_qty": str(quantity),
              "filled_avg_price": str(price), "submitted_at": filled_at,
              "filled_at": filled_at, "legs": []}
    result.update(overrides)
    return result


def leg(order_id, kind, submitted, level):
    return order(order_id, "sell", 2, None, None, type=kind, status="canceled",
                 filled_qty="0", filled_avg_price=None, submitted_at=submitted,
                 canceled_at="2026-09-18T19:45:30Z",
                 **{("stop_price" if kind == "stop" else "limit_price"): str(level)})


class FakeAlpaca:
    def __init__(self):
        partial = order(PARTIAL, "buy", 2, 452, "2026-09-04T13:36:50.549291Z",
                        status="canceled", filled_qty="1",
                        submitted_at="2026-09-04T13:36:35.325920Z")
        partial["legs"] = [leg(STOP, "stop", partial["submitted_at"], 407.69),
                           leg(TARGET, "limit", partial["submitted_at"], 588.88)]
        full = order(RECORDED, "buy", 2, 452.5, "2026-09-04T13:41:49.887050Z")
        full["legs"] = [leg(STOP2, "stop", full["submitted_at"], 408.14),
                        leg(TARGET2, "limit", full["submitted_at"], 589.54)]
        sell = order(EXIT, "sell", 3, 438.52, "2026-09-18T19:45:30.802210Z")
        self.orders = {PARTIAL: partial, RECORDED: full, EXIT: sell}
        self.positions = []
        self.history = None
        self.calls = []
        self.hook = lambda path: None

    def get(self, path, params=None):
        self.calls.append((path, params))
        self.hook(path)
        if path == "/v2/account":
            return {"id": "private-account-identity", "status": "ACTIVE", "equity": "99612.25"}
        if path == "/v2/positions":
            return deepcopy(self.positions)
        if path == "/v2/orders":
            return deepcopy(self.history if self.history is not None else list(self.orders.values()))
        return deepcopy(self.orders[path.rsplit("/", 1)[-1]])


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BROKER", "alpaca")
    monkeypatch.setattr(config, "ALPACA_BASE_URL", repair.PAPER_ENDPOINT)
    monkeypatch.setattr(config, "ALPACA_API_KEY", "fake-key")
    monkeypatch.setattr(config, "ALPACA_SECRET_KEY", "fake-secret")
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", 0.0000278)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_PER_SHARE", 0.000166)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_CAP", 8.30)
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        # This is deliberately the pre-fee legacy production schema.
        conn.execute("""CREATE TABLE trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL,
            asset_type TEXT NOT NULL, entry_time TEXT NOT NULL, exit_time TEXT,
            entry_price REAL NOT NULL, exit_price REAL, quantity REAL NOT NULL,
            stop_loss REAL NOT NULL, take_profit REAL NOT NULL, pnl REAL, pnl_pct REAL,
            exit_reason TEXT, signals TEXT, strategy TEXT NOT NULL DEFAULT 'momentum',
            initial_risk REAL, requires_liquidation INTEGER NOT NULL DEFAULT 0)""")
        conn.execute("""INSERT INTO trades (id,ticker,asset_type,entry_time,entry_price,
            quantity,stop_loss,take_profit,signals,strategy,initial_risk)
            VALUES (128,'AMAT','stock','2026-09-04T09:41:50-04:00',452.5,
                    2,408.141,589.537,'["Original entry signal"]','swing',44.359)""")
    return path, FakeAlpaca()


def run(scenario, **kwargs):
    path, broker = scenario
    return repair.reconcile(path, 128, PARTIAL, EXIT, client=broker, **kwargs)


def rows(path):
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM trades ORDER BY id")]


def tables(path):
    with sqlite3.connect(path) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_preview_is_read_only_and_proves_actual_fill_allocation(scenario):
    path, broker = scenario
    original_bytes, original_rows = path.read_bytes(), rows(path)
    plan = run(scenario)
    assert plan["status"] == "preview"
    assert plan["allocation"]["actual_exit_quantity"] == 3
    assert plan["allocation"]["gross_pnl"] == pytest.approx(-41.44)
    assert plan["original_after"]["quantity"] == 2
    assert plan["original_after"]["pnl"] == pytest.approx(-27.984713712)
    assert plan["recovered_trade"]["quantity"] == 1
    assert plan["recovered_trade"]["pnl"] == pytest.approx(-13.492356856)
    assert plan["recovered_trade"]["strategy"] == "recovered"
    assert plan["recovered_trade"]["entry_time"] == "2026-09-04T09:36:50.549291-04:00"
    assert plan["original_after"]["exit_time"] == "2026-09-18T15:45:30.802210-04:00"
    assert rows(path) == original_rows and path.read_bytes() == original_bytes
    assert repair.AUDIT_TABLE not in tables(path)
    assert not list(path.parent.glob("*.bak"))
    assert all(method.startswith("/v2/") for method, _ in broker.calls)
    assert "private-account-identity" not in json.dumps(plan)


def test_apply_preserves_original_entry_backs_up_and_is_idempotent(scenario):
    path, broker = scenario
    before = rows(path)[0]
    result = run(scenario, apply=True)
    assert result["status"] == "applied"
    after, recovered = rows(path)
    for key in before.keys() - {"exit_time", "exit_price", "pnl", "pnl_pct", "exit_reason"}:
        assert after[key] == before[key]
    assert after["quantity"] == 2 and recovered["quantity"] == 1
    assert after["exit_price"] == recovered["exit_price"] == pytest.approx(438.507643144)
    assert after["pnl"] + recovered["pnl"] == pytest.approx(-41.477070568)
    assert all(item["exit_reason"] == "broker_reconciliation" for item in (after, recovered))
    backup_path = Path(result["backup_path"])
    assert backup_path.is_file() and rows(backup_path) == [before]
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        audit = dict(conn.execute(f"SELECT * FROM {repair.AUDIT_TABLE}").fetchone())
    assert audit["entry_order_id"] == PARTIAL and audit["exit_order_id"] == EXIT
    assert audit["recorded_entry_order_id"] == RECORDED
    assert json.loads(audit["after_json"]) == [after, recovered]
    assert "private-account-identity" not in json.dumps(audit)
    assert "fake-secret" not in json.dumps(audit)
    again = run(scenario, apply=True)
    assert again["status"] == "already_applied" and len(rows(path)) == 2
    assert len(list(path.parent.glob("*.bak"))) == 1


@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_audit_is_immutable(scenario, operation):
    run(scenario, apply=True)
    with sqlite3.connect(scenario[0]) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            statement = (f"UPDATE {repair.AUDIT_TABLE} SET evidence_hash='changed'" if operation == "UPDATE"
                         else f"DELETE FROM {repair.AUDIT_TABLE}")
            conn.execute(statement)


def test_current_schema_keeps_stock_crypto_commission_fields_zero(scenario):
    path, _ = scenario
    with sqlite3.connect(path) as conn:
        for key in ("entry_fee", "exit_fee", "crypto_fee_pct"):
            conn.execute(f"ALTER TABLE trades ADD COLUMN {key} REAL NOT NULL DEFAULT 0")
    run(scenario, apply=True)
    assert all(item[key] == 0 for item in rows(path) for key in ("entry_fee", "exit_fee", "crypto_fee_pct"))


def test_online_backup_includes_committed_uncheckpointed_wal(scenario):
    path, _ = scenario
    with sqlite3.connect(path) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("""INSERT INTO trades (ticker,asset_type,entry_time,entry_price,
                        quantity,stop_loss,take_profit,strategy) VALUES
                        ('OTHER','stock','2026-10-01T09:35:00-04:00',100,1,90,130,'swing')""")
        writer.commit()
        assert Path(str(path) + "-wal").stat().st_size > 32
        before = rows(path)
        result = run(scenario, apply=True)
        assert rows(Path(result["backup_path"])) == before
        assert len(rows(path)) == len(before) + 1


@pytest.mark.parametrize("field,value", [
    ("BROKER", "paper"), ("BROKER", "unknown"),
    ("ALPACA_BASE_URL", "https://api.alpaca.markets"),
    ("ALPACA_BASE_URL", "https://paper-api.alpaca.markets.evil.example"),
    ("ALPACA_BASE_URL", "https://paper-api.alpaca.markets/path"),
    ("ALPACA_API_KEY", ""), ("ALPACA_SECRET_KEY", ""),
])
def test_unsafe_broker_configuration_refused_before_requests(scenario, monkeypatch, field, value):
    monkeypatch.setattr(config, field, value)
    monkeypatch.setattr(config, "ALPACA_ALLOW_LIVE", True)
    with pytest.raises(repair.RepairError):
        run(scenario, apply=True)
    assert not scenario[1].calls and len(rows(scenario[0])) == 1


@pytest.mark.parametrize("mutation", [
    lambda broker: broker.orders[PARTIAL].update(status="pending_cancel"),
    lambda broker: broker.orders[PARTIAL].update(filled_qty="0"),
    lambda broker: broker.orders[PARTIAL].update(filled_qty="NaN"),
    lambda broker: broker.orders[PARTIAL].update(symbol="OTHER"),
    lambda broker: broker.orders[PARTIAL].update(filled_at=None),
    lambda broker: broker.orders[PARTIAL]["legs"][0].update(stop_price="500"),
    lambda broker: broker.orders[RECORDED].update(filled_avg_price="450"),
    lambda broker: broker.orders[RECORDED].update(filled_at="2026-09-05T13:41:49Z"),
    lambda broker: broker.orders[EXIT].update(filled_qty="2", qty="2"),
    lambda broker: broker.orders[EXIT].update(status="canceled"),
    lambda broker: broker.orders[EXIT].update(filled_at="2026-09-03T13:41:49Z"),
    lambda broker: broker.orders[EXIT].update(filled_avg_price="Infinity"),
    lambda broker: setattr(broker, "positions", [{"symbol": "AMAT", "qty": "1"}]),
    lambda broker: broker.orders.update({EXTRA: order(EXTRA, "buy", 1, 450, "2026-09-19T13:35:00Z")}),
    lambda broker: broker.orders.update({EXTRA: order(EXTRA, "sell", 1, None, None, status="new", filled_qty="0")}),
    lambda broker: setattr(broker, "history", [broker.orders[PARTIAL]] * 500),
])
def test_incomplete_or_ambiguous_broker_evidence_never_writes(scenario, mutation):
    path, broker = scenario
    before = rows(path)
    mutation(broker)
    with pytest.raises(repair.RepairError):
        run(scenario, apply=True)
    assert rows(path) == before and repair.AUDIT_TABLE not in tables(path)
    assert not list(path.parent.glob("*.bak"))


def test_nested_and_flat_duplicate_legs_are_not_double_counted(scenario):
    _, broker = scenario
    broker.history = list(broker.orders.values()) + broker.orders[PARTIAL]["legs"]
    assert run(scenario)["allocation"]["actual_exit_quantity"] == 3


@pytest.mark.parametrize("other_exit", [None, "2026-09-18T19:45:30.802210Z"])
def test_existing_or_overlapping_missing_share_cannot_be_imported_twice(scenario, other_exit):
    path, _ = scenario
    with sqlite3.connect(path) as conn:
        conn.execute("""INSERT INTO trades (ticker,asset_type,entry_time,exit_time,entry_price,
            quantity,stop_loss,take_profit,strategy) VALUES
            ('AMAT','stock','2026-09-04T13:36:50.549291Z',?,452,1,407.69,588.88,'swing')""", (other_exit,))
    with pytest.raises(repair.RepairError, match="overlaps"):
        run(scenario, apply=True)
    assert all(row["exit_time"] is None for row in rows(path) if row["id"] == 128)


def test_pending_intent_refuses_repair(scenario):
    with sqlite3.connect(scenario[0]) as conn:
        conn.execute("CREATE TABLE pending_entries (client_order_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        conn.execute("INSERT INTO pending_entries VALUES ('pending','{}')")
    with pytest.raises(repair.RepairError, match="Pending"):
        run(scenario, apply=True)
    assert not scenario[1].calls


def test_stale_ledger_is_detected_under_apply_write_lock(scenario):
    path, broker = scenario

    def change_on_last_preview_read(endpoint):
        if endpoint == "/v2/positions":
            with sqlite3.connect(path) as conn:
                conn.execute("UPDATE trades SET stop_loss=409 WHERE id=128")

    broker.hook = change_on_last_preview_read
    with pytest.raises(repair.RepairError, match="Ledger changed"):
        run(scenario, apply=True)
    assert rows(path)[0]["exit_time"] is None
    assert not list(path.parent.glob("*.bak"))


def test_broker_is_rechecked_before_backup_or_apply(scenario):
    path, broker = scenario

    def change_second_snapshot(endpoint):
        if endpoint == "/v2/account" and sum(item[0] == endpoint for item in broker.calls) == 2:
            broker.orders[EXIT]["filled_avg_price"] = "439"

    broker.hook = change_second_snapshot
    with pytest.raises(repair.RepairError, match="Broker evidence changed"):
        run(scenario, apply=True)
    assert rows(path)[0]["exit_time"] is None
    assert not list(path.parent.glob("*.bak"))


def test_failure_rolls_back_both_trades_and_audit_but_retains_verified_backup(scenario):
    path, _ = scenario
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TRIGGER reject_close BEFORE UPDATE ON trades BEGIN
                        SELECT RAISE(ABORT,'test forced failure'); END""")
    before = rows(path)
    with pytest.raises(repair.RepairError, match="no repair transaction"):
        run(scenario, apply=True)
    assert rows(path) == before and repair.AUDIT_TABLE not in tables(path)
    backup, = path.parent.glob("*.bak")
    assert rows(backup) == before


def test_backup_failure_prevents_transaction_changes(scenario, monkeypatch):
    monkeypatch.setattr(repair, "_backup", lambda path: (_ for _ in ()).throw(repair.RepairError("backup failed")))
    with pytest.raises(repair.RepairError, match="backup failed"):
        run(scenario, apply=True)
    assert len(rows(scenario[0])) == 1 and rows(scenario[0])[0]["exit_time"] is None
    assert repair.AUDIT_TABLE not in tables(scenario[0])


def test_repair_rows_preserve_et_day_when_utc_execution_date_has_rolled_over(scenario):
    path, broker = scenario
    broker.orders[PARTIAL].update(submitted_at="2026-09-04T23:54:00Z",
                                 filled_at="2026-09-04T23:55:00Z")
    broker.orders[RECORDED].update(submitted_at="2026-09-05T00:00:00Z",
                                  filled_at="2026-09-05T00:01:00Z")
    broker.orders[EXIT].update(submitted_at="2026-09-05T00:09:00Z",
                              filled_at="2026-09-05T00:10:00Z")
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE trades SET entry_time='2026-09-04T20:01:01-04:00' WHERE id=128")
    run(scenario, apply=True)
    original, recovered = rows(path)
    assert recovered["entry_time"] == "2026-09-04T19:55:00-04:00"
    assert original["exit_time"] == recovered["exit_time"] == "2026-09-04T20:10:00-04:00"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM trades WHERE exit_time LIKE '2026-09-04%'").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM trades WHERE exit_time LIKE '2026-09-05%'").fetchone()[0] == 0


def test_silent_trigger_changes_cannot_be_audited_as_successful_repair(scenario):
    path, _ = scenario
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TRIGGER alter_recovered AFTER INSERT ON trades
                        WHEN NEW.strategy='recovered' BEGIN
                        UPDATE trades SET quantity=99 WHERE id=NEW.id; END""")
    before = rows(path)
    with pytest.raises(repair.RepairError, match="Stored trade values differ"):
        run(scenario, apply=True)
    assert rows(path) == before and repair.AUDIT_TABLE not in tables(path)


def test_modified_audited_rows_are_not_silently_treated_as_idempotent(scenario):
    run(scenario, apply=True)
    with sqlite3.connect(scenario[0]) as conn:
        conn.execute("UPDATE trades SET pnl=999 WHERE id=128")
    with pytest.raises(repair.RepairError, match="changed after"):
        run(scenario, apply=True)


def test_one_sell_fee_cap_is_allocated_once_across_both_rows(scenario, monkeypatch):
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", 0)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_PER_SHARE", 2)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_CAP", 3)
    plan = run(scenario)
    assert plan["allocation"]["estimated_regulatory_fee"] == 3
    assert plan["allocation"]["net_pnl"] == pytest.approx(-44.44)
    assert plan["original_after"]["exit_price"] == plan["recovered_trade"]["exit_price"] == 437.52


def test_explicit_existing_target_required_and_missing_path_is_not_created(scenario):
    path, broker = scenario
    missing = path.with_name("missing.db")
    with pytest.raises(repair.RepairError, match="already exist"):
        repair.reconcile(missing, 128, PARTIAL, EXIT, client=broker, apply=True)
    assert not missing.exists()
    with pytest.raises(repair.RepairError, match="does not exist"):
        repair.reconcile(path, 999, PARTIAL, EXIT, client=broker, apply=True)
    with pytest.raises(repair.RepairError, match="UUID"):
        repair.reconcile(path, 128, "../orders", EXIT, client=broker, apply=True)
    assert not broker.calls


def test_read_only_http_client_uses_get_without_redirects_or_sensitive_errors(scenario, monkeypatch):
    calls = []

    class Session:
        def __init__(self):
            self.headers = {}

        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            return type("Response", (), {"status_code": 403, "text": "fake-secret private-account-identity"})()

    monkeypatch.setattr(repair.requests, "Session", Session)
    client = repair.ReadOnlyAlpaca()
    with pytest.raises(repair.RepairError, match="HTTP 403") as error:
        client.get("/v2/account")
    assert "fake-secret" not in str(error.value)
    assert calls == [(repair.PAPER_ENDPOINT + "/v2/account", {"params": None, "timeout": 15, "allow_redirects": False})]


def test_cli_requires_all_explicit_targets_and_defaults_to_preview(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        repair.main([])
    captured = {}

    def fake(*args, **kwargs):
        captured.update(kwargs)
        return {"status": "preview"}

    monkeypatch.setattr(repair, "reconcile", fake)
    assert repair.main(["--db", "some.db", "--trade-id", "128", "--entry-order-id", PARTIAL,
                        "--exit-order-id", EXIT]) == 0
    assert captured == {"apply": False}
    assert json.loads(capsys.readouterr().out)["status"] == "preview"
