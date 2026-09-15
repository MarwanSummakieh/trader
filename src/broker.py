"""
Execution layer. The Portfolio stays the single bookkeeper (SQLite ledger);
a Broker only executes orders and reports fills.

Two implementations:
- SimBroker (default): instant simulated fills with the same slippage model
  the backtest uses. Exit decisions stay in Portfolio.check_exits.
- AlpacaBroker: server-side bracket orders (entry + stop + take-profit live
  at the broker), so stops fire even if this process is down or its data
  feed stalls. The Portfolio reconciles exits instead of deciding them, and
  trailing raises the bracket's stop leg via order replace.

Alpaca notes:
- Bracket orders require whole-share quantities — fractional qty is rounded
  down (a position that rounds to 0 shares is skipped).
- Stocks only. Crypto symbols use different symbology and no bracket
  support; the crypto instance runs BROKER=paper (SimBroker) instead.
- CFD-style LEVERAGE/MARGIN_CALL_LOSS semantics apply only to SimBroker.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Optional, Protocol

import requests

import config

logger = logging.getLogger(__name__)

ALPACA_PAPER_URL = "https://paper-api.alpaca.markets"


@dataclass
class Fill:
    price: float
    qty: float
    reason: Optional[str] = None
    # Canceled brackets can contain real partial fills with canceled exit
    # legs. The portfolio must record these shares before winding them down.
    requires_liquidation: bool = False
    filled_at: Optional[str] = None


class PendingEntryError(RuntimeError):
    """The durable entry intent must be retained until the broker resolves it."""


class Broker(Protocol):
    manages_exits: bool
    name: str

    def open(self, ticker: str, qty: float, entry_hint: float,
             stop: float, tp: float) -> Optional[Fill]: ...
    def close(self, ticker: str, price_hint: float, reason: str) -> Optional[Fill]: ...
    def raise_stop(self, ticker: str, new_stop: float) -> bool: ...
    def detect_exit(self, ticker: str) -> Optional[Fill]: ...
    def has_position(self, ticker: str) -> Optional[bool]: ...


class SimBroker:
    """Paper fills matching the backtest's slippage model exactly."""

    manages_exits = False
    name = "paper-sim"

    def open(self, ticker, qty, entry_hint, stop, tp):
        return Fill(entry_hint * (1 + config.FEE_SLIPPAGE_PCT), qty)

    def close(self, ticker, price_hint, reason):
        return Fill(price_hint * (1 - config.FEE_SLIPPAGE_PCT), 0.0, reason)

    def raise_stop(self, ticker, new_stop):
        return True

    def detect_exit(self, ticker):
        return None

    def has_position(self, ticker):
        return True   # the ledger's book *is* the simulator's book


