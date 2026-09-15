"""Exercise the policy CLI wiring without market downloads or broker imports."""
import json
import sys

import backtest as cli
import config
import src.backtest as engine
import src.validation as validation
from tests.test_backtest_sim import make_frame


def test_policy_applies_loss_limits_and_preserves_strategy_switches(monkeypatch, tmp_path):
    captured = {}
    frame = make_frame([(100, 101, 99, 100), (100, 102, 99, 101)])
    monkeypatch.setattr(engine, "fetch_universe", lambda *args, **kwargs: {"TEST": ("stock", None, None)})
    monkeypatch.setattr(engine, "build_signal_frame", lambda *args: frame)
    monkeypatch.setattr(config, "LEVERAGE", 5)
    # Dataclass defaults are imported earlier, so substitute the configured
    # baseline as it would be imported by a fresh CLI process.
    real_params = engine.SimParams
    def params(**kwargs):
        return real_params(risk_per_trade_pct=0, max_portfolio_risk_pct=0, **kwargs)
    monkeypatch.setattr(engine, "SimParams", params)

    def walk(frames, candidates, baseline, **kwargs):
        captured.update(baseline=baseline, candidates=candidates, constraints=kwargs)
        return {"folds": [], "out_of_sample": {"selected": {
            "trades": 36, "total_pnl": 218, "return_pct": 2.18, "profit_factor": 2,
            "win_rate": 72.2, "max_dd_pct": -1.77, "avg_r": .14,
        }}}
    monkeypatch.setattr(validation, "walk_forward", walk)
    report_path = tmp_path / "policy.json"
    monkeypatch.setattr(sys, "argv", ["backtest.py", "--stocks-only", "--policy", "high-win-rate",
                                     "--no-swing", "--eod-close", "--report", str(report_path)])
    cli.main()
    baseline = captured["baseline"]
    assert baseline.leverage == 1
    assert baseline.risk_per_trade_pct == .005
    assert baseline.max_portfolio_risk_pct == .025
    assert baseline.eod_close_stocks and not baseline.swing_enabled
    assert len(captured["candidates"]) == 10
    assert captured["constraints"]["objective"] == "win_rate"
    assert captured["constraints"]["min_trades"] == 50
    assert captured["constraints"]["min_profit_factor"] == 1.2
    assert captured["constraints"]["min_win_rate"] == 55
    report = json.loads(report_path.read_text())
    assert not report["paper_testing_eligible"]  # profitable but insufficient sample
    assert "do not promote" in report["deployment_decision"]
