"""Alpaca cost model: the sell-side regulatory fee, and its application in
both the live/paper close path and the backtest simulator."""

import config
import pytest
from src.fees import crypto_trading_fee, sell_regulatory_fee
from tests.test_portfolio import make_analysis


# ── The fee function ──────────────────────────────────────────────────────────

def test_sec_plus_taf():
    # 100 shares @ $50 = $5,000 proceeds
    fee = sell_regulatory_fee(50.0, 100.0, sec_rate=0.0000278,
                              taf_per_share=0.000166, taf_cap=8.30)
    assert abs(fee - (5000 * 0.0000278 + 100 * 0.000166)) < 1e-12  # 0.139 + 0.0166


def test_taf_is_capped():
    fee = sell_regulatory_fee(1.0, 1_000_000.0, sec_rate=0.0,
                              taf_per_share=0.000166, taf_cap=8.30)
    assert fee == 8.30                       # 1M * 0.000166 = 166, capped to 8.30


def test_zero_and_negative_guards():
    assert sell_regulatory_fee(0.0, 100.0) == 0.0
    assert sell_regulatory_fee(50.0, 0.0) == 0.0
    assert sell_regulatory_fee(50.0, -5.0) == 0.0


def test_defaults_come_from_config(monkeypatch):
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", 0.001)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_PER_SHARE", 0.0)
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_CAP", 100.0)
    assert abs(sell_regulatory_fee(100.0, 10.0) - (1000 * 0.001)) < 1e-12


# ── Applied on close (portfolio) ──────────────────────────────────────────────

def test_close_nets_regulatory_fee(portfolio, monkeypatch):
    # Buys are fee-free; only the sell is charged. Use a pure SEC rate for a
    # clean expected value.
    monkeypatch.setattr(config, "ALPACA_SEC_FEE_RATE", 0.001)     # 0.1% of proceeds
    monkeypatch.setattr(config, "ALPACA_FINRA_TAF_PER_SHARE", 0.0)
    portfolio.open_position(make_analysis())          # 15 shares @ $100, no buy fee
    closed = portfolio.check_exits({"TEST": 116.0})   # take-profit; sell 15 @ $116
    fee = 116.0 * 15.0 * 0.001                        # $1.74
    # exit recorded net: 116 - fee/qty
    assert abs(closed[0].exit_price - (116.0 - fee / 15.0)) < 1e-9
    assert abs(closed[0].pnl - ((116.0 - fee / 15.0 - 100.0) * 15.0)) < 1e-6


def test_no_fee_when_rates_zero(portfolio):
    # clean_config zeros the fee rates → close price is the raw fill.
    portfolio.open_position(make_analysis())
    closed = portfolio.check_exits({"TEST": 116.0})   # take-profit
    assert closed[0].exit_price == 116.0


# ── Applied in the backtest ───────────────────────────────────────────────────

def test_backtest_pnl_nets_fees():
    from src.backtest import BTTrade
    from src.fees import sell_regulatory_fee

    t = BTTrade(ticker="X", asset_type="stock", score=70, entry_ts=None,
                entry_px=100.0, qty=10.0, stop=95.0, tp=115.0, r=5.0)
    t.exit_px = 110.0
    gross = (110.0 - 100.0) * 10.0
    t.fees = sell_regulatory_fee(110.0, 10.0, sec_rate=0.0000278,
                                 taf_per_share=0.000166, taf_cap=8.30)
    assert t.fees > 0
    assert abs(t.pnl - (gross - t.fees)) < 1e-12


def test_crypto_commission_is_separate_from_slippage(monkeypatch):
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.0025)
    assert crypto_trading_fee(100, 2) == pytest.approx(0.5)
    assert crypto_trading_fee(100, 2, 0) == 0
    assert crypto_trading_fee(0, 2) == 0


@pytest.mark.parametrize("rate", [-0.1, 1.0, float("nan"), float("inf")])
def test_invalid_crypto_commission_is_rejected(rate):
    with pytest.raises(ValueError):
        crypto_trading_fee(100, 1, rate)


def test_crypto_fees_debit_entry_once_and_survive_restart(portfolio, ledger, monkeypatch):
    from src.portfolio import Portfolio
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.0025)
    trade = portfolio.open_position(make_analysis("BTC-USD", asset_type="crypto"))
    assert trade.entry_price == 100
    assert trade.entry_fee == pytest.approx(3.75)
    assert trade.crypto_fee_pct == 0.0025
    assert portfolio.capital == pytest.approx(9996.25)
    assert portfolio.available_capital == pytest.approx(8496.25)
    assert trade.unrealized_pnl(100) == 0
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.01)
    restarted = Portfolio(ledger, starting_capital=10000)
    assert restarted.capital == pytest.approx(9996.25)
    closed = restarted.check_exits({"BTC-USD": 116})[0]
    assert closed.exit_price == 116  # commissions do not rewrite actual fill price
    assert closed.exit_fee == pytest.approx(4.35)
    assert closed.entry_fee == pytest.approx(3.75)
    assert closed.pnl == pytest.approx(240 - 3.75 - 4.35)
    assert closed.pnl_pct == pytest.approx(closed.pnl / 1500 * 100)
    assert restarted.capital == pytest.approx(10000 + closed.pnl)
    # A repeated reconciliation cannot change immutable realized costs.
    assert ledger.close_trade(closed.id, 999, "retry", exit_fee=999).pnl == closed.pnl