class AlpacaBroker:
    manages_exits = True
    name = "alpaca"

    def __init__(self, api_key: str, secret_key: str, base_url: str = ALPACA_PAPER_URL):
        self._base = base_url.rstrip("/")
        self._s = requests.Session()
        self._s.headers.update({
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": secret_key,
            "Content-Type": "application/json",
        })

    # ── Transport ──────────────────────────────────────────────────────────

    def _req(self, method: str, path: str, json: Optional[dict] = None,
             params: Optional[dict] = None) -> tuple[int, Optional[dict | list]]:
        """(status_code, parsed body). Status 0 = transport error — callers
        must treat 0 as 'unknown', never as 'position gone' or 'order dead'."""
        try:
            r = self._s.request(method, f"{self._base}{path}",
                                json=json, params=params, timeout=15)
        except requests.RequestException as e:
            logger.warning("Alpaca %s %s transport error: %s", method, path, e)
            return 0, None
        body = None
        if r.text:
            try:
                body = r.json()
            except ValueError:
                pass
        if r.status_code >= 400 and r.status_code != 404:
            logger.warning("Alpaca %s %s -> %s %s",
                           method, path, r.status_code, r.text[:200])
        return r.status_code, body

    # ── Account ────────────────────────────────────────────────────────────

    def account(self) -> Optional[dict]:
        status, body = self._req("GET", "/v2/account")
        return body if status == 200 else None

    def test_connection(self) -> tuple[bool, str]:
        acct = self.account()
        if acct is None:
            return False, "Alpaca connection failed (check keys / endpoint)"
        mode = "paper" if "paper" in self._base else "LIVE"
        return True, (f"Alpaca {mode} account ok — equity "
                      f"${float(acct.get('equity', 0)):,.2f}")

    # ── Order plumbing ─────────────────────────────────────────────────────

    def _poll_filled(self, order_id: str, timeout_s: float = 15.0) -> Optional[dict]:
        deadline = time.monotonic() + timeout_s
        while True:
            status, body = self._req("GET", f"/v2/orders/{order_id}")
            if status == 200 and body and body.get("status") == "filled":
                return body
            if time.monotonic() >= deadline:
                return None
            time.sleep(1.0)

    def _open_orders(self, ticker: str) -> list[dict]:
        status, body = self._req("GET", "/v2/orders",
                                 params={"status": "open", "symbols": ticker})
        return body if status == 200 and isinstance(body, list) else []

    def _cancel_open_orders(self, ticker: str) -> None:
        for o in self._open_orders(ticker):
            self._req("DELETE", f"/v2/orders/{o['id']}")

    # ── Broker interface ───────────────────────────────────────────────────

    def open(self, ticker, qty, entry_hint, stop, tp, *, client_order_id=None):
        if "-USD" in ticker:
            logger.warning("AlpacaBroker is stocks-only, refusing %s", ticker)
            return None
        whole_qty = int(qty)   # bracket orders don't support fractional shares
        if whole_qty < 1:
            logger.warning("OPEN %s skipped — %.2f shares rounds to 0", ticker, qty)
            return None
        # The ledger may have missed an earlier fill (including a canceled
        # partial bracket). Never add another order over broker exposure or
        # an unresolved order, and fail closed if either lookup is unknown.
        position_status, _ = self._req("GET", f"/v2/positions/{ticker}")
        if position_status != 404:
            logger.error("OPEN %s blocked — broker position exists or is unknown",
                         ticker)
            return None
        orders_status, orders = self._req("GET", "/v2/orders", params={
            "status": "open", "symbols": ticker,
        })
        if orders_status != 200 or not isinstance(orders, list) or orders:
            logger.error("OPEN %s blocked — open orders exist or are unknown",
                         ticker)
            return None
        payload = {
            "symbol": ticker,
            "qty": str(whole_qty),
            "side": "buy",
            "type": "market",
            # GTC: positions are held overnight (EOD_CLOSE_STOCKS off), so
            # the stop/target legs must survive the session close. A DAY
            # bracket would expire at 16:00 and leave the position naked.
            "time_in_force": "gtc",
            "order_class": "bracket",
            "take_profit": {"limit_price": f"{tp:.2f}"},
            "stop_loss": {"stop_price": f"{stop:.2f}"},
        }
        if client_order_id:
            payload["client_order_id"] = client_order_id
        status, order = self._req("POST", "/v2/orders", json=payload)
        if status != 200 or not order:
            if status == 0 or status >= 500 or status == 408 or "client_order_id" in str(order):
                raise PendingEntryError(f"OPEN {ticker}: submission outcome is unknown")
            return None
        filled = self._poll_filled(order["id"])
        if filled is None:
            return self._resolve_entry(order)
        return self._resolve_entry(filled)

    def _resolve_entry(self, order):
        terminal = {"filled", "canceled", "expired", "rejected"}
        if order.get("status") not in terminal:
            self._req("DELETE", f"/v2/orders/{order['id']}")
            status, order = self._req("GET", f"/v2/orders/{order['id']}")
            if status != 200 or not isinstance(order, dict):
                raise PendingEntryError("entry cancellation is unresolved: broker lookup failed")
        if order.get("status") not in terminal:
            raise PendingEntryError("entry cancellation is unresolved; retained for reconciliation")
        qty = float(order.get("filled_qty") or 0)
        if qty == 0 and order["status"] != "filled":
            return None
        price = float(order.get("filled_avg_price") or 0)
        if not math.isfinite(qty) or not math.isfinite(price) or qty <= 0 or price <= 0:
            raise PendingEntryError("Entry fill has invalid price or quantity")
        return Fill(price, qty, requires_liquidation=order["status"] != "filled",
                    filled_at=order.get("filled_at") or order.get("submitted_at") or order.get("created_at"))

    def recover_entry(self, client_order_id):
        status, order = self._req("GET", "/v2/orders:by_client_order_id",
                                  params={"client_order_id": client_order_id})
        if status != 200 or not isinstance(order, dict):
            raise PendingEntryError("Entry intent remains unresolved; no order will be resubmitted")
        return self._resolve_entry(order)

    def raise_stop(self, ticker, new_stop):
        stop_orders = [o for o in self._open_orders(ticker)
                       if o.get("side") == "sell" and o.get("type") == "stop"]
        if not stop_orders:
            logger.warning("TRAIL %s: no server-side stop order found", ticker)
            return False
        status, _ = self._req("PATCH", f"/v2/orders/{stop_orders[0]['id']}",
                              json={"stop_price": f"{new_stop:.2f}"})
        return status == 200

    def has_position(self, ticker):
        status, _ = self._req("GET", f"/v2/positions/{ticker}")
        if status == 200:
            return True
        if status == 404:
            return False
        return None                # transport/API error — unknown

    def detect_exit(self, ticker, *, expected_qty=None, opened_after=None):
        status, _ = self._req("GET", f"/v2/positions/{ticker}")
        if status == 200:
            return None            # still open
        if status != 404:
            return None            # transport/API error — unknown, don't act
        # Position is gone: find the exit fill among recent closed orders.
        status, orders = self._req("GET", "/v2/orders", params={
            "status": "closed", "symbols": ticker,
            "direction": "desc", "limit": 500 if expected_qty is not None else 20,
        })
        if status != 200 or not isinstance(orders, list):
            return None
        if expected_qty is not None:
            # Include executed quantities from canceled liquidation orders too.
            # Reconcile the entire trade, never value all shares at the last fill.
            sells = []
            try:
                for order in orders:
                    if order.get("side") != "sell" or float(order.get("filled_qty") or 0) <= 0:
                        continue
                    stamp = order.get("filled_at") or order.get("updated_at")
                    if not stamp or not opened_after:
                        return None  # cannot safely associate this execution
                    if datetime.fromisoformat(stamp.replace("Z", "+00:00")) < datetime.fromisoformat(opened_after):
                        continue
                    sells.append(order)
                qty = sum(float(order["filled_qty"]) for order in sells)
                if not math.isclose(qty, expected_qty, rel_tol=1e-8) or qty <= 0:
                    return None
                value = sum(float(order["filled_qty"]) * float(order["filled_avg_price"]) for order in sells)
                if not math.isfinite(value) or value <= 0:
                    return None
                reason = {"stop": "stop_loss", "limit": "take_profit"}.get(sells[0].get("type"), "manual_close")
                return Fill(value / qty, qty, reason,
                            filled_at=max(order.get("filled_at") or order["updated_at"] for order in sells))
            except (ValueError, TypeError, KeyError):
                return None
        for o in orders:
            if o.get("side") == "sell" and o.get("status") == "filled":
                reason = {"stop": "stop_loss", "limit": "take_profit"}.get(
                    o.get("type"), "manual_close")
                return Fill(float(o["filled_avg_price"]),
                            float(o["filled_qty"]), reason)
        logger.error("%s: position gone but no exit fill found — "
                     "will retry next cycle", ticker)
        return None

    def close(self, ticker, price_hint, reason, *, expected_qty=None, opened_after=None):
        def confirmed_liquidation():
            fill = self.detect_exit(ticker, expected_qty=expected_qty, opened_after=opened_after)
            # Market-order history cannot infer the strategy's reason. Keep
            # the requested label while retaining an actual bracket exit label.
            return replace(fill, reason=reason) if fill and fill.reason == "manual_close" else fill

        status, orders = self._req("GET", "/v2/orders", params={"status": "open", "symbols": ticker})
        if status != 200 or not isinstance(orders, list):
            return None
        existing = [order for order in orders if order.get("side") == "sell" and order.get("type") == "market"]
        if existing:
            # A prior liquidation can still be partially filled. Preserve that
            # order instead of canceling its remainder and losing its average.
            self._poll_filled(existing[0]["id"])
            return confirmed_liquidation()
        self._cancel_open_orders(ticker)   # bracket legs would reject the sell
        status, order = self._req("DELETE", f"/v2/positions/{ticker}")
        if status == 404:
            # Already flat (e.g. a bracket leg raced us) — reconcile instead.
            return self.detect_exit(ticker, expected_qty=expected_qty, opened_after=opened_after)
        if status != 200 or not order:
            return None
        filled = self._poll_filled(order["id"])
        if filled is None:
            logger.error("CLOSE %s: liquidation order not filled in time — "
                         "will retry next cycle", ticker)
            return None
        if expected_qty is not None:
            return confirmed_liquidation()
        return Fill(float(filled["filled_avg_price"]),
                    float(filled["filled_qty"]), reason)


def make_broker() -> Broker:
    """Build the configured broker. Fails fast on unsafe/incomplete config."""
    if config.BROKER == "alpaca":
        if not config.ALPACA_API_KEY or not config.ALPACA_SECRET_KEY:
            raise SystemExit("BROKER=alpaca but ALPACA_API_KEY/ALPACA_SECRET_KEY unset")
        if "paper" not in config.ALPACA_BASE_URL and not config.ALPACA_ALLOW_LIVE:
            raise SystemExit(
                "Refusing non-paper Alpaca endpoint without ALPACA_ALLOW_LIVE=1 — "
                "this bot has never traded real money; validate on paper first."
            )
        return AlpacaBroker(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY,
                            config.ALPACA_BASE_URL)
    if config.BROKER != "paper":
        raise SystemExit(f"Unknown BROKER={config.BROKER!r} (use 'paper' or 'alpaca')")
    return SimBroker()
