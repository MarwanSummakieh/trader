#!/usr/bin/env python3
"""Preview or repair one proven legacy Alpaca partial-entry omission.

Run inside the stock container against its actual persistent database. Stop the
stock bot before applying; the repair also takes a SQLite write lock, verifies
the evidence again, and backs up the database before one atomic transaction.
The default is read-only. This tool only sends GET requests to Alpaca paper.

    python reconcile_account.py --db /app/data/ledger.db --trade-id 128 \
        --entry-order-id OMITTED_PARTIAL_BUY_UUID --exit-order-id FULL_SELL_UUID

Review the JSON preview, then repeat with --apply. Existing entry metadata is
preserved. The missing entry becomes a separate closed historical row. Stock
regulatory fees use the configured estimate, recorded in the immutable audit;
broker execution prices are never subjected to simulated slippage again.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytz
import requests

import config


class RepairError(ValueError):
    """Evidence is incomplete, ambiguous, stale, or unsafe to apply."""


PAPER_ENDPOINT = "https://paper-api.alpaca.markets"
AUDIT_TABLE = "account_reconciliation_audit"
ET = pytz.timezone("America/New_York")
TERMINAL = {"filled", "canceled", "expired", "rejected", "replaced"}
ORDER_FIELDS = ("id", "symbol", "asset_class", "side", "type", "status", "qty",
                "filled_qty", "filled_avg_price", "submitted_at", "filled_at",
                "canceled_at", "expired_at", "limit_price", "stop_price")
REQUIRED_COLUMNS = {"id", "ticker", "asset_type", "entry_time", "exit_time",
                    "entry_price", "exit_price", "quantity", "stop_loss",
                    "take_profit", "pnl", "pnl_pct", "exit_reason", "signals",
                    "strategy"}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _number(value, name, *, positive=False):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise RepairError(f"Invalid {name}") from None
    if not result.is_finite() or result < 0 or (positive and result <= 0):
        raise RepairError(f"Invalid {name}")
    return result


def _time(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError):
        raise RepairError("Missing or invalid execution timestamp") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise RepairError("Execution timestamps must include a timezone")
    return result.astimezone(timezone.utc)


def _stamp(value):
    # Ledger daily stats select ET dates by timestamp prefix.
    return _time(value).astimezone(ET).isoformat()


def _order_id(value):
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise RepairError("Order IDs must be valid Alpaca UUIDs") from None


def _paper_config():
    endpoint = config.ALPACA_BASE_URL.rstrip("/")
    parsed = urlsplit(endpoint)
    if config.BROKER != "alpaca":
        raise RepairError("Repair requires BROKER=alpaca")
    if endpoint != PAPER_ENDPOINT or parsed.username or parsed.password:
        raise RepairError("Historical repair supports only the exact Alpaca paper endpoint")
    if not config.ALPACA_API_KEY or not config.ALPACA_SECRET_KEY:
        raise RepairError("Alpaca paper credentials are not configured")


class ReadOnlyAlpaca:
    """Deliberately exposes GET only, with no broker execution methods."""

    def __init__(self):
        _paper_config()
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": config.ALPACA_API_KEY,
                                     "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY})

    def get(self, path, params=None):
        try:
            response = self.session.get(PAPER_ENDPOINT + path, params=params,
                                        timeout=15, allow_redirects=False)
            if response.status_code != 200:
                raise RepairError(f"Read-only Alpaca request failed (HTTP {response.status_code})")
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            if isinstance(exc, RepairError):
                raise
            raise RepairError("Read-only Alpaca request failed; no repair is safe") from None


def _connect(path, mode="ro"):
    connection = sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def _snapshot(connection, trade_id):
    columns = [dict(row) for row in connection.execute("PRAGMA table_info(trades)")]
    names = {row["name"] for row in columns}
    if not REQUIRED_COLUMNS <= names:
        raise RepairError("Ledger schema is missing required trade columns")
    known = REQUIRED_COLUMNS | {"initial_risk", "requires_liquidation", "entry_fee",
                                "exit_fee", "crypto_fee_pct"}
    if any(row["name"] not in known and row["notnull"] and row["dflt_value"] is None
           and not row["pk"] for row in columns):
        raise RepairError("Ledger contains an unsupported required trade column")
    row = connection.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
    if row is None:
        raise RepairError("Requested trade does not exist in this database")
    row = dict(row)
    tables = {item[0] for item in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    pending = (connection.execute("SELECT COUNT(*) FROM pending_entries").fetchone()[0]
               if "pending_entries" in tables else 0)
    if pending:
        raise RepairError("Pending broker entries must be resolved before historical repair")
    trades = [dict(item) for item in connection.execute(
        "SELECT * FROM trades WHERE ticker=? ORDER BY id", (row["ticker"],))]
    audits = ([dict(item) for item in connection.execute(f"SELECT * FROM {AUDIT_TABLE}")]
              if AUDIT_TABLE in tables else [])
    return {"columns": columns, "trade": row, "ticker_trades": trades, "audits": audits}


def _flatten(orders):
    """Nested/flat history can repeat the same legs; count each order once."""
    found = {}

    def add(order):
        if not isinstance(order, dict):
            raise RepairError("Malformed broker order history")
        order_id = _order_id(order.get("id"))
        item = {key: order.get(key) for key in ORDER_FIELDS}
        item["id"] = order_id
        if order_id in found and found[order_id] != item:
            raise RepairError("Order history contains conflicting versions of an execution")
        found[order_id] = item
        legs = order.get("legs") or []
        if not isinstance(legs, list):
            raise RepairError("Malformed broker bracket legs")
        for leg in legs:
            add(leg)

    for order in orders:
        add(order)
    return found


def _evidence(client, row, entry_id, exit_id):
    account = client.get("/v2/account")
    if not isinstance(account, dict) or account.get("status") != "ACTIVE" or not account.get("id"):
        raise RepairError("A verifiable active paper account is required")
    omitted = client.get(f"/v2/orders/{entry_id}", {"nested": "true"})
    exit_order = client.get(f"/v2/orders/{exit_id}", {"nested": "true"})
    if not isinstance(omitted, dict) or not isinstance(exit_order, dict):
        raise RepairError("Requested broker evidence is unavailable")
    if omitted.get("id") != entry_id or exit_order.get("id") != exit_id:
        raise RepairError("Broker returned a different requested order ID")
    ticker = row["ticker"]
    if omitted.get("symbol") != ticker or exit_order.get("symbol") != ticker:
        raise RepairError("Requested orders do not match the ledger ticker")
    if omitted.get("side") != "buy" or omitted.get("status") not in {"canceled", "expired"}:
        raise RepairError("Omitted entry must be a terminal canceled/expired partial buy")
    partial_qty = _number(omitted.get("filled_qty"), "partial entry quantity", positive=True)
    requested = _number(omitted.get("qty"), "requested entry quantity", positive=True)
    if partial_qty >= requested:
        raise RepairError("Omitted entry is not a partially executed order")
    if exit_order.get("side") != "sell" or exit_order.get("status") != "filled":
        raise RepairError("Exit must be a terminal fully filled sell")
    if _number(exit_order.get("qty"), "requested exit quantity", positive=True) != _number(
            exit_order.get("filled_qty"), "exit quantity", positive=True):
        raise RepairError("Exit quantity is not fully executed")
    if _time(omitted.get("submitted_at")) > _time(omitted.get("filled_at")):
        raise RepairError("Entry fill precedes submission")
    after = (_time(omitted["submitted_at"]) - timedelta(seconds=1)).isoformat()
    history = client.get("/v2/orders", {"status": "all", "symbols": ticker,
                                         "after": after, "direction": "asc",
                                         "limit": 500, "nested": "true"})
    if not isinstance(history, list) or len(history) >= 500:
        raise RepairError("Broker history is unavailable or truncated")
    flat = _flatten(history)
    direct = _flatten([omitted, exit_order])
    for order_id, order in direct.items():
        if flat.get(order_id) != order:
            raise RepairError("Requested evidence is absent or stale in broker history")
    fills = []
    for order in flat.values():
        if order["symbol"] != ticker or order.get("asset_class") not in {None, "us_equity"}:
            raise RepairError("History contains an unexpected symbol or asset class")
        if order["status"] not in TERMINAL:
            raise RepairError("Ticker has a nonterminal broker order; stop the stock bot first")
        quantity = _number(order["filled_qty"], "history executed quantity")
        if quantity:
            _number(order["filled_avg_price"], "execution price", positive=True)
            if _time(order["submitted_at"]) > _time(order["filled_at"]):
                raise RepairError("Execution precedes order submission")
            if order["status"] not in {"filled", "canceled", "expired"}:
                raise RepairError("Unsupported executed terminal order status")
            fills.append(order)
    ledger_qty = _number(row["quantity"], "ledger quantity", positive=True)
    ledger_price = _number(row["entry_price"], "ledger entry price", positive=True)
    candidates = [order for order in fills
                  if order["id"] != entry_id and order["side"] == "buy"
                  and order["status"] == "filled"
                  and _number(order["filled_qty"], "entry quantity") == ledger_qty
                  and abs(_number(order["filled_avg_price"], "entry price") - ledger_price) <= Decimal("0.000001")
                  and abs((_time(row["entry_time"]) - _time(order["filled_at"])).total_seconds()) <= 120]
    if len(candidates) != 1:
        raise RepairError("Cannot uniquely match the ledger entry to an actual broker buy fill")
    recorded = candidates[0]
    if {order["id"] for order in fills} != {entry_id, recorded["id"], exit_id}:
        raise RepairError("Additional executions make this historical cycle ambiguous")
    if not (_time(omitted["filled_at"]) < _time(recorded["filled_at"]) < _time(exit_order["filled_at"])):
        raise RepairError("Entry/exit executions are not chronologically ordered")
    if ledger_qty + partial_qty != _number(exit_order["filled_qty"], "exit quantity"):
        raise RepairError("Actual exit quantity does not equal both actual entry quantities")
    if ledger_qty != _number(recorded["qty"], "recorded entry requested quantity"):
        raise RepairError("The ledger entry itself was not fully executed")
    positions = client.get("/v2/positions")
    if not isinstance(positions, list) or any(not isinstance(item, dict) or not item.get("symbol") for item in positions):
        raise RepairError("Broker positions cannot be verified")
    if any(item["symbol"] == ticker for item in positions):
        raise RepairError("Broker still holds this ticker; repair requires a flat broker position")
    return {"account_fingerprint": hashlib.sha256(str(account["id"]).encode()).hexdigest(),
            "endpoint": PAPER_ENDPOINT, "omitted_entry": flat[entry_id],
            "recorded_entry": recorded, "exit": flat[exit_id],
            "history": sorted(flat.values(), key=lambda item: item["id"]),
            "omitted_bracket_legs": [direct[leg["id"]] for leg in omitted.get("legs") or []]}


def _build_plan(snapshot, evidence):
    row = snapshot["trade"]
    entry, recorded, exit_order = (evidence[key] for key in ("omitted_entry", "recorded_entry", "exit"))
    ids = {entry["id"], recorded["id"], exit_order["id"]}
    evidence_hash = _hash(evidence)
    for audit in snapshot["audits"]:
        used = {audit["entry_order_id"], audit["recorded_entry_order_id"], audit["exit_order_id"]}
        if audit["original_trade_id"] == row["id"] or ids & used:
            if (audit["original_trade_id"] != row["id"] or used != ids
                    or audit["evidence_hash"] != evidence_hash):
                raise RepairError("An audit already uses conflicting trade or broker execution evidence")
            after = json.loads(audit["after_json"])
            current = {str(item["id"]): item for item in snapshot["ticker_trades"]}
            if any(current.get(str(item["id"])) != item for item in after):
                raise RepairError("Previously repaired rows changed after the immutable audit")
            return {"status": "already_applied", "trade_id": row["id"],
                    "recovered_trade_id": audit["recovered_trade_id"],
                    "repair_id": audit["repair_id"], "evidence_hash": evidence_hash}
    if row["asset_type"] != "stock" or row["exit_time"] is not None:
        raise RepairError("Target must be an open stock ledger trade")
    if any(row.get(key) is not None for key in ("exit_price", "pnl", "pnl_pct", "exit_reason")):
        raise RepairError("Open trade contains inconsistent existing exit values")
    if any(_number(row.get(key, 0), key) for key in ("entry_fee", "exit_fee", "crypto_fee_pct")):
        raise RepairError("Stock trade has unsupported explicit commission fields")
    start, end = _time(entry["filled_at"]), _time(exit_order["filled_at"])
    for other in snapshot["ticker_trades"]:
        if other["id"] == row["id"]:
            continue
        if any(order_id in str(other.get("signals") or "") for order_id in ids):
            raise RepairError("Another trade already references this broker evidence")
        if other["exit_time"] is None or (_time(other["entry_time"]) <= end and _time(other["exit_time"]) >= start):
            raise RepairError("Another ledger trade overlaps this ticker's historical cycle")
    legs = evidence["omitted_bracket_legs"]
    stops = [leg for leg in legs if leg["side"] == "sell" and leg["type"] == "stop"]
    targets = [leg for leg in legs if leg["side"] == "sell" and leg["type"] == "limit"]
    if len(stops) != 1 or len(targets) != 1 or len(legs) != 2:
        raise RepairError("Missing entry must have uniquely verifiable original bracket levels")
    entry_price = _number(entry["filled_avg_price"], "partial entry price", positive=True)
    stop = _number(stops[0]["stop_price"], "original stop", positive=True)
    target = _number(targets[0]["limit_price"], "original target", positive=True)
    if not stop < entry_price < target or any(_number(leg["filled_qty"], "bracket executed quantity") for leg in legs):
        raise RepairError("Original bracket levels or executions are inconsistent")
    price = _number(exit_order["filled_avg_price"], "exit price", positive=True)
    total_qty = _number(exit_order["filled_qty"], "exit quantity", positive=True)
    sec = _number(config.ALPACA_SEC_FEE_RATE, "estimated SEC fee rate")
    taf = _number(config.ALPACA_FINRA_TAF_PER_SHARE, "estimated FINRA rate")
    cap = _number(config.ALPACA_FINRA_TAF_CAP, "estimated FINRA cap")
    if sec >= 1:
        raise RepairError("Estimated SEC fee rate must be below one")
    total_fee = price * total_qty * sec + min(total_qty * taf, cap)
    net_price = price - total_fee / total_qty
    if net_price <= 0:
        raise RepairError("Estimated fees exceed actual proceeds")

    def close_fields(buy_price, quantity):
        return {"exit_time": _stamp(exit_order["filled_at"]), "exit_price": float(net_price),
                "pnl": float((net_price - buy_price) * quantity),
                "pnl_pct": float((net_price / buy_price - 1) * 100),
                "exit_reason": "broker_reconciliation"}

    original_after = {**row, **close_fields(_number(row["entry_price"], "entry price"),
                                           _number(row["quantity"], "quantity"))}
    recovered = {"ticker": row["ticker"], "asset_type": "stock",
                 "entry_time": _stamp(entry["filled_at"]), "entry_price": float(entry_price),
                 "quantity": float(_number(entry["filled_qty"], "partial quantity")),
                 "stop_loss": float(stop), "take_profit": float(target),
                 "strategy": "recovered",
                 "signals": _json(["Recovered legacy Alpaca partial entry; original signal/strategy unknown",
                                    f"entry_order_id={entry['id']}", f"exit_order_id={exit_order['id']}",
                                    "Canceled bracket levels record original intent, not active protection"]),
                 **close_fields(entry_price, _number(entry["filled_qty"], "partial quantity"))}
    optional = {"initial_risk": float(entry_price - stop), "requires_liquidation": 0,
                "entry_fee": 0.0, "exit_fee": 0.0, "crypto_fee_pct": 0.0}
    names = {item["name"] for item in snapshot["columns"]}
    recovered.update({key: value for key, value in optional.items() if key in names})
    return {"status": "preview", "trade_id": row["id"], "ticker": row["ticker"],
            "evidence_hash": evidence_hash, "account_fingerprint": evidence["account_fingerprint"],
            "entry_order_id": entry["id"], "recorded_entry_order_id": recorded["id"],
            "exit_order_id": exit_order["id"], "before": row,
            "original_after": original_after, "recovered_trade": recovered,
            "allocation": {"existing_quantity": row["quantity"], "recovered_quantity": recovered["quantity"],
                           "actual_exit_quantity": float(total_qty), "actual_gross_exit_price": float(price),
                           "gross_pnl": float((price - _number(row["entry_price"], "entry price")) *
                                              _number(row["quantity"], "quantity") +
                                              (price - entry_price) * _number(entry["filled_qty"], "partial quantity")),
                           "estimated_regulatory_fee": float(total_fee),
                           "net_pnl": original_after["pnl"] + recovered["pnl"]},
            "fee_model": {"source": "configured estimate; actual broker fees not fetched",
                          "sec_rate": float(sec), "taf_per_share": float(taf), "taf_cap": float(cap),
                          "allocation": "proportional to shares across this one actual sell",
                          "stock_storage": "fee folded into exit_price; explicit crypto fee fields remain zero"}}


def _backup(path):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = path.with_name(f"{path.name}.reconcile-{stamp}-{uuid4().hex[:8]}.bak")
    with destination.open("xb"):
        pass
    try:
        with closing(_connect(path)) as source, closing(sqlite3.connect(destination)) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RepairError("Database backup failed integrity verification")
    except (OSError, sqlite3.Error):
        raise RepairError("Database backup failed; no repair was applied") from None
    return destination


def _create_audit(connection):
    connection.execute(f"""CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
        repair_id TEXT PRIMARY KEY, original_trade_id INTEGER NOT NULL UNIQUE,
        recovered_trade_id INTEGER NOT NULL UNIQUE, entry_order_id TEXT NOT NULL UNIQUE,
        recorded_entry_order_id TEXT NOT NULL UNIQUE, exit_order_id TEXT NOT NULL UNIQUE,
        evidence_hash TEXT NOT NULL, applied_at TEXT NOT NULL, backup_path TEXT NOT NULL,
        before_json TEXT NOT NULL, after_json TEXT NOT NULL, manifest_json TEXT NOT NULL)""")
    for operation in ("UPDATE", "DELETE"):
        connection.execute(f"""CREATE TRIGGER IF NOT EXISTS {AUDIT_TABLE}_no_{operation.lower()}
            BEFORE {operation} ON {AUDIT_TABLE} BEGIN
            SELECT RAISE(ABORT, 'Historical reconciliation audit is immutable'); END""")


def reconcile(db_path, trade_id, entry_order_id, exit_order_id, *, apply=False, client=None):
    """Return JSON-safe preview/result. Only apply=True permits any DB writes."""
    _paper_config()
    entry_id, exit_id = _order_id(entry_order_id), _order_id(exit_order_id)
    if entry_id == exit_id or trade_id <= 0:
        raise RepairError("Distinct order IDs and a positive trade ID are required")
    try:
        path = Path(db_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise RepairError("Explicit database path must already exist") from None
    if not path.is_file():
        raise RepairError("Explicit database path must be an existing file")
    client = client or ReadOnlyAlpaca()
    try:
        with closing(_connect(path)) as connection:
            snapshot = _snapshot(connection, trade_id)
        evidence = _evidence(client, snapshot["trade"], entry_id, exit_id)
        plan = _build_plan(snapshot, evidence)
        plan["database"] = str(path)
        if not apply or plan["status"] == "already_applied":
            return plan
        with closing(_connect(path, "rw")) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current = _snapshot(connection, trade_id)
                if current != snapshot:
                    raise RepairError("Ledger changed during preview; rerun before applying")
                fresh = _evidence(client, current["trade"], entry_id, exit_id)
                if _hash(fresh) != plan["evidence_hash"]:
                    raise RepairError("Broker evidence changed during preview; no repair applied")
                if _build_plan(current, fresh) != {key: value for key, value in plan.items() if key != "database"}:
                    raise RepairError("Repair inputs changed during preview")
                backup_path = _backup(path)
                _create_audit(connection)
                recovered = plan["recovered_trade"]
                names = list(recovered)
                cursor = connection.execute(
                    f"INSERT INTO trades ({','.join(names)}) VALUES ({','.join('?' for _ in names)})",
                    [recovered[key] for key in names])
                recovered_id = cursor.lastrowid
                after = plan["original_after"]
                cursor = connection.execute("""UPDATE trades SET exit_time=?, exit_price=?, pnl=?,
                    pnl_pct=?, exit_reason=? WHERE id=? AND exit_time IS NULL""",
                    [after[key] for key in ("exit_time", "exit_price", "pnl", "pnl_pct", "exit_reason")] + [trade_id])
                if cursor.rowcount != 1:
                    raise RepairError("Target trade changed before close allocation")
                actual_after = [dict(connection.execute("SELECT * FROM trades WHERE id=?", (key,)).fetchone())
                                for key in (trade_id, recovered_id)]
                if (actual_after[0] != after or any(actual_after[1].get(key) != value
                                                   for key, value in recovered.items())):
                    raise RepairError("Stored trade values differ from the verified repair plan")
                repair_id = _hash([evidence["account_fingerprint"], trade_id, entry_id, exit_id])
                connection.execute(f"INSERT INTO {AUDIT_TABLE} VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (repair_id, trade_id, recovered_id, entry_id, plan["recorded_entry_order_id"], exit_id,
                     plan["evidence_hash"], datetime.now(timezone.utc).isoformat(), str(backup_path),
                     _json(plan["before"]), _json(actual_after), _json({"plan": plan, "broker_evidence": evidence})))
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return {**plan, "status": "applied", "recovered_trade_id": recovered_id,
                "repair_id": repair_id, "backup_path": str(backup_path)}
    except sqlite3.Error:
        raise RepairError("Ledger operation failed; no repair transaction was committed") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", required=True, help="explicit deployed stock ledger path (must exist)")
    parser.add_argument("--trade-id", required=True, type=int, help="existing open ledger trade to preserve")
    parser.add_argument("--entry-order-id", required=True, help="omitted canceled partial buy order UUID")
    parser.add_argument("--exit-order-id", required=True, help="actual fully filled liquidation order UUID")
    parser.add_argument("--apply", action="store_true", help="apply the verified preview atomically after backing up; stop stock bot first")
    args = parser.parse_args(argv)
    try:
        result = reconcile(args.db, args.trade_id, args.entry_order_id, args.exit_order_id, apply=args.apply)
    except RepairError as exc:
        print(json.dumps({"status": "refused", "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
