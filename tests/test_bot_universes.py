"""Scan-universe selection: crypto must be scanned around the clock — from
the first cycle, on weekends, and outside US market hours — while stocks
stay gated on the (pre-EOD) session. A regression here would leave the
crypto instance idle until the stock market opened."""

import config
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from src.bot import TradingBot, ET, universes_to_scan
from src.universe import CRYPTO, STOCKS


def crypto_instance(monkeypatch):
    monkeypatch.setattr(config, "ENABLE_STOCKS", False)
    monkeypatch.setattr(config, "ENABLE_CRYPTO", True)


def stock_instance(monkeypatch):
    monkeypatch.setattr(config, "ENABLE_STOCKS", True)
    monkeypatch.setattr(config, "ENABLE_CRYPTO", False)


def test_crypto_scans_regardless_of_session(monkeypatch):
    crypto_instance(monkeypatch)
    for session_open in (True, False):
        stocks, crypto = universes_to_scan(session_open)
        assert crypto == CRYPTO
        assert stocks == []


def test_stocks_scan_only_during_session(monkeypatch):
    stock_instance(monkeypatch)
    assert universes_to_scan(True) == (STOCKS, [])
    assert universes_to_scan(False) == ([], [])


def test_dual_instance_outside_session_still_scans_crypto(monkeypatch):
    monkeypatch.setattr(config, "ENABLE_STOCKS", True)
    monkeypatch.setattr(config, "ENABLE_CRYPTO", True)
    assert universes_to_scan(False) == ([], CRYPTO)
    assert universes_to_scan(True) == (STOCKS, CRYPTO)


def scheduled_bot(monkeypatch, now):
    """No constructor: tests must never open the configured live ledger."""
    bot = TradingBot.__new__(TradingBot)
    bot._last_monitor = None
    bot._last_scan = None
    bot._last_display = None
    bot._last_analyses = []
    bot._stock_exit_levels = {}
    bot._stock_exit_levels_session = None
    bot._eod_closed_today = False
    bot._eod_session_date = now.date()
    monkeypatch.setattr(bot, "_now", lambda: now)
    return bot


def test_due_monitor_runs_even_when_scan_fails(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 11))
    bot = scheduled_bot(monkeypatch, now)
    calls = []
    monkeypatch.setattr(bot, "run_monitor", lambda: calls.append("monitor"))
    monkeypatch.setattr(bot, "eod_close_due", lambda: False)

    def failing_scan(*args):
        calls.append("scan")
        raise RuntimeError("entry failure")

    monkeypatch.setattr(bot, "run_scan", failing_scan)
    with pytest.raises(RuntimeError, match="entry failure"):
        bot._run_cycle()
    assert calls == ["monitor", "scan"]


def test_eod_flag_resets_when_premarket_was_missed(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 15, 50))
    bot = scheduled_bot(monkeypatch, now)
    bot._eod_session_date = now.date() - timedelta(days=1)
    bot._eod_closed_today = True
    bot._last_monitor = bot._last_scan = bot._last_display = now
    monkeypatch.setattr(config, "EOD_CLOSE_STOCKS", True)
    closes = []
    monkeypatch.setattr(bot, "run_eod_close", lambda: closes.append("close"))
    bot._run_cycle()
    assert closes == ["close"]


def test_slow_scan_checks_due_exits_before_entry(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 11))
    bot = scheduled_bot(monkeypatch, now)
    calls = []
    analysis = SimpleNamespace(asset_type="stock", strategy="momentum", ticker="TEST")
    bot.ledger = SimpleNamespace(save_scan_results=lambda analyses: None)
    bot.portfolio = SimpleNamespace(
        open_tickers=set(), can_open=lambda: True,
        open_position=lambda analysis: calls.append("entry"),
    )
    monkeypatch.setattr("src.bot.scan_universe", lambda *args: [analysis])
    monkeypatch.setattr("src.bot.get_buy_candidates", lambda *args: [analysis])
    monkeypatch.setattr(bot, "run_monitor", lambda: calls.append("monitor"))
    monkeypatch.setattr(bot, "eod_close_due", lambda: False)
    bot.run_scan(["TEST"], [])
    assert calls == ["monitor", "entry"]


@pytest.mark.parametrize("strategy,hour", [("momentum", 12), ("swing", 10)])
def test_entry_cutoff_rechecked_after_candidates_selected(monkeypatch, strategy, hour):
    now = ET.localize(datetime(2026, 9, 15, hour))
    bot = scheduled_bot(monkeypatch, now)
    bot._last_monitor = now
    analysis = SimpleNamespace(asset_type="stock", strategy=strategy, ticker="TEST")
    entries = []
    bot.ledger = SimpleNamespace(save_scan_results=lambda analyses: None)
    bot.portfolio = SimpleNamespace(
        open_tickers=set(), can_open=lambda: True,
        open_position=lambda analysis: entries.append(analysis.ticker),
    )
    monkeypatch.setattr("src.bot.scan_universe", lambda *args: [analysis])
    monkeypatch.setattr("src.bot.get_buy_candidates", lambda *args: [analysis])
    monkeypatch.setattr(bot, "eod_close_due", lambda: False)
    bot.run_scan(["TEST"], [])
    assert entries == []


