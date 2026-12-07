#!/usr/bin/env python3
"""
FastAPI dashboard server.

Serves BOTH bot instances from one process:
  /        + /api/...         → stock instance  (config.DB_PATH)
  /crypto  + /api/crypto/...  → crypto instance (config.CRYPTO_DB_PATH)
  /forex   + /api/forex/...   → forex week page uploaded by the experiment

Each bot writes its own ledger; this server only reads them — run all three
processes simultaneously:

  python main.py                                     # stock bot
  ENABLE_STOCKS=0 ENABLE_CRYPTO=1 \
    DB_PATH=ledger-crypto.db STARTING_CAPITAL=1000 \
    BROKER=paper python main.py                      # crypto bot
  python server.py                                   # this server
  open http://localhost:5000
"""

import os
import sys
from datetime import datetime

import pytz
import uvicorn
from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, os.path.dirname(__file__))

import config
from src.broker import SimBroker, make_broker
from src.data import get_current_prices
from src.forex_page import ForexPage, make_forex_api
from src.ledger import Ledger
from src.portfolio import Portfolio

app = FastAPI(title="Day Trader Bot", docs_url=None, redoc_url=None)
ET = pytz.timezone("America/New_York")

# Live prices are TTL-cached inside src.data.get_current_prices, so page
# refreshes don't hammer yfinance.


def _stock_market_open() -> bool:
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return False
    return config.MARKET_OPEN <= now.time() <= config.MARKET_CLOSE


# ── API (one router per bot instance) ─────────────────────────────────────────

def make_api(ledger: Ledger, portfolio: Portfolio, starting_capital: float,
             always_open: bool) -> APIRouter:
    """Endpoints bound to one instance's ledger. `always_open` marks the
    24/7 crypto market (the stock instance follows US session hours)."""
    router = APIRouter()

    def account_view():
        return portfolio.account_status(refresh=False)

    def broker_positions(view):
        """Show broker holdings, including exposure missing from the ledger."""
        trades = {t.ticker: t for t in portfolio.open_trades}
        output = []
        for p in view["positions"]:
            trade = trades.get(p["symbol"])
            price, entry, quantity = p["current_price"], p["avg_entry_price"], p["qty"]
            matched = (trade is not None and abs(trade.quantity - quantity) < 1e-6
                       and abs(trade.entry_price - entry) <= max(0.01, entry * 1e-6))
            output.append({
                "id": trade.id if trade else None,
                "ticker": p["symbol"], "asset_type": "stock",
                "entry_price": entry, "current_price": price, "quantity": quantity,
                "market_value": p["market_value"],
                "stop_loss": trade.stop_loss if matched else None,
                "take_profit": trade.take_profit if matched else None,
                "unrealized_pnl": p["unrealized_pl"],
                "unrealized_pnl_pct": (p["unrealized_pl"] / abs(entry * quantity) * 100
                                       if p["unrealized_pl"] is not None else None),
                "entry_time": trade.entry_time[11:16] if trade else "—",
                "strategy": trade.strategy if trade else None,
                "source": "alpaca", "ledger_matched": matched,
            })
        return output

    @router.get("/status")
    def status():
        scans = ledger.get_scan_results(1)
        last_scan = scans[0]["scanned_at"][11:16] if scans else None
        open_trades = portfolio.open_trades
        pending_entries = ledger.get_pending_entries()
        account = account_view()
        unrealized = 0.0
        broker_mode = portfolio.broker.name == "alpaca"
        if broker_mode:
            unrealized = (sum(p["unrealized_pl"] for p in account["positions"])
                          if account["available"] and all(p["unrealized_pl"] is not None
                                                         for p in account["positions"]) else None)
        elif open_trades:
            prices = get_current_prices([t.ticker for t in open_trades])
            unrealized = portfolio.unrealized_pnl(prices)
        return {
            "version": config.VERSION,
            "time": datetime.now(ET).strftime("%H:%M:%S"),
            "timezone": "ET",
            "market_open": True if always_open else _stock_market_open(),
            "capital": round(portfolio.capital, 2),
            "starting_capital": starting_capital,
            "capital_deployed": round(portfolio.capital_deployed, 2),
            "available_capital": round(account["available_capital"], 2),
            "unrealized_pnl": round(unrealized, 2) if unrealized is not None else None,
            "position_count": (len(account["positions"]) if account["available"] else None)
                              if broker_mode else portfolio.position_count,
            "ledger_position_count": portfolio.position_count,
            "account": account,
            "equity": account["account"]["equity"] if broker_mode and account["available"]
                      else (None if broker_mode else round(portfolio.capital + unrealized, 2)),
            "valuation_source": "alpaca" if broker_mode else "simulator",
            "pending_entry_count": len(pending_entries),
            "entry_recovery_pending": bool(pending_entries) or any(
                t.requires_liquidation for t in open_trades
            ),
            "max_positions": config.MAX_POSITIONS,
            "last_scan_time": last_scan,
        }

    @router.get("/positions")
    def positions():
        if portfolio.broker.name == "alpaca":
            account = account_view()
            return broker_positions(account) if account["available"] else []
        trades = portfolio.open_trades
        if not trades:
            return []
        prices = get_current_prices([t.ticker for t in trades])
        return [
            {
                "id": t.id,
                "ticker": t.ticker,
                "asset_type": t.asset_type,
                "entry_price": round(t.entry_price, 4),
                "current_price": round(prices.get(t.ticker, t.entry_price), 4),
                "quantity": round(t.quantity, 4),
                "stop_loss": round(t.stop_loss, 4),
                "take_profit": round(t.take_profit, 4),
                "unrealized_pnl": round(
                    (prices.get(t.ticker, t.entry_price) - t.entry_price) * t.quantity, 2
                ),
                "unrealized_pnl_pct": round(
                    (prices.get(t.ticker, t.entry_price) - t.entry_price) / t.entry_price * 100, 2
                ),
                "entry_time": t.entry_time[11:16] if t.entry_time else "—",
                "strategy": t.strategy,
                "source": "simulator",
                "ledger_matched": True,
            }
            for t in trades
        ]

    @router.get("/scans")
    def scans():
        return ledger.get_scan_results(25)

    @router.get("/trades")
    def trades():
        return [
            {
                "ticker": t.ticker,
                "asset_type": t.asset_type,
                "entry_price": round(t.entry_price, 4),
                "exit_price": round(t.exit_price, 4) if t.exit_price is not None else None,
                "pnl": round(t.pnl, 2) if t.pnl is not None else None,
                "pnl_pct": round(t.pnl_pct, 2) if t.pnl_pct is not None else None,
                "exit_reason": t.exit_reason,
                "strategy": t.strategy,
                "entry_time": t.entry_time[5:16].replace("T", " ") if t.entry_time else "—",
                "exit_time": t.exit_time[5:16].replace("T", " ") if t.exit_time else "—",
            }
            for t in ledger.get_recent_trades(40)
        ]

    @router.get("/stats")
    def stats():
        s = ledger.get_stats()
        out = {k: round(v, 2) if isinstance(v, float) else v for k, v in s.items()}
        today = ledger.get_stats_for_day(datetime.now(ET).strftime("%Y-%m-%d"))
        out["today"] = {k: round(v, 2) if isinstance(v, float) else v
                        for k, v in today.items()}
        return out

    return router