def test_crypto_stop_budget_includes_both_commissions(portfolio, monkeypatch):
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.0025)
    monkeypatch.setattr(config, "FEE_SLIPPAGE_PCT", 0.001)
    monkeypatch.setattr(config, "RISK_PER_TRADE_PCT", 0.005)
    trade = portfolio.open_position(make_analysis("BTC-USD", asset_type="crypto"))
    assert trade.entry_fee > 0
    assert portfolio.open_risk == pytest.approx(50)
    closed = portfolio.check_exits({"BTC-USD": 95})[0]
    assert -closed.pnl == pytest.approx(50)


def test_crypto_backtest_cash_and_ledger_conserve_costs(portfolio, monkeypatch):
    from dataclasses import replace
    from src.backtest import compute_metrics, simulate
    from tests.test_backtest_sim import make_frame, PARAMS
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.0025)
    frame = replace(make_frame([(100, 101, 99, 100)] * 3, ticker="BTC-USD"),
                    asset_type="crypto")
    params = replace(PARAMS, crypto_taker_fee_pct=0.0025, crypto_max_capital_pct=1)
    result = simulate({frame.ticker: frame}, params)
    trade = result.trades[0]
    assert trade.entry_fee == pytest.approx(3.75)
    assert trade.fees == pytest.approx(7.50)
    assert result.equity.iloc[1] == pytest.approx(9996.25)
    assert result.equity.iloc[-1] == pytest.approx(9992.50)
    assert compute_metrics(result)["total_pnl"] == pytest.approx(-7.50)
    live_trade = portfolio.open_position(make_analysis("BTC-USD", asset_type="crypto"))
    closed = portfolio._record_close(live_trade, 100, "backtest_end")
    assert closed.quantity == pytest.approx(trade.qty)
    assert closed.pnl == pytest.approx(trade.pnl)
    assert portfolio.capital == pytest.approx(result.equity.iloc[-1])


def test_crypto_fee_migration_preserves_old_rows(tmp_path):
    from src.ledger import Ledger
    path = str(tmp_path / "legacy-fees.db")
    ledger = Ledger(path)
    old = ledger.open_trade("BTC-USD", "crypto", 100, 1, 95, 115, [])
    for column in ("entry_fee", "exit_fee", "crypto_fee_pct"):
        ledger._conn.execute(f"ALTER TABLE trades DROP COLUMN {column}")
    ledger._conn.commit()
    ledger._conn.close()
    migrated = Ledger(path)
    restored = migrated.get_trade(old.id)
    assert restored.entry_fee == restored.exit_fee == restored.crypto_fee_pct == 0
    assert restored.entry_price == old.entry_price
    assert migrated.close_trade(old.id, 110, "legacy-close").pnl == 10
    migrated._conn.close()


def test_two_ledger_connections_cannot_overwrite_first_close(tmp_path, monkeypatch):
    import threading
    from src.ledger import Ledger
    path = str(tmp_path / "concurrent-close.db")
    first, second = Ledger(path), Ledger(path)
    trade = first.open_trade("BTC-USD", "crypto", 100, 1, 95, 115, [], entry_fee=0.25)
    both_read = threading.Barrier(2)
    first_finished = threading.Event()
    for ledger, waits_for_first in ((first, False), (second, True)):
        original = ledger.get_trade
        state = [0]

        def read(trade_id, original=original, waits_for_first=waits_for_first, state=state):
            stored = original(trade_id)
            state[0] += 1
            if state[0] == 1:
                both_read.wait(timeout=5)
                if waits_for_first:
                    assert first_finished.wait(timeout=5)
            return stored

        monkeypatch.setattr(ledger, "get_trade", read)
    results, errors = [], []

    def close(ledger, price, fee, signal=False):
        try:
            results.append(ledger.close_trade(trade.id, price, "close", exit_fee=fee))
        except Exception as exc:
            errors.append(exc)
        finally:
            if signal:
                first_finished.set()

    workers = [threading.Thread(target=close, args=(first, 110, 0.275, True)),
               threading.Thread(target=close, args=(second, 120, 0.3))]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)
    assert not errors
    assert len(results) == 2
    assert all(result.exit_price == 110 and result.exit_fee == 0.275 for result in results)
    assert all(result.pnl == pytest.approx(9.475) for result in results)
    first._conn.close()
    second._conn.close()
