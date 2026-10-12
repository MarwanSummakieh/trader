"""
Position management: open/close paper trades, enforce risk rules,
handle end-of-day stock liquidation.
"""

import logging
import math
from datetime import datetime
from typing import Optional
from uuid import uuid4

import numpy as np
import pytz

from .analyzer import Analysis
from .broker import Broker, SimBroker, PendingEntryError
from .fees import crypto_trading_fee, sell_regulatory_fee
from .ledger import Ledger, Trade
from .risk import position_quantity
import config

logger = logging.getLogger(__name__)
ET = pytz.timezone("America/New_York")


class Portfolio:
    # Consecutive confirmations before logging an unresolved ledger position.
    # A missing broker position is never permission to invent a simulated exit.
    ORPHAN_STRIKES = 3

    def __init__(self, ledger: Ledger, broker: Optional[Broker] = None,
                 starting_capital: float = None):
        self.ledger = ledger
        self.broker = broker or SimBroker()
        self._orphan_strikes: dict[str, int] = {}
        self._starting_capital = starting_capital or config.STARTING_CAPITAL

    # ── Derived state ──────────────────────────────────────────────────────

    @property
    def capital(self) -> float:
        """Allocation plus realized PnL, less fees already paid on open buys."""
        return (self._starting_capital + self.ledger.get_stats()["total_pnl"]
                - sum(trade.entry_fee for trade in self.open_trades))

    @property
    def open_trades(self) -> list[Trade]:
        return self.ledger.get_open_trades()

    @property
    def open_tickers(self) -> set[str]:
        return {t.ticker for t in self.open_trades}

    @property
    def position_count(self) -> int:
        return len(self.open_trades)

    @property
    def capital_deployed(self) -> float:
        """Cash committed as margin (== exposure at leverage 1). Assumes all
        open positions were opened at the current LEVERAGE setting — change
        leverage only while flat."""
        return sum(
            t.entry_price * t.quantity for t in self.open_trades
        ) / self._execution_leverage

    @property
    def available_capital(self) -> float:
        if hasattr(self.broker, "account_snapshot"):
            return self.account_status(refresh=False)["available_capital"]
        return self.capital - self.capital_deployed

    @property
    def _execution_leverage(self) -> float:
        # LEVERAGE models simulator margin. Alpaca sizing stays cash funded.
        return 1.0 if hasattr(self.broker, "account_snapshot") else config.LEVERAGE

    def account_status(self, *, refresh: bool = True,
                       current_prices: Optional[dict[str, float]] = None) -> dict:
        """Compare broker holdings to the ledger without repairing either.

        Broker equity describes the whole account; local capital describes
        this bot's configured allocation and realized trade history. Their
        difference can include deposits, external trading and historical
        accounting, so it is diagnostic rather than an automatic cash transfer.
        """
        trades = self.open_trades
        ledger_capital = self.capital
        local_available = ledger_capital - self.capital_deployed
        pending = self.ledger.get_pending_entries()
        result = {
            "source": "ledger", "available": True, "status": "simulated", "entry_blocked": bool(pending),
            "fetched_at": None, "mode": "simulated", "account": None,
            "positions": [], "issues": [], "error": None,
            "ledger_capital": ledger_capital, "ledger_equity": None,
            "ledger_unrealized_pnl": None, "broker_equity": None,
            "equity_difference": None, "sizing_capital": ledger_capital,
            "available_capital": max(0.0, local_available),
        }
        if pending:
            result["issues"].append({"code": "pending_entry", "message":
                                     "An entry is awaiting confirmed broker execution."})
        for trade in trades:
            if trade.requires_liquidation:
                result["issues"].append({"code": "entry_liquidation_pending", "ticker": trade.ticker,
                    "message": "An incomplete entry is awaiting confirmed liquidation."})
                result["entry_blocked"] = True
        if not hasattr(self.broker, "account_snapshot"):
            if current_prices is not None:
                result["ledger_unrealized_pnl"] = self.unrealized_pnl(current_prices)
                result["ledger_equity"] = ledger_capital + result["ledger_unrealized_pnl"]
            return result
        snapshot = self.broker.account_snapshot(refresh=refresh)
        result.update(source="alpaca", available=snapshot["available"], fetched_at=snapshot["fetched_at"], mode=snapshot["mode"],
                      account=snapshot["account"], positions=snapshot["positions"], error=snapshot["error"])
        if not snapshot["available"]:
            result.update(status="unavailable", entry_blocked=True,
                          sizing_capital=0.0, available_capital=0.0)
            result["issues"].append({"code": "broker_unavailable", "message": snapshot["error"]})
            return result
        account = snapshot["account"]
        result["broker_equity"] = account["equity"]
        result["sizing_capital"] = max(0.0, min(ledger_capital, account["equity"]))
        result["available_capital"] = max(0.0, min(local_available, account["equity"],
                                                   account["cash"], account["buying_power"]))
        by_ticker = {}
        for trade in trades:
            by_ticker.setdefault(trade.ticker, []).append(trade)
        broker_positions = {position["symbol"]: position for position in snapshot["positions"]}
        for ticker, local_trades in by_ticker.items():
            quantity = sum(trade.quantity for trade in local_trades)
            if not math.isfinite(quantity) or quantity <= 0:
                result["issues"].append({"code": "invalid_ledger_position", "ticker": ticker,
                    "message": "Ledger position has an invalid share quantity."})
                continue
            if len(local_trades) > 1:
                result["issues"].append({"code": "duplicate_ledger_position", "ticker": ticker,
                    "message": "Multiple open ledger trades share one broker position."})
            position = broker_positions.get(ticker)
            if position is None:
                result["issues"].append({"code": "missing_at_broker", "ticker": ticker,
                    "ledger_qty": quantity, "broker_qty": 0.0,
                    "message": "Ledger position is absent at Alpaca; a matching complete exit is unresolved."})
                continue
            if position.get("side") == "short" or not math.isclose(quantity, position["qty"], rel_tol=1e-8, abs_tol=1e-8):
                result["issues"].append({"code": "quantity_mismatch", "ticker": ticker,
                    "ledger_qty": quantity, "broker_qty": position["qty"],
                    "message": "Ledger and broker share quantities differ; execution history needs review."})
            entry = sum(trade.entry_price * trade.quantity for trade in local_trades) / quantity
            if not math.isclose(entry, position["avg_entry_price"], rel_tol=1e-6, abs_tol=0.01):
                result["issues"].append({"code": "cost_basis_mismatch", "ticker": ticker,
                    "ledger_entry_price": entry, "broker_entry_price": position["avg_entry_price"],
                    "message": "Ledger and broker entry cost differ; execution history needs review."})
        for ticker, position in broker_positions.items():
            if ticker not in by_ticker:
                result["issues"].append({"code": "untracked_broker_position", "ticker": ticker,
                    "ledger_qty": 0.0, "broker_qty": position["qty"],
                    "message": "Alpaca holds shares outside this ledger; they have not been imported or sold."})
        for order in snapshot["orders"]:
            if order["side"] != "sell" or order["symbol"] not in by_ticker:
                result["issues"].append({"code": "untracked_broker_order", "ticker": order["symbol"],
                    "message": "An open broker order is not a tracked position's exit."})
        if (account.get("status") not in (None, "ACTIVE") or account.get("currency") not in (None, "USD")
                or any(account.get(field) for field in ("trading_blocked", "account_blocked", "trade_suspended_by_user"))):
            result["issues"].append({"code": "account_restricted", "message":
                                     "Alpaca reports an account restriction or unsupported account currency."})
        marks = {position["symbol"]: position["current_price"] for position in snapshot["positions"]
                 if position["current_price"] is not None}
        if current_prices:
            # Explicit quotes are a fallback; broker marks take precedence.
            marks = {**current_prices, **marks}
        if all(trade.ticker in marks for trade in trades):
            result["ledger_unrealized_pnl"] = sum(trade.unrealized_pnl(marks[trade.ticker]) for trade in trades)
            result["ledger_equity"] = ledger_capital + result["ledger_unrealized_pnl"]
            result["equity_difference"] = account["equity"] - result["ledger_equity"]
        result["entry_blocked"] = bool(result["issues"])
        result["status"] = "mismatch" if result["entry_blocked"] else "ok"
        return result

    @property
    def crypto_capital_deployed(self) -> float:
        """Margin committed to crypto positions (see capital_deployed)."""
        return sum(
            t.entry_price * t.quantity
            for t in self.open_trades if t.asset_type == "crypto"
        ) / self._execution_leverage

    @property
    def open_risk(self) -> float:
        total = 0.0
        for trade in self.open_trades:
            risk = max(self._initial_risk(trade), 0.0)
            original_stop = max(0.0, trade.entry_price - risk)
            fees = (sell_regulatory_fee(original_stop, trade.quantity)
                    if trade.asset_type == "stock" else 0.0)
            if trade.asset_type == "crypto":
                fees += trade.entry_fee + crypto_trading_fee(
                    original_stop * (1 - config.FEE_SLIPPAGE_PCT),
                    trade.quantity, trade.crypto_fee_pct,
                )
            total += (risk + original_stop * config.FEE_SLIPPAGE_PCT) * trade.quantity + fees
        return total

    def can_open(self) -> bool:
        if self.ledger.get_pending_entries() or any(t.requires_liquidation for t in self.open_trades):
            return False
        slot_ok = self.position_count < config.MAX_POSITIONS
        account = self.account_status(refresh=True)
        if account["entry_blocked"]:
            logger.warning("New entries paused: %s", "; ".join(issue["message"] for issue in account["issues"]))
            return False
        size = account["sizing_capital"] * config.POSITION_SIZE_PCT
        capital_ok = account["sizing_capital"] > 0 and account["available_capital"] >= size * 0.5
        return slot_ok and capital_ok

    # ── Trade actions ──────────────────────────────────────────────────────

    def reconcile_pending_entries(self) -> None:
        """Resolve durable entries without starving exit monitoring on errors."""
        if not hasattr(self.broker, "recover_entry"):
            return
        for intent in self.ledger.get_pending_entries():
            try:
                fill = self.broker.recover_entry(intent["client_order_id"])
                if fill is None:
                    self.ledger.clear_pending_entry(intent["client_order_id"])
                else:
                    self._record_entry(intent, fill, intent["client_order_id"])
            except (PendingEntryError, ValueError, KeyError, TypeError) as exc:
                logger.error("Pending entry %s retained: %s", intent["ticker"], exc)

    def _record_entry(self, intent, fill, pending_entry_id=None):
        crypto_fee_pct = intent.get("crypto_fee_pct", 0.0)
        return self.ledger.open_trade(
            ticker=intent["ticker"], asset_type=intent["asset_type"],
            entry_price=fill.price, quantity=fill.qty, stop_loss=intent["stop_loss"],
            take_profit=intent["take_profit"], signals=intent["signals"],
            strategy=intent["strategy"], requires_liquidation=fill.requires_liquidation,
            entry_time=fill.filled_at, pending_entry_id=pending_entry_id,
            entry_fee=crypto_trading_fee(fill.price, fill.qty, crypto_fee_pct),
            crypto_fee_pct=crypto_fee_pct,
        )

    def _close_fill(self, trade, price, reason):
        if hasattr(self.broker, "recover_entry"):
            return self.broker.close(trade.ticker, price, reason,
                                     expected_qty=trade.quantity, opened_after=trade.entry_time,
                                     expected_entry_price=trade.entry_price)
        return self.broker.close(trade.ticker, price, reason)

    def open_position(self, analysis: Analysis) -> Optional[Trade]:
        if not self.can_open():
            return None
        if analysis.ticker in self.open_tickers:
            return None

        # Size against the expected fill (signal price + slippage); the
        # broker reports the actual fill price/qty it achieved.
        expected_fill = analysis.entry * (1 + config.FEE_SLIPPAGE_PCT)
        if (not all(math.isfinite(value) for value in (expected_fill, analysis.stop_loss, analysis.take_profit))
                or not 0 < analysis.stop_loss < expected_fill < analysis.take_profit):
            logger.info("SKIP %s: invalid entry, stop or target", analysis.ticker)
            return None
        size_pct = (config.SWING_POSITION_SIZE_PCT if analysis.strategy == "swing"
                    else config.POSITION_SIZE_PCT)
        account = self.account_status(refresh=False)
        crypto_fee_pct = (config.CRYPTO_TAKER_FEE_PCT
                          if analysis.asset_type == "crypto" and not self.broker.manages_exits else 0.0)
        quantity = position_quantity(
            capital=account["sizing_capital"], available=account["available_capital"],
            entry=expected_fill, stop=analysis.stop_loss, target=analysis.take_profit,
            leverage=self._execution_leverage, position_pct=size_pct,
            risk_pct=config.RISK_PER_TRADE_PCT,
            portfolio_risk_pct=config.MAX_PORTFOLIO_RISK_PCT,
            open_risk=self.open_risk, slippage=config.FEE_SLIPPAGE_PCT,
            entry_fee_per_share=crypto_trading_fee(expected_fill, 1.0, crypto_fee_pct),
            sell_fee_per_share=(sell_regulatory_fee(analysis.stop_loss, 1.0)
                               if analysis.asset_type == "stock" else crypto_trading_fee(
                                   analysis.stop_loss * (1 - config.FEE_SLIPPAGE_PCT), 1.0, crypto_fee_pct)),
        )
        if quantity <= 0:
            logger.info("SKIP %s: invalid levels or risk budget exhausted", analysis.ticker)
            return None
        margin = quantity * expected_fill / self._execution_leverage

        # Crypto trades 24/7; without a budget it would consume all buying
        # power overnight and leave nothing for the stock session open.
        if analysis.asset_type == "crypto":
            crypto_budget = self.capital * config.CRYPTO_MAX_CAPITAL_PCT
            if self.crypto_capital_deployed + margin > crypto_budget:
                logger.info(
                    "SKIP  %-8s — crypto budget reached "
                    "($%.0f of $%.0f committed)",
                    analysis.ticker, self.crypto_capital_deployed, crypto_budget,
                )
                return None

        intent = {key: getattr(analysis, key) for key in
                  ("ticker", "asset_type", "entry", "stop_loss", "take_profit", "signals", "strategy")}
        intent["quantity"] = quantity
        intent["crypto_fee_pct"] = crypto_fee_pct
        client_id = None
        options = {}
        if hasattr(self.broker, "recover_entry"):
            client_id = "trader-" + uuid4().hex
            self.ledger.create_pending_entry(client_id, intent)
            options["client_order_id"] = client_id
        try:
            fill = self.broker.open(analysis.ticker, quantity, entry_hint=analysis.entry,
                                    stop=analysis.stop_loss, tp=analysis.take_profit, **options)
        except PendingEntryError as exc:
            logger.error("Pending entry %s retained: %s", analysis.ticker, exc)
            return None
        if fill is None:
            if client_id:
                self.ledger.clear_pending_entry(client_id)
            return None

        trade = self._record_entry(intent, fill, client_id)
        if trade is None:
            return None
        if trade.requires_liquidation:
            # Record the real partial fill before attempting a wind-down. If
            # the request fails, this durable flag survives a process restart.
            exit_fill = self._close_fill(trade, fill.price, "partial_fill_exit")
            if exit_fill is not None:
                self._record_close(trade, exit_fill.price, exit_fill.reason or "partial_fill_exit", exit_fill.filled_at)
            else:
                logger.error("%s partial fill requires liquidation; retained for retry", trade.ticker)
            return None
        logger.info(
            "OPEN  %-8s @ $%8.2f  SL $%8.2f  TP $%8.2f  qty %.3f  [%s, %s]",
            analysis.ticker, fill.price, analysis.stop_loss,
            analysis.take_profit, fill.qty, self.broker.name, analysis.strategy,
        )
        return trade

    def _initial_risk(self, trade: Trade) -> float:
        """Actual initial fill-to-stop risk; legacy rows retain their old fallback."""
        if trade.initial_risk is not None:
            return trade.initial_risk
        # Legacy rows have no original stop. Preserve their historical trailing
        # behavior until they close; all new trades persist actual initial risk.
        return (trade.take_profit - trade.entry_price) / config.TAKE_PROFIT_R_MULT

    def _record_close(self, trade: Trade, gross_price: float, reason: str, filled_at=None) -> Trade:
        """Record a close net of Alpaca sell-side regulatory fees (SEC +
        FINRA TAF). `gross_price` is the executed fill; the fee is folded
        into the effective exit price so realized PnL / pnl_pct reflect every
        real cost (buys are fee-free; spread/slippage is already in the fill).
        """
        reg_fee = (sell_regulatory_fee(gross_price, trade.quantity)
                   if trade.asset_type == "stock" else 0.0)
        net_price = gross_price - (reg_fee / trade.quantity if trade.quantity else 0.0)
        exit_fee = (crypto_trading_fee(gross_price, trade.quantity, trade.crypto_fee_pct)
                    if trade.asset_type == "crypto" else 0.0)
        return self.ledger.close_trade(trade.id, net_price, reason, exit_time=filled_at, exit_fee=exit_fee)

    def _swing_exit_reason(
        self, trade: Trade, price: float,
        swing_levels: Optional[dict[str, float]], now: Optional[datetime],
    ) -> Optional[str]:
        """Rule exits for swing trades, evaluated in the last 15 minutes of
        a session (EOD_CLOSE_TIME..MARKET_CLOSE) on sessions AFTER entry:
        - "swing_exit": price above the mean of the prior 4 daily closes,
          i.e. today's close lifts the 5-day SMA (the Connors exit)
        - "time_exit": SWING_MAX_HOLD_DAYS sessions elapsed
        Unknown level (no scan yet this session) -> no rule exit; the
        stop / target legs still protect the position."""
        now = now or datetime.now(ET)
        if now.weekday() >= 5:
            return None
        if not (config.EOD_CLOSE_TIME <= now.time() <= config.MARKET_CLOSE):
            return None
        entry_day = datetime.fromisoformat(trade.entry_time).date()
        held = int(np.busday_count(entry_day, now.date()))   # sessions since entry
        if held < 1:
            return None
        level = (swing_levels or {}).get(trade.ticker)
        if level is not None and price > level:
            return "swing_exit"
        if held >= config.SWING_MAX_HOLD_DAYS:
            return "time_exit"
        return None

    def check_exits(
        self, current_prices: dict[str, float],
        swing_levels: Optional[dict[str, float]] = None,
        now: Optional[datetime] = None,
    ) -> list[Trade]:
        """
        Close positions that hit stop-loss or take-profit.

        Swing trades additionally exit by rule (see _swing_exit_reason);
        `swing_levels` maps ticker -> mean of the prior 4 daily closes,
        supplied by the bot from its latest scan.
        R-based trailing: once gain >= PROFIT_TRAIL_TRIGGER_R * R, the stop
        trails PROFIT_TRAIL_DISTANCE_R * R below the observed price.
        The stop only ever moves up — it never retracts.

        When the broker manages exits (server-side bracket legs), exits the
        broker already executed are reconciled into the ledger and trailing
        raises the broker's stop order; the local stop/target/margin-call
        checks run only for the simulated broker.

        A missing broker position with no matching confirmed execution stays
        unresolved in the ledger. Market quotes cannot establish an exit fill.
        """
        self.reconcile_pending_entries()
        closed: list[Trade] = []
        for trade in self.open_trades:
            exec_broker: Broker = self.broker

            # ── Broker-side exits (authoritative when managed) ─────────────
            if self.broker.manages_exits:
                if hasattr(self.broker, "recover_entry"):
                    fill = self.broker.detect_exit(trade.ticker, expected_qty=trade.quantity,
                                                   opened_after=trade.entry_time)
                else:
                    fill = self.broker.detect_exit(trade.ticker)
                if fill is not None:
                    reason = fill.reason or "manual_close"
                    # A stop at/above entry can only be a trailed stop
                    # (initial stops are strictly below entry).
                    if reason == "stop_loss" and trade.stop_loss >= trade.entry_price:
                        reason = "trail_stop"
                    closed_trade = self._record_close(trade, fill.price, reason, fill.filled_at)
                    logger.info(
                        "CLOSE %-8s @ $%8.2f  PnL $%+.2f (%+.1f%%)  [%s @ %s]",
                        trade.ticker, fill.price, closed_trade.pnl or 0,
                        closed_trade.pnl_pct or 0, reason, self.broker.name,
                    )
                    closed.append(closed_trade)
                    self._orphan_strikes.pop(trade.ticker, None)
                    continue

                # ── Orphan tracking ────────────────────────────────────────
                has = self.broker.has_position(trade.ticker)
                if has is False:
                    n = self._orphan_strikes.get(trade.ticker, 0) + 1
                    self._orphan_strikes[trade.ticker] = n
                    if n == self.ORPHAN_STRIKES:
                        logger.error("%s: broker is flat but matching executions are unresolved; "
                                     "retaining the ledger trade for reconciliation", trade.ticker)
                elif has is True:
                    self._orphan_strikes.pop(trade.ticker, None)
                # has is None → transport error, leave the count unchanged

                if has is not True:
                    continue  # no managed exit or stop mutation on unknown/missing exposure

            price = current_prices.get(trade.ticker)
            if trade.requires_liquidation:
                # A canceled bracket may leave no stop. Retry independently of
                # signal windows or quote availability (the broker fills at market).
                fill = self._close_fill(trade, price or 0.0, "partial_fill_exit")
                if fill is not None:
                    closed.append(self._record_close(trade, fill.price,
                                                     fill.reason or "partial_fill_exit", fill.filled_at))
                continue
            if price is None:
                logger.warning(
                    "No price for %s — exits unchecked this cycle", trade.ticker
                )
                continue

            # ── R-based trailing stop ──────────────────────────────────────
            r = self._initial_risk(trade)
            gain = price - trade.entry_price
            if r > 0 and gain >= config.PROFIT_TRAIL_TRIGGER_R * r:
                new_stop = price - config.PROFIT_TRAIL_DISTANCE_R * r
                if new_stop > trade.stop_loss:
                    # Broker first: the ledger must never claim a tighter stop
                    # than the one actually resting at the broker.
                    options = ({"expected_qty": trade.quantity, "expected_entry_price": trade.entry_price}
                               if hasattr(exec_broker, "account_snapshot") else {})
                    if exec_broker.raise_stop(trade.ticker, new_stop, **options):
                        self.ledger.update_stop_loss(trade.id, new_stop)
                        logger.info(
                            "TRAIL %-8s  +%.1fR → stop raised $%.2f → $%.2f",
                            trade.ticker, gain / r, trade.stop_loss, new_stop,
                        )
                        # Refresh so the stop-loss check below sees the new value
                        trade = self.ledger.get_trade(trade.id)  # type: ignore[assignment]

            # ── Swing rule / time exits (bot-initiated, any broker) ───────
            if trade.strategy == "swing":
                reason = self._swing_exit_reason(trade, price, swing_levels, now)
                if reason is not None:
                    fill = (self._close_fill(trade, price, reason) if exec_broker is self.broker
                            else exec_broker.close(trade.ticker, price, reason))
                    if fill is not None:
                        closed_trade = self._record_close(trade, fill.price, reason, fill.filled_at)
                        logger.info(
                            "CLOSE %-8s @ $%8.2f  PnL $%+.2f (%+.1f%%)  [%s @ %s]",
                            trade.ticker, fill.price, closed_trade.pnl or 0,
                            closed_trade.pnl_pct or 0, reason, exec_broker.name,
                        )
                        closed.append(closed_trade)
                        self._orphan_strikes.pop(trade.ticker, None)
                    continue   # a failed close is retried next cycle

            if exec_broker.manages_exits:
                continue   # stop/target execution lives at the broker

            # ── Local exit checks (simulated broker only) ──────────────────
            # Broker liquidation level: loss = MARGIN_CALL_LOSS of committed
            # margin. Far below the stop at leverage 1; binds first only when
            # levered enough that margin runs out before the stop is reached.
            mc_price = trade.entry_price * (1 - config.MARGIN_CALL_LOSS / config.LEVERAGE)
            eff_stop = max(trade.stop_loss, mc_price)
            if price <= eff_stop:
                # A stop at/above entry can only be a trailed stop (initial
                # stops are strictly below entry) — label it separately so
                # signal quality can be analysed later.
                if trade.stop_loss >= trade.entry_price:
                    reason = "trail_stop"
                elif mc_price > trade.stop_loss:
                    reason = "margin_call"
                else:
                    reason = "stop_loss"
            elif price >= trade.take_profit:
                reason = "take_profit"
            else:
                continue

            fill = (self._close_fill(trade, price, reason) if exec_broker is self.broker
                    else exec_broker.close(trade.ticker, price, reason))
            if fill is None:
                continue
            closed_trade = self._record_close(trade, fill.price, reason, fill.filled_at)
            logger.info(
                "CLOSE %-8s @ $%8.2f  PnL $%+.2f (%+.1f%%)  [%s @ %s]",
                trade.ticker, price, closed_trade.pnl or 0,
                closed_trade.pnl_pct or 0, reason, exec_broker.name,
            )
            closed.append(closed_trade)
            self._orphan_strikes.pop(trade.ticker, None)
        return closed

    def eod_close_stocks(self, current_prices: dict[str, float]) -> list[Trade]:
        """Force-close open stock positions (called at 15:45 ET).
        Positions the broker can't fill are left open (never faked as
        break-even) — the caller retries until none remain."""
        closed: list[Trade] = []
        for trade in self.open_trades:
            if trade.asset_type != "stock":
                continue
            exec_broker: Broker = self.broker
            if (exec_broker.manages_exits and not hasattr(exec_broker, "recover_entry")
                    and exec_broker.has_position(trade.ticker) is not True):
                # A quote cannot prove a real execution or its proceeds.
                logger.error("EOD: %s broker exposure missing or unknown; retaining unresolved ledger trade", trade.ticker)
                continue
            price = current_prices.get(trade.ticker)
            if price is None and not exec_broker.manages_exits:
                # The simulator needs a price to fill against; a managing
                # broker liquidates at market without one.
                logger.warning(
                    "EOD: no price for %s — leaving open, will retry", trade.ticker
                )
                continue
            fill = (self._close_fill(trade, price or 0.0, "eod_close") if exec_broker is self.broker
                    else exec_broker.close(trade.ticker, price or 0.0, "eod_close"))
            if fill is None:
                logger.warning(
                    "EOD: close failed for %s — leaving open, will retry",
                    trade.ticker,
                )
                continue
            closed_trade = self._record_close(
                trade, fill.price, fill.reason or "eod_close", fill.filled_at
            )
            logger.info(
                "EOD   %-8s @ $%8.2f  PnL $%+.2f (%+.1f%%)",
                trade.ticker, price, closed_trade.pnl or 0, closed_trade.pnl_pct or 0,
            )
            closed.append(closed_trade)
        return closed

    def unrealized_pnl(self, current_prices: dict[str, float]) -> float:
        return sum(
            (current_prices.get(t.ticker, t.entry_price) - t.entry_price) * t.quantity
            for t in self.open_trades
        )