if getattr(config, "STOCK_STRATEGY", "legacy") in ("monthly_rotation", "income", "tactical"):
    from src.rotation_dashboard import RotationDashboard, make_rotation_api
    from src.rotation_execution import PaperAlpacaREST

    try:
        _rotation_broker = PaperAlpacaREST(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY,
                                         config.ALPACA_BASE_URL)
    except ValueError:
        _rotation_broker = None
    _rotation_dashboard = RotationDashboard(
        config.ROTATION_DB_PATH, _rotation_broker, starting_capital=config.STARTING_CAPITAL)
    app.include_router(make_rotation_api(_rotation_dashboard), prefix="/api")
else:
    _stock_ledger = Ledger(config.DB_PATH)
    _stock_portfolio = Portfolio(_stock_ledger, broker=make_broker())
    app.include_router(
        make_api(_stock_ledger, _stock_portfolio,
                 config.STARTING_CAPITAL, always_open=False),
        prefix="/api",
    )

_crypto_ledger = Ledger(config.CRYPTO_DB_PATH)
app.include_router(
    make_api(_crypto_ledger,
             Portfolio(_crypto_ledger,
                       broker=SimBroker(),
                       starting_capital=config.CRYPTO_STARTING_CAPITAL),
             config.CRYPTO_STARTING_CAPITAL, always_open=True),
    prefix="/api/crypto",
)

# The forex week experiment trades on another machine and uploads its page.
app.include_router(
    make_forex_api(ForexPage(config.FOREX_PAGE_PATH, config.FOREX_PUBLISH_TOKEN)),
    prefix="/api/forex",
)


# ── Frontend ───────────────────────────────────────────────────────────────────

# Same single-page app as / — it switches instance by pathname.
@app.get("/crypto")
@app.get("/forex")
def instance_page():
    return FileResponse("static/index.html")


# Static frontend — must be registered last
app.mount("/", StaticFiles(directory="static", html=True), name="static")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=5000, log_level="warning")
