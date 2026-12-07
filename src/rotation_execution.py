"""Durable, long-only execution for a dedicated Alpaca *paper* ETF sleeve.

This book is intentionally separate from the intraday ledger. It never adopts
existing positions, borrows account buying power, or submits the same uncertain
intent twice. Whole-share IOC limit orders bound purchase cost; confirmed
partial fills are owned and the next invocation may submit only the remainder.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from types import MappingProxyType
from urllib.parse import urlsplit
import uuid
from zoneinfo import ZoneInfo

import requests
import config

from .fees import sell_regulatory_fee
from .strategies import ROTATION_UNIVERSE, SLEEVE_SYMBOLS


PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"
TERMINAL = {"filled", "canceled", "expired", "rejected"}
NONTERMINAL = {"new", "accepted", "pending_new", "partially_filled", "pending_cancel",
               "accepted_for_bidding", "stopped", "suspended", "calculated", "done_for_day"}


ET = ZoneInfo("America/New_York")
# IOC limits bound every fill price, so an older reference can only cause a
# missed fill, never a worse one. Fifteen minutes keeps thinly quoted ETFs
# tradable on the IEX-only feed that paper accounts receive.
REFERENCE_MAX_AGE_SECONDS = 900.0
DAILY_ATTEMPT_LIMIT = 20


class ExecutionBlocked(RuntimeError):
    """A fresh, complete observation is required before more orders."""


def reference_prices(quote, now, *, max_age_seconds=REFERENCE_MAX_AGE_SECONDS):
    """Return ``(bid, ask, source)`` for sizing and limits, or say exactly why not.

    A two-sided quote with a spread of at most 2% is preferred. Alpaca paper
    accounts only see IEX, where a quiet ETF can show an empty, one-sided or
    very wide book for long stretches; the last trade then stands in for
    both sides. Orders stay marketable IOC limits either way.
    """
    if not isinstance(quote, dict):
        raise ExecutionBlocked("No usable price: malformed quote response")
    symbol, problems = quote.get("symbol", "unknown"), []

    def age(stamp):
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timestamp lacks a timezone")
        return (now - parsed).total_seconds()

    def timely(seconds):
        # Five seconds of tolerance covers ordinary clock drift on the host.
        return -5 <= seconds <= max_age_seconds

    try:
        bid, ask = float(quote.get("bid")), float(quote.get("ask"))
        seconds = age(quote.get("timestamp"))
        if not (math.isfinite(bid) and math.isfinite(ask)) or bid <= 0 or ask <= 0:
            problems.append("quote is empty or one-sided")
        elif ask < bid:
            problems.append("quote is crossed")
        elif (ask - bid) / ask > .02:
            problems.append(f"quote spread {(ask - bid) / ask:.1%} exceeds 2%")
        elif not timely(seconds):
            problems.append(f"quote is {seconds:.0f}s old")
        else:
            return bid, ask, "quote"
    except (TypeError, ValueError):
        problems.append("quote is missing")
    try:
        price = float(quote.get("trade_price"))
        seconds = age(quote.get("trade_timestamp"))
        if not math.isfinite(price) or price <= 0:
            problems.append("last trade has no price")
        elif not timely(seconds):
            problems.append(f"last trade is {seconds:.0f}s old")
        else:
            return price, price, "trade"
    except (TypeError, ValueError):
        problems.append("no last trade")
    raise ExecutionBlocked(f"No usable price for {symbol}: " + "; ".join(problems))


def _paper_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or parsed.netloc != "paper-api.alpaca.markets"
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Only the exact official Alpaca paper HTTPS endpoint is permitted")
    return PAPER_URL


def _number(value, *, nonnegative=False) -> float:
    result = float(value)
    if not math.isfinite(result) or (nonnegative and result < 0):
        raise ValueError("Non-finite or negative broker number")
    return result


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class RebalancePlan:
    decision_key: str
    signal_date: str | date
    target_quantities: dict[str, int]
    reference_prices: dict[str, float]
    allocation_capital: float = 10_000.0
    assets: tuple[str, ...] = ROTATION_UNIVERSE

    def __post_init__(self):
        if not isinstance(self.decision_key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,150}", self.decision_key):
            raise ValueError("A stable, nonempty decision key is required")
        signal = date.fromisoformat(str(self.signal_date))
        assets = tuple(self.assets)
        if not assets or len(set(assets)) != len(assets) or any(s not in SLEEVE_SYMBOLS for s in assets):
            raise ValueError("Assets must be unique members of the fixed ETF universe")
        quantities = dict(self.target_quantities)
        prices = dict(self.reference_prices)
        if set(quantities) - set(assets) or set(prices) - set(assets):
            raise ValueError("Target and price symbols must belong to the plan universe")
        for symbol, qty in quantities.items():
            if not isinstance(qty, int) or isinstance(qty, bool) or qty < 0:
                raise ValueError("Targets must be nonnegative whole-share quantities")
            if qty and (symbol not in prices or _number(prices[symbol]) <= 0):
                raise ValueError("Every positive target requires a valid reference price")
        for value in prices.values():
            if _number(value) <= 0:
                raise ValueError("Reference prices must be positive")
        capital = _number(self.allocation_capital)
        if capital <= 0:
            raise ValueError("Allocation capital must be positive")
        object.__setattr__(self, "signal_date", signal.isoformat())
        object.__setattr__(self, "assets", assets)
        object.__setattr__(self, "target_quantities", MappingProxyType(quantities))
        object.__setattr__(self, "reference_prices", MappingProxyType(prices))
        object.__setattr__(self, "allocation_capital", capital)

    def as_dict(self) -> dict:
        return {"decision_key": self.decision_key, "signal_date": self.signal_date,
                "target_quantities": dict(self.target_quantities), "reference_prices": dict(self.reference_prices),
                "allocation_capital": self.allocation_capital, "assets": list(self.assets)}


class PaperAlpacaREST:
    """Small REST adapter. No redirects; an exact paper host is rechecked on every request."""
    mode = "paper"

    def __init__(self, api_key: str, secret_key: str, base_url: str = PAPER_URL, *, session=None):
        self.base_url = _paper_url(base_url)
        if not api_key or not secret_key:
            raise ValueError("Paper API credentials are required")
        self.session = session or requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": api_key, "APCA-API-SECRET-KEY": secret_key,
                                     "Content-Type": "application/json"})

    def request(self, method, path, *, json=None, params=None, data=False):
        base = _paper_url(self.base_url)
        if not path.startswith("/v2/") or "?" in path or "://" in path:
            raise ValueError("Unexpected Alpaca request path")
        if data and method != "GET":
            raise ValueError("Market data access must be read-only")
        try:
            response = self.session.request(method, (DATA_URL if data else base) + path,
                                            json=json, params=params, timeout=15, allow_redirects=False)
            try:
                body = response.json()
            except ValueError:
                body = None
            return response.status_code, body
        except requests.RequestException:
            return 0, None

    def snapshot(self) -> dict:
        snapshot = {"mode": "paper", "available": False, "fetched_at": _utc_now().isoformat(),
                    "account": None, "positions": [], "orders": [], "clock": None, "error": None}
        try:
            observations = [self.request("GET", "/v2/account"), self.request("GET", "/v2/positions"),
                            self.request("GET", "/v2/orders", params={"status": "open", "limit": 500, "nested": "true"}),
                            self.request("GET", "/v2/clock")]
            if any(code != 200 for code, _ in observations):
                raise ValueError("Paper account, positions, orders, or clock is unavailable")
            account, positions, orders, clock = [body for _, body in observations]
            if not isinstance(account, dict) or not isinstance(positions, list) or not isinstance(orders, list) or len(orders) >= 500:
                raise ValueError("Incomplete paper account snapshot")
            if not isinstance(clock, dict) or not isinstance(clock.get("is_open"), bool):
                raise ValueError("Invalid exchange clock")
            snapshot.update(account=account, positions=positions, orders=orders, clock=clock, available=True)
        except (ValueError, TypeError) as exc:
            snapshot["error"] = str(exc)
        return snapshot

    def latest_quote(self, symbol) -> dict:
        """Latest IEX quote plus last trade; `reference_prices` judges usability."""
        if symbol not in SLEEVE_SYMBOLS:
            raise ValueError("Unexpected ETF quote symbol")
        code, body = self.request("GET", f"/v2/stocks/{symbol}/snapshot", params={"feed": "iex"}, data=True)
        if code == 200 and isinstance(body, dict):
            quote = body.get("latestQuote") if isinstance(body.get("latestQuote"), dict) else {}
            trade = body.get("latestTrade") if isinstance(body.get("latestTrade"), dict) else {}
            if quote or trade:
                return {"symbol": symbol, "bid": quote.get("bp"), "ask": quote.get("ap"), "timestamp": quote.get("t"),
                        "trade_price": trade.get("p"), "trade_timestamp": trade.get("t")}
        snapshot_code = code
        code, body = self.request("GET", f"/v2/stocks/{symbol}/quotes/latest", params={"feed": "iex"}, data=True)
        if code != 200 or not isinstance(body, dict) or not isinstance(body.get("quote"), dict):
            raise ExecutionBlocked(f"Market data is unavailable for {symbol} (snapshot HTTP {snapshot_code}, quote HTTP {code})")
        quote = body["quote"]
        return {"symbol": symbol, "bid": quote.get("bp"), "ask": quote.get("ap"), "timestamp": quote.get("t")}


class RotationExecutor:
    def __init__(self, db_path, broker, *, initial_capital=10_000.0, position_cap_pct=.15,
                 limit_buffer_pct=.005, quote_max_age_seconds=REFERENCE_MAX_AGE_SECONDS,
                 universe=ROTATION_UNIVERSE, allow_cap_change=False):
        self.broker = broker
        self.universe = tuple(universe)
        if not self.universe or any(symbol not in SLEEVE_SYMBOLS for symbol in self.universe):
            raise ValueError("Sleeve universe must contain known ETF symbols")
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initial_capital = _number(initial_capital)
        self.position_cap_pct = _number(position_cap_pct)
        self.limit_buffer_pct = _number(limit_buffer_pct)
        self.quote_max_age_seconds = _number(quote_max_age_seconds)
        if (self.initial_capital <= 0 or not 0 < self.position_cap_pct <= 1
                or not 0 < self.limit_buffer_pct <= .05 or self.quote_max_age_seconds <= 0):
            raise ValueError("Invalid execution limits")
        self._ownership_verified = False
        self._assert_paper()
        with self._locked() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS plans (
                    decision_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
                    state TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    client_order_id TEXT PRIMARY KEY, decision_key TEXT NOT NULL, symbol TEXT NOT NULL,
                    side TEXT NOT NULL, qty INTEGER NOT NULL, status TEXT NOT NULL,
                    broker_order_id TEXT, filled_qty REAL NOT NULL DEFAULT 0,
                    filled_notional REAL NOT NULL DEFAULT 0, fee REAL NOT NULL DEFAULT 0,
                    terminal INTEGER NOT NULL DEFAULT 0, error TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS holdings (
                    symbol TEXT PRIMARY KEY, qty REAL NOT NULL, avg_entry_price REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS distributions (
                    symbol TEXT NOT NULL, ex_date TEXT NOT NULL, qty REAL NOT NULL, rate REAL NOT NULL,
                    gross REAL NOT NULL, withheld REAL NOT NULL DEFAULT 0, source TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, PRIMARY KEY (symbol, ex_date));
            """)
            for key, value in (("initial_capital", self.initial_capital), ("position_cap_pct", self.position_cap_pct)):
                old = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
                if old and not math.isclose(float(old[0]), value, rel_tol=0, abs_tol=1e-9):
                    # The cap belongs to the strategy profile; a deliberate
                    # strategy switch may replace it. Capital never changes.
                    if key != "position_cap_pct" or not allow_cap_change:
                        raise ValueError(f"Persisted {key} cannot be changed on an existing sleeve")
                    db.execute("UPDATE meta SET value=? WHERE key=?", (str(value), key))
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (key, str(value)))
            db.execute("INSERT OR IGNORE INTO meta VALUES ('book_id',?)", (uuid.uuid4().hex,))
            self._fee_rates = {}
            for key, configured in (("sec_rate", config.ALPACA_SEC_FEE_RATE),
                                    ("taf_per_share", config.ALPACA_FINRA_TAF_PER_SHARE),
                                    ("taf_cap", config.ALPACA_FINRA_TAF_CAP)):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (key, str(configured)))
                self._fee_rates[key] = _number(db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()[0], nonnegative=True)
            db.commit()

    def _assert_paper(self):
        if getattr(self.broker, "mode", None) != "paper":
            raise ValueError("Rotation execution is restricted to Alpaca paper mode")
        _paper_url(getattr(self.broker, "base_url", ""))

    @contextmanager
    def _locked(self):
        """Hold an OS mutex across the durable intent commit and network POST."""
        path = str(self.db_path) + ".lock"
        handle = open(path, "a+b")
        try:
            try:
                if os.fstat(handle.fileno()).st_size == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ExecutionBlocked("Another rotation executor owns this sleeve") from exc
            db = sqlite3.connect(self.db_path, timeout=5)
            db.row_factory = sqlite3.Row
            try:
                yield db
                db.commit()
            finally:
                db.close()
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def _cash(self, db):
        total = self.initial_capital
        for row in db.execute("SELECT side, filled_notional, fee FROM orders"):
            total += (1 if row["side"] == "sell" else -1) * row["filled_notional"] - row["fee"]
        return total + self._distributions(db)["net"]

    def _distributions(self, db):
        row = db.execute("SELECT COUNT(*), COALESCE(SUM(gross),0), COALESCE(SUM(withheld),0) FROM distributions").fetchone()
        last = db.execute("SELECT symbol, ex_date, gross, withheld, source FROM distributions ORDER BY ex_date DESC, symbol LIMIT 1").fetchone()
        return {"count": row[0], "gross": row[1], "withheld": row[2], "net": row[1] - row[2],
                "last": dict(last) if last else None}

    def credit_distributions(self, events, *, withholding_pct=0.0, source="simulated", today=None):
        """Credit cash distributions for shares the sleeve held before each ex-date.

        ``events`` are ``(symbol, ex_date, cash_per_share)``. Alpaca paper
        accounts never pay dividends, so the paper sleeve credits them from
        published rates and labels them as simulated. Each (symbol, ex-date)
        is credited once; shares bought on or after the ex-date earn nothing.
        """
        withholding = _number(withholding_pct, nonnegative=True)
        if withholding >= 1:
            raise ValueError("Withholding must be a fraction below one")
        today = today or _utc_now().astimezone(ET).date()
        credited = []
        with self._locked() as db:
            fills = [(datetime.fromisoformat(row["updated_at"]).astimezone(ET).date(), row["symbol"],
                      (1 if row["side"] == "buy" else -1) * row["filled_qty"])
                     for row in db.execute("SELECT symbol, side, filled_qty, updated_at FROM orders WHERE filled_qty > 0")]
            for symbol, ex_date, rate in events:
                ex_date = date.fromisoformat(str(ex_date))
                rate = _number(rate, nonnegative=True)
                if symbol not in SLEEVE_SYMBOLS or ex_date > today or rate <= 0:
                    continue
                qty = sum(delta for day, held, delta in fills if held == symbol and day < ex_date)
                if qty <= 1e-8 or db.execute("SELECT 1 FROM distributions WHERE symbol=? AND ex_date=?",
                                             (symbol, ex_date.isoformat())).fetchone():
                    continue
                gross = qty * rate
                db.execute("INSERT INTO distributions VALUES (?,?,?,?,?,?,?,?)",
                           (symbol, ex_date.isoformat(), qty, rate, gross, gross * withholding, source, _utc_now().isoformat()))
                credited.append({"symbol": symbol, "ex_date": ex_date.isoformat(), "qty": qty, "gross": gross})
            db.commit()
        return credited

    def estimate_sell_fee(self, price, qty):
        """Use this sleeve's frozen fee assumptions when budgeting a rebalance."""
        price = _number(price, nonnegative=True)
        qty = _number(qty, nonnegative=True)
        return sell_regulatory_fee(price, qty, **self._fee_rates)

    def _holdings(self, db):
        return {row["symbol"]: {"qty": row["qty"], "avg_entry_price": row["avg_entry_price"]}
                for row in db.execute("SELECT * FROM holdings WHERE qty > 0.00000001")}

    def _apply_order(self, db, row, body):
        if not isinstance(body, dict):
            raise ExecutionBlocked("Malformed broker order response")
        if (body.get("client_order_id") != row["client_order_id"] or body.get("symbol") != row["symbol"]
                or body.get("side") != row["side"] or _number(body.get("qty")) != row["qty"]):
            raise ExecutionBlocked("Broker order identity or quantity differs from durable intent")
        order_id = body.get("id")
        if not isinstance(order_id, str) or not order_id or (row["broker_order_id"] and row["broker_order_id"] != order_id):
            raise ExecutionBlocked("Broker order ID differs from durable intent")
        status = body.get("status")
        if status not in TERMINAL | NONTERMINAL:
            raise ExecutionBlocked(f"Unrecognized broker order status: {status}")
        if row["terminal"] and (status != row["status"] or not math.isclose(_number(body.get("filled_qty", 0)), row["filled_qty"], abs_tol=1e-8)):
            raise ExecutionBlocked("Previously terminal broker order changed; manual review required")
        filled = _number(body.get("filled_qty", 0), nonnegative=True)
        if filled > row["qty"] + 1e-8 or filled + 1e-8 < row["filled_qty"]:
            raise ExecutionBlocked("Broker cumulative fills exceed intent or moved backwards")
        price = _number(body.get("filled_avg_price"), nonnegative=True) if filled else 0.0
        if filled and price <= 0:
            raise ExecutionBlocked("Filled order has no positive average execution price")
        if status == "filled" and not math.isclose(filled, row["qty"], abs_tol=1e-8):
            raise ExecutionBlocked("Filled status has an incomplete quantity")
        notional = filled * price
        if row["terminal"] and not math.isclose(notional, row["filled_notional"], abs_tol=1e-6, rel_tol=1e-9):
            raise ExecutionBlocked("Previously terminal fill price changed; manual review required")
        delta_qty, delta_cost = filled - row["filled_qty"], notional - row["filled_notional"]
        holding = db.execute("SELECT * FROM holdings WHERE symbol=?", (row["symbol"],)).fetchone()
        old_qty = holding["qty"] if holding else 0.0
        old_avg = holding["avg_entry_price"] if holding else 0.0
        if row["side"] == "buy":
            new_qty = old_qty + delta_qty
            new_avg = (old_qty * old_avg + delta_cost) / new_qty if new_qty else 0.0
        else:
            new_qty = old_qty - delta_qty
            if new_qty < -1e-8:
                raise ExecutionBlocked("A sell fill exceeds sleeve-owned shares")
            new_avg = old_avg if new_qty > 1e-8 else 0.0
        db.execute("INSERT INTO holdings VALUES (?,?,?) ON CONFLICT(symbol) DO UPDATE SET qty=excluded.qty, avg_entry_price=excluded.avg_entry_price",
                   (row["symbol"], max(0.0, new_qty), new_avg))
        fee = self.estimate_sell_fee(price, filled) if row["side"] == "sell" else 0.0
        db.execute("UPDATE orders SET status=?, broker_order_id=?, filled_qty=?, filled_notional=?, fee=?, terminal=?, error=NULL, updated_at=? WHERE client_order_id=?",
                   (status, order_id, filled, notional, fee, int(status in TERMINAL), _utc_now().isoformat(), row["client_order_id"]))

    def _synchronize(self, db):
        rows = list(db.execute("SELECT * FROM orders" + (" WHERE terminal=0" if self._ownership_verified else "") + " ORDER BY rowid"))
        for row in rows:
            code, body = self.broker.request("GET", "/v2/orders:by_client_order_id", params={"client_order_id": row["client_order_id"]})
            if code != 200:
                # Even a 404 cannot prove a timed-out POST was not accepted.
                raise ExecutionBlocked(f"Unresolved durable order {row['client_order_id']}; no duplicate submission permitted")
            self._apply_order(db, row, body)
        db.commit()
        self._ownership_verified = True

    def _validate_snapshot(self, db, snapshot, assets):
        if snapshot.get("mode") != "paper" or not snapshot.get("available"):
            raise ExecutionBlocked(snapshot.get("error") or "Fresh paper snapshot is unavailable")
        account = snapshot.get("account")
        if not isinstance(account, dict) or not account.get("id") or account.get("status") != "ACTIVE":
            raise ExecutionBlocked("Paper account identity or ACTIVE status is unavailable")
        if any(account.get(key) is not False for key in ("trading_blocked", "account_blocked")):
            raise ExecutionBlocked("Paper account trading is restricted or unknown")
        if account.get("trade_suspended_by_user") is True:
            raise ExecutionBlocked("Paper account trading was suspended by the user")
        for key in ("cash", "equity", "buying_power"):
            _number(account.get(key), nonnegative=True)
        bound = db.execute("SELECT value FROM meta WHERE key='account_id'").fetchone()
        if bound and bound[0] != account["id"]:
            raise ExecutionBlocked("This sleeve belongs to a different paper account")
        positions, orders, clock = snapshot.get("positions"), snapshot.get("orders"), snapshot.get("clock")
        if not isinstance(positions, list) or not isinstance(orders, list) or len(orders) >= 500:
            raise ExecutionBlocked("Incomplete broker positions or orders")
        if not isinstance(clock, dict) or not isinstance(clock.get("is_open"), bool):
            raise ExecutionBlocked("Exchange clock is unavailable")
        stamp = datetime.fromisoformat(str(clock.get("timestamp")).replace("Z", "+00:00"))
        if stamp.tzinfo is None or not -5 <= (_utc_now() - stamp).total_seconds() <= 90:
            raise ExecutionBlocked("Exchange clock is stale or future-dated")
        owned = self._holdings(db)
        actual = {}
        for position in positions:
            symbol = position.get("symbol")
            if symbol in actual:
                raise ExecutionBlocked("Duplicate broker position")
            actual[symbol] = position
            if symbol not in assets and symbol not in owned:
                continue  # External positions are never adopted or liquidated.
            qty = _number(position.get("qty"))
            if position.get("side") != "long" or qty < 0:
                raise ExecutionBlocked(f"Unmanaged short or invalid position: {symbol}")
            expected = owned.get(symbol, {"qty": 0, "avg_entry_price": 0})
            if not math.isclose(qty, expected["qty"], abs_tol=1e-7, rel_tol=0):
                raise ExecutionBlocked(f"Unmanaged broker quantity: {symbol}")
            if qty and not math.isclose(_number(position.get("avg_entry_price")), expected["avg_entry_price"], abs_tol=.02, rel_tol=1e-5):
                raise ExecutionBlocked(f"Broker cost basis differs from sleeve-owned fills: {symbol}")
        if any(symbol not in actual for symbol in owned):
            raise ExecutionBlocked("A sleeve-owned position is missing at the broker")
        known = {row[0] for row in db.execute("SELECT client_order_id FROM orders WHERE terminal=0")}
        flattened = []
        for order in orders:
            flattened.append(order)
            flattened.extend(order.get("legs") or [])
        for order in flattened:
            if order.get("client_order_id") not in known:
                raise ExecutionBlocked(f"Unmanaged open broker order: {order.get('symbol', 'unknown')}")
        db.execute("INSERT OR IGNORE INTO meta VALUES ('account_id',?)", (account["id"],))
        db.commit()

    def reference(self, symbol):
        """Fetch one ETF price and judge it against the clock as it arrives.

        Returns ``(bid, ask, source)``. Callers must not judge a quote against
        an earlier timestamp: a quote newer than that would look future-dated.
        """
        quote = {**self.broker.latest_quote(symbol), "symbol": symbol}
        return reference_prices(quote, _utc_now(), max_age_seconds=self.quote_max_age_seconds)

    def _quote(self, symbol):
        bid, ask, _ = self.reference(symbol)
        return bid, ask

    def _prepare(self, db, plan, snapshot):
        payload = json.dumps(plan.as_dict(), sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        previous = db.execute("SELECT * FROM plans WHERE decision_key=?", (plan.decision_key,)).fetchone()
        if previous:
            if previous["fingerprint"] != fingerprint:
                raise ExecutionBlocked("An existing decision key cannot change its immutable plan")
            return previous
        if db.execute("SELECT 1 FROM plans WHERE state NOT IN ('complete','superseded')").fetchone():
            # Holdings and cash are rebuilt from confirmed fills alone, so an
            # abandoned plan carries no hidden state. Only an order that is
            # still live at the broker can make a newer plan unsafe.
            if db.execute("SELECT 1 FROM orders WHERE terminal=0").fetchone():
                raise ExecutionBlocked("An unfinished rebalance still has an unresolved order")
            db.execute("UPDATE plans SET state='superseded', error=COALESCE(error, 'Replaced by ' || ?), updated_at=? "
                       "WHERE state NOT IN ('complete','superseded')", (plan.decision_key, _utc_now().isoformat()))
        for symbol, qty in plan.target_quantities.items():
            if qty * plan.reference_prices.get(symbol, 0) > plan.allocation_capital * self.position_cap_pct + 1e-7:
                raise ExecutionBlocked(f"Target exceeds existing per-position allocation cap: {symbol}")
        total = sum(qty * plan.reference_prices.get(symbol, 0) for symbol, qty in plan.target_quantities.items())
        if total > plan.allocation_capital + 1e-7:
            raise ExecutionBlocked("Targets exceed unlevered sleeve allocation")
        if plan.allocation_capital > self._equity(db, snapshot) + .01:
            raise ExecutionBlocked("Plan allocation exceeds current sleeve equity")
        now = _utc_now().isoformat()
        db.execute("INSERT INTO plans VALUES (?,?,?,'ready',NULL,?,?)", (plan.decision_key, fingerprint, payload, now, now))
        db.commit()
        return db.execute("SELECT * FROM plans WHERE decision_key=?", (plan.decision_key,)).fetchone()

    def _equity(self, db, snapshot):
        values = {p.get("symbol"): _number(p.get("current_price", 0), nonnegative=True) for p in snapshot.get("positions", [])}
        return self._cash(db) + sum(holding["qty"] * values.get(symbol, 0) for symbol, holding in self._holdings(db).items())

    def _account_free_equity(self, snapshot):
        """External holdings consume the account's 1x equity budget too."""
        gross = 0.0
        for position in snapshot["positions"]:
            qty = _number(position.get("qty"))
            if position.get("market_value") is not None:
                value = abs(_number(position["market_value"]))
            else:
                price = _number(position.get("current_price"))
                if price <= 0:
                    raise ExecutionBlocked("Cannot value all external holdings for unlevered account budget")
                value = abs(qty) * price
            gross += value
        return max(0.0, _number(snapshot["account"]["equity"], nonnegative=True) - gross)

    def _report(self, db, snapshot=None, *, state=None, error=None):
        row = db.execute("SELECT * FROM plans ORDER BY rowid DESC LIMIT 1").fetchone()
        report = {"mode": "paper", "state": state or (row["state"] if row else "uninitialized"),
                  "error": error if error is not None else (row["error"] if row else None),
                  "snapshot": snapshot, "plan": json.loads(row["payload"]) if row else None,
                  "orders": [dict(order) for order in db.execute("SELECT * FROM orders ORDER BY rowid")],
                  "holdings": self._holdings(db), "strategy_cash": self._cash(db),
                  "strategy_equity": self._equity(db, snapshot) if snapshot and snapshot.get("available") else None,
                  "initial_capital": self.initial_capital, "position_cap_pct": self.position_cap_pct,
                  "distributions": self._distributions(db)}
        return report

    def status(self, *, refresh=True):
        self._assert_paper()
        with self._locked() as db:
            snapshot = None
            try:
                if refresh:
                    self._synchronize(db)
                    snapshot = self.broker.snapshot()
                    self._validate_snapshot(db, snapshot, self.universe)
                return self._report(db, snapshot)
            except (ExecutionBlocked, ValueError, TypeError) as exc:
                # `blocked_now` separates a defect observed in this pass from
                # a plan row that merely recorded an earlier, retryable block.
                return {**self._report(db, snapshot, state="blocked", error=str(exc)), "blocked_now": True}

    def prepare(self, plan: RebalancePlan):
        return self._run(plan, execute=False, allow_buys=True)

    def step(self, plan: RebalancePlan | None = None, *, allow_buys=True):
        if not isinstance(allow_buys, bool):
            raise ValueError("allow_buys must be an explicit boolean")
        return self._run(plan, execute=True, allow_buys=allow_buys)

    def _run(self, plan, *, execute, allow_buys):
        self._assert_paper()
        with self._locked() as db:
            snapshot = None
            active = None
            try:
                self._synchronize(db)
                snapshot = self.broker.snapshot()
                self._validate_snapshot(db, snapshot, self.universe)
                if plan is not None:
                    active = self._prepare(db, plan, snapshot)
                else:
                    active = db.execute("SELECT * FROM plans ORDER BY rowid DESC LIMIT 1").fetchone()
                if not active:
                    return self._report(db, snapshot)
                plan = RebalancePlan(**json.loads(active["payload"]))
                if not execute or active["state"] in ("complete", "superseded"):
                    return self._report(db, snapshot)
                pending = db.execute("SELECT * FROM orders WHERE terminal=0 LIMIT 1").fetchone()
                if pending:
                    return self._report(db, snapshot, state="pending", error=None)
                if db.execute("SELECT 1 FROM orders WHERE decision_key=? AND status='rejected' AND created_at>=?",
                              (plan.decision_key, (_utc_now() - timedelta(hours=20)).isoformat())).fetchone():
                    raise ExecutionBlocked("A broker rejection pauses this rebalance; it retries in the next session")
                owned = self._holdings(db)
                deltas = {symbol: plan.target_quantities.get(symbol, 0) - owned.get(symbol, {"qty": 0})["qty"]
                          for symbol in set(plan.assets) | set(owned)}
                sells = sorted(symbol for symbol, delta in deltas.items() if delta < -1e-7)
                buys = sorted(symbol for symbol, delta in deltas.items() if delta > 1e-7)
                if not sells and not buys:
                    db.execute("UPDATE plans SET state='complete', error=NULL, updated_at=? WHERE decision_key=?", (_utc_now().isoformat(), plan.decision_key))
                    return self._report(db, snapshot, state="complete", error=None)
                if not sells and buys and not allow_buys:
                    return self._report(db, snapshot, state="waiting_news", error="Fresh news policy pauses new purchases")
                if not snapshot["clock"]["is_open"]:
                    return self._report(db, snapshot, state="waiting_market", error=None)
                symbol, side = (sells[0], "sell") if sells else (buys[0], "buy")
                qty_float = abs(deltas[symbol])
                qty = round(qty_float)
                if not math.isclose(qty, qty_float, abs_tol=1e-7):
                    raise ExecutionBlocked("Fractional owned shares require manual review; no automatic oversell")
                bid, ask = self._quote(symbol)
                limit = round(ask * (1 + self.limit_buffer_pct) + .005, 2) if side == "buy" else round(bid * (1 - self.limit_buffer_pct) - .005, 2)
                if side == "buy":
                    # Never raise an immutable planned purchase ceiling when
                    # the market moves between planning and submission.
                    limit = min(limit, math.floor(plan.reference_prices[symbol] * 100 + 1e-8) / 100)
                    if limit + 1e-9 < ask:
                        return self._report(db, snapshot, state="waiting_price",
                                            error=f"Fresh ask exceeds immutable purchase price ceiling: {symbol}")
                if limit <= 0:
                    raise ExecutionBlocked("Invalid limit price")
                if side == "buy":
                    target_cost = plan.target_quantities[symbol] * limit
                    if target_cost > plan.allocation_capital * self.position_cap_pct + 1e-7:
                        raise ExecutionBlocked(f"Fresh limit price exceeds per-position cap: {symbol}")
                    available = min(self._cash(db), self._account_free_equity(snapshot),
                                    *(_number(snapshot["account"][key], nonnegative=True) for key in ("cash", "equity", "buying_power")))
                    if qty * limit > available - .01:
                        raise ExecutionBlocked("Purchase exceeds confirmed, unlevered sleeve cash")
                attempts = db.execute("SELECT COUNT(*) FROM orders WHERE decision_key=? AND symbol=? AND side=?", (plan.decision_key, symbol, side)).fetchone()[0]
                recent = db.execute("SELECT COUNT(*) FROM orders WHERE symbol=? AND side=? AND created_at>=?",
                                    (symbol, side, (_utc_now() - timedelta(hours=20)).isoformat())).fetchone()[0]
                if recent >= DAILY_ATTEMPT_LIMIT:
                    # Unfilled IOC attempts are throttled, not fatal: the
                    # rebalance resumes by itself in the next session.
                    return self._report(db, snapshot, state="waiting_retry",
                                        error=f"{recent} recent IOC attempts for {symbol} did not complete; retrying later")
                book_id = db.execute("SELECT value FROM meta WHERE key='book_id'").fetchone()[0]
                digest = hashlib.sha256(f"{book_id}|{plan.decision_key}|{symbol}|{side}|{attempts}".encode()).hexdigest()[:32]
                client_id = "rot-" + digest
                now = _utc_now().isoformat()
                db.execute("INSERT INTO orders (client_order_id,decision_key,symbol,side,qty,status,created_at,updated_at) VALUES (?,?,?,?,?,'intent',?,?)",
                           (client_id, plan.decision_key, symbol, side, qty, now, now))
                db.execute("UPDATE plans SET state='pending', error=NULL, updated_at=? WHERE decision_key=?", (now, plan.decision_key))
                db.commit()  # Intent survives a crash immediately before/during POST.
                payload = {"symbol": symbol, "qty": str(qty), "side": side, "type": "limit",
                           "time_in_force": "ioc", "limit_price": f"{limit:.2f}", "extended_hours": False,
                           "client_order_id": client_id}
                code, body = self.broker.request("POST", "/v2/orders", json=payload)
                row = db.execute("SELECT * FROM orders WHERE client_order_id=?", (client_id,)).fetchone()
                if code in (200, 201) and isinstance(body, dict):
                    self._apply_order(db, row, body)
                    db.commit()
                else:
                    # Includes definite HTTP errors: recover by deterministic ID,
                    # never infer that a failed response proves non-submission.
                    db.execute("UPDATE orders SET error=? WHERE client_order_id=?", (f"Submission response {code}; resolving by client ID", client_id))
                    db.commit()
                # Snapshot predates a possible fill. Do not report stale equity
                # as current until the next fresh reconciliation pass.
                return self._report(db, None, state="pending", error=None)
            except (ExecutionBlocked, ValueError, TypeError) as exc:
                db.commit()  # Preserve any independently confirmed cumulative fills.
                if active:
                    db.execute("UPDATE plans SET state='blocked', error=?, updated_at=? WHERE decision_key=?", (str(exc), _utc_now().isoformat(), active["decision_key"]))
                return self._report(db, snapshot, state="blocked", error=str(exc))