def swing_monitor_bot(monkeypatch, portfolio, ledger):
    state = {"now": ET.localize(datetime(2026, 9, 15, 15, 40)), "price": 101.0}
    bot = scheduled_bot(monkeypatch, state["now"])
    monkeypatch.setattr(bot, "_now", lambda: state["now"])
    bot.portfolio = portfolio
    bot.ledger = ledger
    trade = ledger.open_trade(
        ticker="SW", asset_type="stock", entry_price=100.0, quantity=1.0,
        stop_loss=90.0, take_profit=130.0, signals=[], strategy="swing",
    )
    # Predate both test sessions without depending on wall-clock execution.
    ledger._conn.execute("UPDATE trades SET entry_time=? WHERE id=?",
                         ("2026-09-14T10:00:00-04:00", trade.id))
    ledger._conn.commit()
    monkeypatch.setattr(ledger, "save_scan_results", lambda analyses: None)
    monkeypatch.setattr("src.bot.get_current_prices", lambda tickers: {"SW": state["price"]})
    monkeypatch.setattr("src.bot.get_buy_candidates", lambda *args: [])
    monkeypatch.setattr(config, "EOD_CLOSE_STOCKS", False)
    return bot, state


@pytest.mark.parametrize("followup_scan", [[], [SimpleNamespace(asset_type="crypto", ticker="BTC-USD")]])
def test_swing_exit_levels_survive_post_eod_empty_or_crypto_scan(
        monkeypatch, portfolio, ledger, followup_scan):
    bot, state = swing_monitor_bot(monkeypatch, portfolio, ledger)
    scans = iter([
        [SimpleNamespace(asset_type="stock", ticker="SW", swing_exit_level=102.0)],
        followup_scan,
    ])
    monkeypatch.setattr("src.bot.scan_universe", lambda *args: next(scans))
    bot.run_scan(["SW"], [])                         # caches today's daily level

    state["now"] = ET.localize(datetime(2026, 9, 15, 15, 45))
    bot.run_scan([], ["BTC-USD"] if followup_scan else [])
    assert len(portfolio.open_trades) == 1          # price 101 below level 102

    state["now"] = ET.localize(datetime(2026, 9, 15, 15, 50))
    state["price"] = 103.0
    bot.run_monitor()
    assert portfolio.open_trades == []
    assert ledger.get_recent_trades(1)[0].exit_reason == "swing_exit"


def test_prior_session_swing_level_rejected_before_fresh_stock_scan(
        monkeypatch, portfolio, ledger):
    bot, state = swing_monitor_bot(monkeypatch, portfolio, ledger)
    monkeypatch.setattr("src.bot.scan_universe", lambda *args: [
        SimpleNamespace(asset_type="stock", ticker="SW", swing_exit_level=102.0),
    ])
    bot.run_scan(["SW"], [])
    assert bot._stock_exit_levels == {"SW": 102.0}

    # First next-day action is monitoring, before any fresh stock scan.
    state["now"] = ET.localize(datetime(2026, 9, 16, 15, 50))
    state["price"] = 103.0
    bot.run_monitor()
    assert len(portfolio.open_trades) == 1
    assert bot._stock_exit_levels == {}
    assert bot._stock_exit_levels_session == state["now"].date()


def test_cached_levels_follow_et_date_not_utc_date(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 15, 40))
    bot = scheduled_bot(monkeypatch, now)
    bot._session_exit_levels(now)["SW"] = 102.0
    after_utc_midnight = datetime.fromisoformat("2026-09-16T00:10:00+00:00")
    assert bot._session_exit_levels(after_utc_midnight) == {"SW": 102.0}
    after_et_midnight = datetime.fromisoformat("2026-09-16T04:10:00+00:00")
    assert bot._session_exit_levels(after_et_midnight) == {}


def test_pending_entries_reconciled_even_when_ledger_has_no_open_positions(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 11))
    bot = scheduled_bot(monkeypatch, now)
    calls = []
    def reconcile():
        calls.append("reconcile")

    bot.portfolio = SimpleNamespace(open_trades=[], reconcile_pending_entries=reconcile)
    bot.run_monitor()
    assert calls == ["reconcile"]
    assert bot._last_monitor == now


def test_recovered_pending_position_monitored_in_same_cycle(monkeypatch):
    now = ET.localize(datetime(2026, 9, 15, 11))
    bot = scheduled_bot(monkeypatch, now)
    calls = []

    class RecoveringPortfolio:
        open_trades = []

        def reconcile_pending_entries(self):
            calls.append("reconcile")
            self.open_trades = [SimpleNamespace(ticker="RECOVERED")]

        def check_exits(self, prices, swing_levels, now):
            calls.append(("exits", prices))
            return []

    bot.portfolio = RecoveringPortfolio()
    monkeypatch.setattr("src.bot.get_current_prices", lambda tickers: {tickers[0]: 101.0})
    bot.run_monitor()
    assert calls == ["reconcile", ("exits", {"RECOVERED": 101.0})]
