"""The close_all wind-down tool: closes what it can price, skips the rest."""

import config
import pytest
from close_all import wind_down


def test_wind_down_closes_priced_and_skips_unpriced(ledger, clean_config, monkeypatch):
    monkeypatch.setattr(config, "BROKER", "paper")
    monkeypatch.setattr(config, "FEE_SLIPPAGE_PCT", 0.001)
    a = ledger.open_trade(ticker="AAA", asset_type="stock", entry_price=100.0,
                          quantity=10.0, stop_loss=95.0, take_profit=115.0,
                          signals=[])
    ledger.open_trade(ticker="BBB", asset_type="crypto", entry_price=50.0,
                      quantity=5.0, stop_loss=47.0, take_profit=56.0,
                      signals=[])

    closed, skipped = wind_down(ledger, {"AAA": 104.0})   # no price for BBB
    assert (closed, skipped) == (1, 1)

    done = ledger.get_trade(a.id)
    assert done.exit_reason == "manual_close"
    assert abs(done.exit_price - 104.0 * 0.999) < 1e-9    # sim exit slippage
    assert [t.ticker for t in ledger.get_open_trades()] == ["BBB"]  # retryable


def test_wind_down_refuses_to_fabricate_alpaca_exits(ledger, clean_config, monkeypatch):
    monkeypatch.setattr(config, "BROKER", "alpaca")
    trade = ledger.open_trade(ticker="AMAT", asset_type="stock", entry_price=452.5,
                             quantity=2, stop_loss=408, take_profit=589, signals=[])
    with pytest.raises(ValueError, match="only supports BROKER=paper"):
        wind_down(ledger, {"AMAT": 506.85})
    assert ledger.get_trade(trade.id).is_open
    assert ledger.get_stats()["total_pnl"] == 0


def test_wind_down_uses_persisted_crypto_fees(ledger, clean_config, monkeypatch):
    monkeypatch.setattr(config, "BROKER", "paper")
    monkeypatch.setattr(config, "CRYPTO_TAKER_FEE_PCT", 0.9)
    trade = ledger.open_trade(ticker="BTC-USD", asset_type="crypto", entry_price=100,
                             quantity=2, stop_loss=95, take_profit=115, signals=[],
                             entry_fee=0.5, crypto_fee_pct=0.0025)
    assert wind_down(ledger, {"BTC-USD": 110}) == (1, 0)
    done = ledger.get_trade(trade.id)
    assert done.exit_fee == pytest.approx(0.55)
    assert done.pnl == pytest.approx(18.95)
