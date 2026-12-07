"""Read-only views of the separate ETF execution book and Alpaca paper account.

Neither importing this module nor serving a request creates a database, submits
an order, reconciles fills, or reads the old intraday ledger.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
import threading
import time

import pytz
from fastapi import APIRouter

import config
from .strategies import INCOME_UNIVERSE, ROTATION_UNIVERSE, TACTICAL_UNIVERSE

ET = pytz.timezone("America/New_York")
# Issues that mean the broker and the sleeve's own records may disagree. Any
# other issue (a paused runner, an order in flight, a stale heartbeat, an
# account restriction) leaves the records matched and only holds trading.
RECONCILIATION_ISSUES = frozenset({
    "execution_book_unavailable", "account_identity_mismatch", "quantity_mismatch",
    "cost_basis_mismatch", "strategy_valuation_unavailable", "untracked_broker_order",
})


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite execution book or account number")
    return number


def _stamp(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Execution timestamps must include their timezone")
    return parsed.astimezone(ET)


def _public_news(value):
    """Expose only the provider's public evidence schema, never extra config."""
    if not isinstance(value, dict):
        return None
    result = {key: value[key] for key in ("available", "allow_buys", "state", "fetched_at", "expires_at",
                                        "reason", "policy_version", "policy")
              if key in value and isinstance(value[key], (str, bool))}
    result["sources"] = [{key: row[key] for key in ("source", "available", "latest_article_at", "error", "note")
                          if key in row and isinstance(row[key], (str, bool, type(None)))}
                         for row in value.get("sources", [])[:10] if isinstance(row, dict)]
    for group in ("headlines", "risk_events"):
        result[group] = []
        for row in value.get(group, [])[:30]:
            if not isinstance(row, dict):
                continue
            item = {key: row[key][:2048] for key in ("id", "headline", "url", "source", "published_at")
                    if isinstance(row.get(key), str)}
            for key in ("symbols", "risk_tags"):
                if isinstance(row.get(key), list):
                    item[key] = [entry[:100] for entry in row[key][:30] if isinstance(entry, str)]
            result[group].append(item)
    return result


def _public_tree(value, depth=0):
    """Copy plain JSON data with bounded size; the heartbeat is written by another process."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value[:300]
    if depth >= 4:
        return None
    if isinstance(value, dict):
        return {str(key)[:60]: _public_tree(item, depth + 1) for key, item in list(value.items())[:40]}
    if isinstance(value, list):
        return [_public_tree(item, depth + 1) for item in value[:40]]
    return None


def _public_income(value):
    """Numbers and labels only; the heartbeat is written by another process."""
    if not isinstance(value, dict):
        return None
    result = {}
    for key in ("received_gross", "withheld", "received_net", "projected_annual", "projected_monthly",
                "projected_yield_pct", "withholding_pct", "payments"):
        if isinstance(value.get(key), (int, float)) and not isinstance(value.get(key), bool) and math.isfinite(value[key]):
            result[key] = value[key]
    for key in ("source", "error"):
        if isinstance(value.get(key), str):
            result[key] = value[key][:300]
    rates = value.get("rates")
    if isinstance(rates, dict):
        result["rates"] = {
            symbol: {key: row[key] for key in ("per_share_12m", "payments_12m", "last_ex_date", "last_rate")
                     if isinstance(row.get(key), (int, float, str)) and not isinstance(row.get(key), bool)}
            for symbol, row in list(rates.items())[:30] if isinstance(symbol, str) and isinstance(row, dict)}
    return result


def read_book(path):
    """Read one consistent SQLite snapshot; even an absent file stays absent."""
    path = Path(path).resolve()
    empty = {"available": False, "error": None, "holdings": {}, "orders": [],
             "trades": [], "plan": None, "cash": None, "capital": None,
             "initial_capital": None, "realized_pnl": None, "account_id": None,
             "distributions": [], "income": 0.0}
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            meta = dict(db.execute("SELECT key,value FROM meta"))
            orders = [dict(row) for row in db.execute("SELECT * FROM orders ORDER BY rowid")]
            holdings = {row["symbol"]: {"qty": _number(row["qty"]),
                        "avg_entry_price": _number(row["avg_entry_price"])}
                        for row in db.execute("SELECT * FROM holdings WHERE qty > 0.00000001")}
            try:
                distributions = [dict(row) for row in db.execute(
                    "SELECT symbol, ex_date, qty, rate, gross, withheld, source FROM distributions ORDER BY ex_date, symbol")]
            except sqlite3.OperationalError:
                distributions = []  # a book written before the income release
            plan_row = db.execute("SELECT * FROM plans ORDER BY rowid DESC LIMIT 1").fetchone()
            plan = dict(plan_row) if plan_row else None
            if plan:
                plan["payload"] = json.loads(plan["payload"])
        initial = _number(meta["initial_capital"])
        if initial <= 0:
            raise ValueError("Invalid sleeve starting capital")
        cash, replay, trades = initial, {}, []
        for order in orders:
            symbol, side = order["symbol"], order["side"]
            qty, notional, fee = (_number(order[key]) for key in ("filled_qty", "filled_notional", "fee"))
            if (side not in ("buy", "sell") or min(qty, notional, fee) < 0
                    or qty > _number(order["qty"]) + 1e-7 or (qty == 0 and notional != 0)):
                raise ValueError("Invalid durable fill accounting")
            if not qty:
                continue
            _stamp(order["created_at"])
            _stamp(order["updated_at"])
            price = notional / qty
            if price <= 0:
                raise ValueError("Invalid filled execution price")
            held = replay.setdefault(symbol, {"qty": 0.0, "cost": 0.0, "entry_time": order["created_at"]})
            if side == "buy":
                if held["qty"] < 1e-8:
                    held["entry_time"] = order["created_at"]
                held["qty"] += qty
                held["cost"] += notional + fee
                cash -= notional + fee
            else:
                if qty > held["qty"] + 1e-7:
                    raise ValueError("Sell fill exceeds sleeve-owned shares")
                entry = held["cost"] / held["qty"]
                basis = entry * qty
                pnl = notional - fee - basis
                held["qty"] -= qty
                held["cost"] -= basis
                cash += notional - fee
                trades.append({"ticker": symbol, "asset_type": "stock", "quantity": qty,
                               "entry_price": entry, "exit_price": price, "pnl": pnl,
                               "pnl_pct": pnl / basis * 100, "exit_reason": "rotation",
                               "strategy": "monthly_rotation", "entry_time": held["entry_time"],
                               "exit_time": order["updated_at"], "client_order_id": order["client_order_id"],
                               "fee": fee, "fee_source": "estimated_regulatory", "source": "confirmed_broker_fills",
                               "timestamp_source": "durable_fill_observation"})
        replay_open = {s: h for s, h in replay.items() if h["qty"] > 1e-8}
        if set(replay_open) != set(holdings):
            raise ValueError("Holdings differ from durable fills")
        for symbol, held in replay_open.items():
            persisted = holdings[symbol]
            if (not math.isclose(held["qty"], persisted["qty"], abs_tol=1e-7, rel_tol=0)
                    or not math.isclose(held["cost"] / held["qty"], persisted["avg_entry_price"], abs_tol=.02, rel_tol=1e-5)):
                raise ValueError("Holdings cost or quantity differs from confirmed fills")
            persisted["entry_time"] = held["entry_time"]
        realized = sum(trade["pnl"] for trade in trades)
        income = 0.0
        for row in distributions:
            gross, withheld = _number(row["gross"]), _number(row["withheld"])
            if gross < 0 or not 0 <= withheld <= gross:
                raise ValueError("Invalid distribution accounting")
            income += gross - withheld
        cash += income
        return {"available": True, "error": None, "holdings": holdings, "orders": orders,
                "trades": trades, "plan": plan, "cash": cash, "initial_capital": initial,
                "capital": initial + realized + income, "realized_pnl": realized,
                "account_id": meta.get("account_id"), "distributions": distributions, "income": income}
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError, OverflowError):
        empty["error"] = "Rotation execution book is absent, unreadable, or inconsistent"
        return empty


class RotationDashboard:
    def __init__(self, db_path, broker=None, *, starting_capital=10_000.0):
        self.db_path = Path(db_path)
        self.broker = broker
        self.starting_capital = starting_capital
        self._lock = threading.RLock()
        self._cached = None
        self._cached_at = 0.0

    def _broker_snapshot(self):
        with self._lock:
            if self._cached is not None and time.monotonic() - self._cached_at < 5:
                return self._cached
            result = {"available": False, "mode": "paper", "account": None, "positions": [],
                      "orders": [], "clock": None, "fetched_at": datetime.now(timezone.utc).isoformat(),
                      "error": "Paper broker is unavailable or not configured"}
            try:
                # Do not query a live endpoint even when an environment was misconfigured.
                if (self.broker is None or getattr(self.broker, "mode", None) != "paper"
                        or getattr(self.broker, "base_url", "").rstrip("/") != "https://paper-api.alpaca.markets"):
                    raise ValueError("Paper-only dashboard")
                raw = self.broker.snapshot()
                if not raw.get("available") or raw.get("mode") != "paper":
                    raise ValueError("Unavailable snapshot")
                account = raw["account"]
                normalized = {key: _number(account[key]) for key in ("equity", "cash", "buying_power")}
                for key in ("portfolio_value", "last_equity", "long_market_value", "short_market_value"):
                    normalized[key] = _number(account[key]) if account.get(key) is not None else None
                for key in ("currency", "status", "trading_blocked", "account_blocked", "trade_suspended_by_user"):
                    normalized[key] = account.get(key)
                positions = []
                for position in raw["positions"]:
                    item = {"symbol": position["symbol"], "side": position.get("side")}
                    for key in ("qty", "avg_entry_price"):
                        item[key] = _number(position[key])
                    if not isinstance(item["symbol"], str) or not item["symbol"] or not item["qty"] or item["avg_entry_price"] <= 0:
                        raise ValueError("Invalid broker position")
                    for key in ("current_price", "market_value", "unrealized_pl", "cost_basis"):
                        item[key] = _number(position[key]) if position.get(key) is not None else None
                    positions.append(item)
                if len({p["symbol"] for p in positions}) != len(positions):
                    raise ValueError("Duplicate broker position")
                if not isinstance(raw["orders"], list) or len(raw["orders"]) >= 500:
                    raise ValueError("Incomplete open order observation")
                result.update(available=True, account=normalized, account_id=account.get("id"),
                              positions=positions, orders=raw["orders"], clock=raw.get("clock"),
                              fetched_at=raw.get("fetched_at", result["fetched_at"]), error=None)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                pass
            self._cached, self._cached_at = result, time.monotonic()
            return result

    def _heartbeat(self):
        try:
            with Path(str(self.db_path) + ".status.json").open(encoding="utf-8") as handle:
                value = json.load(handle)
            if not isinstance(value, dict):
                raise ValueError("Invalid heartbeat")
            # Only public operational fields can reach the browser.
            result = {key: value[key] for key in ("paper_execution_mode", "state", "error", "month", "selection") if key in value}
            result["income"] = _public_income(value.get("income"))
            result["market"] = _public_tree(value.get("market")) if isinstance(value.get("market"), dict) else None
            result["recent_events"] = [
                {key: str(row[key])[:300] if row.get(key) is not None else None for key in ("at", "state", "error")}
                for row in (value.get("recent_events") or [])[-12:] if isinstance(row, dict)]
            result["observed_at"] = value.get("observed_at_utc", value.get("observed_at"))
            result["observed_at_utc"] = result["observed_at"]
            if isinstance(value.get("config"), dict):
                result["config"] = {key: val for key, val in value["config"].items() if key in
                                    ("lookback_months", "top_n", "position_cap_pct", "starting_capital", "allocation_capital", "start_date")}
            if isinstance(value.get("profile"), dict):
                result["profile"] = {key: val for key, val in value["profile"].items() if key in
                                     ("months", "top_n", "position_cap", "capital", "strategy", "income_profile",
                                      "tactical_leverage", "tactical_short")}
            if isinstance(value.get("news"), dict):
                result["news"] = _public_news(value["news"])
            return result
        except (OSError, ValueError, TypeError):
            return {}

    def view(self):
        book, snapshot, runtime = read_book(self.db_path), self._broker_snapshot(), self._heartbeat()
        issues = []
        def issue(code, message, **values):
            issues.append({"code": code, "message": message, **values})
        if not book["available"]:
            issue("execution_book_unavailable", book["error"])
        if not snapshot["available"]:
            issue("broker_unavailable", snapshot["error"])
        positions = {p["symbol"]: p for p in snapshot["positions"]}
        owned = book["holdings"]
        universe = {"income": INCOME_UNIVERSE, "tactical": TACTICAL_UNIVERSE}.get(
            (runtime.get("profile") or {}).get("strategy"), ROTATION_UNIVERSE)
        matched, equity = set(), None
        if snapshot["available"] and book["available"]:
            if book["account_id"] and snapshot.get("account_id") != book["account_id"]:
                issue("account_identity_mismatch", "Execution book belongs to another paper account")
            for symbol in set(owned) | (set(positions) & set(universe)):
                held, actual = owned.get(symbol), positions.get(symbol)
                expected, quantity = held["qty"] if held else 0, actual["qty"] if actual else 0
                if not math.isclose(expected, quantity, abs_tol=1e-7, rel_tol=0) or (actual and actual["side"] != "long"):
                    issue("quantity_mismatch", "Paper broker shares differ from the rotation book", ticker=symbol,
                          ledger_qty=expected, broker_qty=quantity)
                elif actual and held and not math.isclose(held["avg_entry_price"], actual["avg_entry_price"], abs_tol=.02, rel_tol=1e-5):
                    issue("cost_basis_mismatch", "Broker cost differs from confirmed rotation fills", ticker=symbol)
                elif actual and held:
                    matched.add(symbol)
            if set(owned) <= matched and all(positions[s]["current_price"] is not None for s in owned):
                equity = book["cash"] + sum(owned[s]["qty"] * positions[s]["current_price"] for s in owned)
            elif owned:
                issue("strategy_valuation_unavailable", "A matched broker mark is required to value the strategy sleeve")
            known = {o["client_order_id"] for o in book["orders"] if not o["terminal"]}
            for order in snapshot["orders"]:
                for observed in [order, *(order.get("legs") or [])]:
                    if observed.get("client_order_id") not in known:
                        issue("untracked_broker_order", "An open broker order is outside the rotation book", ticker=observed.get("symbol"))
            account = snapshot["account"]
            if (account.get("status") != "ACTIVE" or account.get("currency") not in (None, "USD")
                    or any(account.get(k) for k in ("trading_blocked", "account_blocked", "trade_suspended_by_user"))):
                issue("account_restricted", "Paper account has a trading restriction")
        pending = [o for o in book["orders"] if not o["terminal"]]
        if pending:
            issue("pending_execution", "A durable rotation order is awaiting reconciliation")
        try:
            heartbeat = _stamp(runtime.get("observed_at"))
            age = (datetime.now(ET) - heartbeat).total_seconds() if heartbeat else float("inf")
            if not -5 <= age <= 180:
                issue("runtime_stale", "Rotation runner heartbeat is missing or stale")
        except (ValueError, TypeError):
            issue("runtime_stale", "Rotation runner heartbeat is invalid")
        if runtime.get("state") in ("blocked", "error"):
            issue("execution_blocked", str(runtime.get("error") or "Rotation execution needs review"))
        available = 0.0
        if book["available"] and snapshot["available"]:
            available = max(0.0, min(book["cash"], snapshot["account"]["cash"], snapshot["account"]["equity"]))
        if not snapshot["available"]:
            account_status = "unavailable"
        elif any(item["code"] in RECONCILIATION_ISSUES for item in issues):
            account_status = "mismatch"
        else:
            account_status = "on_hold" if issues else "ok"
        account_view = {"source": "alpaca", "available": snapshot["available"],
                        "status": account_status,
                        "entry_blocked": bool(issues), "fetched_at": snapshot["fetched_at"], "mode": "paper",
                        "account": snapshot["account"], "positions": snapshot["positions"], "issues": issues,
                        "error": snapshot["error"], "ledger_capital": book["capital"], "ledger_equity": equity,
                        "broker_equity": snapshot["account"]["equity"] if snapshot["available"] else None,
                        "equity_difference": snapshot["account"]["equity"] - equity if snapshot["available"] and equity is not None else None,
                        "available_capital": available, "sizing_capital": equity,
                        "book_source": "rotation_execution", "unmanaged_positions": [s for s in positions if s not in owned]}
        return book, snapshot, runtime, matched, equity, account_view, pending

    def status(self):
        book, snapshot, runtime, matched, equity, account, pending = self.view()
        all_unrealized = (sum(p["unrealized_pl"] for p in snapshot["positions"])
                          if snapshot["available"] and all(p["unrealized_pl"] is not None for p in snapshot["positions"]) else None)
        try:
            observed = _stamp(runtime.get("observed_at")) if runtime.get("observed_at") else None
        except (ValueError, TypeError):
            observed = None
        clock = snapshot.get("clock") or {}
        profile = runtime.get("profile") or {}
        strategy = profile.get("strategy") or "monthly_rotation"
        name = {"income": f"Income ETFs ({profile.get('income_profile', 'steady')})",
                "tactical": f"Tactical {profile.get('tactical_leverage', 2)}x Nasdaq"
                            + (" with shorting" if profile.get("tactical_short") else "")}.get(strategy, "Monthly ETF rotation")
        income = {**(runtime.get("income") or {}), "received_net": book["income"],
                  "payments": len(book["distributions"]), "history": book["distributions"][-12:]}
        return {"version": config.VERSION, "time": datetime.now(ET).strftime("%H:%M:%S"), "timezone": "ET",
                "market_open": bool(clock.get("is_open")), "capital": book["capital"],
                "starting_capital": book["initial_capital"] or self.starting_capital,
                "capital_deployed": sum(h["qty"] * h["avg_entry_price"] for h in book["holdings"].values()),
                "available_capital": account["available_capital"], "unrealized_pnl": all_unrealized,
                "position_count": len(snapshot["positions"]) if snapshot["available"] else None,
                "ledger_position_count": len(book["holdings"]), "account": account,
                "equity": account["broker_equity"], "valuation_source": "alpaca",
                "pending_entry_count": len(pending), "entry_recovery_pending": bool(pending),
                "max_positions": getattr(config, "ROTATION_TOP_N", 3),
                "last_scan_time": observed.strftime("%H:%M") if observed else None,
                "strategy": strategy, "sleeve": True, "strategy_cash": book["cash"], "strategy_equity": equity,
                "strategy_realized_pnl": book["realized_pnl"], "strategy_income": income,
                "market": runtime.get("market"),
                "strategy_unrealized_pnl": equity - book["capital"] if equity is not None else None,
                "strategy_details": {"name": name, "book_available": book["available"],
                                     "plan": book["plan"], "runtime": runtime,
                                     "fee_source": "estimated_regulatory", "performance_source": "confirmed_broker_fills"}}

    def positions(self):
        book, snapshot, _, matched, _, _, _ = self.view()
        output = []
        for position in snapshot["positions"]:
            symbol = position["symbol"]
            held, owns = book["holdings"].get(symbol), symbol in matched
            basis = abs(position["qty"] * position["avg_entry_price"])
            entered = _stamp(held.get("entry_time")) if held else None
            output.append({"id": symbol if owns else None, "ticker": symbol, "asset_type": "stock",
                           "entry_price": position["avg_entry_price"], "current_price": position["current_price"],
                           "quantity": position["qty"], "market_value": position["market_value"],
                           "stop_loss": None, "take_profit": None, "unrealized_pnl": position["unrealized_pl"],
                           "unrealized_pnl_pct": position["unrealized_pl"] / basis * 100 if position["unrealized_pl"] is not None else None,
                           "entry_time": entered.strftime("%m-%d %H:%M") if entered else "—",
                           "strategy": "monthly_rotation" if owns else "unmanaged", "source": "alpaca",
                           "ledger_matched": owns, "managed": owns, "ownership": "rotation" if owns else "unmanaged"})
        return output

    def trades(self):
        output = []
        for trade in reversed(read_book(self.db_path)["trades"][-40:]):
            row = dict(trade)
            for field in ("entry_time", "exit_time"):
                row[field] = _stamp(row[field]).strftime("%m-%d %H:%M")
            output.append(row)
        return output

    def stats(self):
        book = read_book(self.db_path)
        trades = book["trades"]
        pnls = [t["pnl"] for t in trades]
        today = [t for t in trades if _stamp(t["exit_time"]).date() == datetime.now(ET).date()]
        return {"total_trades": len(trades), "win_rate": sum(p > 0 for p in pnls) / len(pnls) * 100 if pnls else 0.0,
                "total_pnl": sum(pnls), "avg_pnl_pct": sum(t["pnl_pct"] for t in trades) / len(trades) if trades else 0.0,
                "best_trade": max(pnls) if pnls else 0.0, "worst_trade": min(pnls) if pnls else 0.0,
                "available": book["available"], "source": "rotation_execution", "unit": "filled_sell_order",
                "fee_source": "estimated_regulatory",
                "today": {"total_pnl": sum(t["pnl"] for t in today), "total_trades": len(today),
                          "win_rate": sum(t["pnl"] > 0 for t in today) / len(today) * 100 if today else 0.0}}


def make_rotation_api(dashboard):
    router = APIRouter()
    router.add_api_route("/status", dashboard.status, methods=["GET"])
    router.add_api_route("/positions", dashboard.positions, methods=["GET"])
    router.add_api_route("/trades", dashboard.trades, methods=["GET"])
    router.add_api_route("/stats", dashboard.stats, methods=["GET"])
    # Monthly ranks are surfaced explicitly in strategy_details; intraday RSI
    # fields and scores would misrepresent this strategy.
    router.add_api_route("/scans", lambda: [], methods=["GET"])
    return router
