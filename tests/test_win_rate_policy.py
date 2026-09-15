"""Policy selection must reward repeatable net wins without hiding losses."""
from dataclasses import fields, replace
import json

import numpy as np
import pandas as pd
import pytest

from src import validation
from src.backtest import BTTrade, SimResult
from tests.test_backtest_sim import make_frame, PARAMS


def _history():
    parts = [make_frame([(100, 101, 99, 100)], day=day) for day in range(1, 9)]
    arrays = {field.name: np.concatenate([getattr(part, field.name) for part in parts])
              for field in fields(parts[0])
              if isinstance(getattr(parts[0], field.name), np.ndarray)}
    return {"TEST": replace(parts[0], **arrays,
                            ts_pos={timestamp: index for index, timestamp in enumerate(arrays["ts"])})}


def _result(params, pnls, timestamp, *, fees=None):
    fees = fees or [0.0] * len(pnls)
    trades = [BTTrade("TEST", "stock", 70, timestamp, 100, 1, 95, 110, 5,
                      exit_ts=timestamp, exit_px=100 + pnl + fee, fees=fee)
              for pnl, fee in zip(pnls, fees)]
    equity = pd.Series(params.starting_capital + np.cumsum([0.0] + pnls),
                       index=pd.date_range(timestamp, periods=len(pnls) + 1, freq="s"))
    return SimResult(params, trades, equity)


def _stub_simulator(monkeypatch, training_pnls, test_pnls=None):
    calls = []

    def run(frames, params):
        frame = frames["TEST"]
        days = [date.day for date in frame.date]
        phase = "train" if max(days) <= 4 else "test"
        # The selector must deliver strictly past frames to training runs.
        assert (max(days) <= 4) if phase == "train" else (min(days) >= 5)
        candidate = params.take_profit_r_mult
        calls.append((phase, candidate, tuple(days)))
        pnls = (training_pnls if phase == "train" else test_pnls or training_pnls)[candidate]
        return _result(params, pnls, frame.ts[0])

    monkeypatch.setattr(validation, "simulate", run)
    return calls


def _run(candidates, **kwargs):
    return validation.walk_forward(_history(), candidates, candidates[0], folds=1,
                                   min_trades=kwargs.pop("min_trades", 10),
                                   objective=kwargs.pop("objective", "win_rate"), **kwargs)


def test_high_win_rate_with_net_loss_and_tiny_sample_are_rejected(monkeypatch):
    candidates = [replace(PARAMS, take_profit_r_mult=index) for index in (1, 2, 3)]
    _stub_simulator(monkeypatch, {1: [1.0] * 9 + [-20.0], 2: [50.0] * 2,
                                 3: [3.0] * 7 + [-2.0] * 3})
    report = _run(candidates)
    fold = report["folds"][0]
    assert fold["selected_params"]["take_profit_r_mult"] == 3
    rejected_loss, rejected_sample, selected = fold["candidate_train_results"]
    assert rejected_loss["metrics"]["win_rate"] == 90
    assert "nonpositive_net_pnl" in rejected_loss["rejection_reasons"]
    assert "insufficient_trades" in rejected_sample["rejection_reasons"]
    assert selected["eligible"] and selected["rank"] == 1
    assert rejected_loss["rank"] is rejected_sample["rank"] is None


def test_wilson_ranking_prefers_stronger_sample_to_three_lucky_wins(monkeypatch):
    candidates = [replace(PARAMS, take_profit_r_mult=index) for index in (1, 2)]
    _stub_simulator(monkeypatch, {1: [20.0] * 3, 2: [1.0] * 80 + [-1.0] * 20})
    report = _run(candidates, min_trades=3)
    fold = report["folds"][0]
    assert fold["eligible_candidates"] == 2
    assert fold["selected_params"]["take_profit_r_mult"] == 2
    assert report["ranking"]["metrics_descending"][0] == "win_rate_ci95_low_pct"


def test_win_rate_ranking_uses_only_training_and_return_default_is_preserved(monkeypatch):
    candidates = [replace(PARAMS, take_profit_r_mult=index) for index in (1, 2)]
    training = {1: [2.0] * 8 + [-1.0] * 2, 2: [10.0] * 6 + [-1.0] * 4}
    first_calls = _stub_simulator(monkeypatch, training,
                                  {1: [-2.0] * 10, 2: [3.0] * 10})
    first = _run(candidates)
    assert [phase for phase, _, _ in first_calls[:2]] == ["train", "train"]
    assert [phase for phase, _, _ in first_calls[2:]] == ["test"] * 3
    _stub_simulator(monkeypatch, training, {1: [3.0] * 10, 2: [-2.0] * 10})
    changed_future = _run(candidates)
    first_fold, second_fold = first["folds"][0], changed_future["folds"][0]
    assert first_fold["selected_params"]["take_profit_r_mult"] == 1
    assert first_fold["selected_params"] == second_fold["selected_params"]
    assert first_fold["candidate_train_results"] == second_fold["candidate_train_results"]
    assert first_fold["selected"]["win_rate"] == 0
    assert second_fold["selected"]["win_rate"] == 100
    by_return = validation.walk_forward(_history(), candidates, candidates[0],
                                        folds=1, min_trades=10)
    assert by_return["objective"] == "return"
    assert by_return["folds"][0]["selected_params"]["take_profit_r_mult"] == 2


def test_profit_factor_and_win_rate_gates_hold_cash_and_are_auditable(monkeypatch):
    candidates = [replace(PARAMS, take_profit_r_mult=index) for index in (1, 2)]
    _stub_simulator(monkeypatch, {1: [1.0] * 8 + [-3.0] * 2,
                                 2: [3.0] * 6 + [-1.0] * 4})
    report = _run(candidates, min_profit_factor=1.5, min_win_rate=70.0)
    fold = report["folds"][0]
    assert fold["selected_params"] is None
    assert fold["selected"]["trades"] == 0
    assert fold["candidate_train_results"][0]["rejection_reasons"] == ["profit_factor_below_minimum"]
    assert fold["candidate_train_results"][1]["rejection_reasons"] == ["win_rate_below_minimum"]
    constraints = report["selection_constraints"]
    assert constraints["min_train_profit_factor"] == 1.5
    assert constraints["min_train_win_rate_pct"] == 70.0
    assert constraints["net_pnl_strictly_positive"] is True
    assert report["win_rate_interval"]["independence_assumed"] is True
    assert any("correlated trades" in note for note in report["notes"])
    json.dumps(validation.json_safe(report), allow_nan=False)


def test_interval_counts_net_wins_and_breakevens_as_nonwins():
    timestamp = _history()["TEST"].ts[0]
    # The last trade has a positive gross price move, but loses after fees.
    metrics = validation._policy_metrics(_result(PARAMS, [2.0, 2.0, 0.0, -0.5],
                                                  timestamp, fees=[0.0, 0.0, 0.0, 1.0]))
    assert metrics["wins"] == 2
    assert metrics["trades"] == 4
    assert metrics["win_rate"] == 50
    known = validation._policy_metrics(_result(PARAMS, [1.0] * 50 + [-1.0] * 50, timestamp))
    assert known["win_rate_ci95_low_pct"] == pytest.approx(40.383153, abs=1e-6)
    assert known["win_rate_ci95_high_pct"] == pytest.approx(59.616847, abs=1e-6)
    empty = validation._policy_metrics(_result(PARAMS, [], timestamp))
    assert empty["win_rate_ci95_low_pct"] == 0
    assert empty["win_rate_ci95_high_pct"] == 100


@pytest.mark.parametrize("kwargs", [
    {"objective": "accuracy"}, {"min_profit_factor": 0.9},
    {"min_profit_factor": float("nan")}, {"min_profit_factor": float("inf")},
    {"min_win_rate": -1}, {"min_win_rate": 101}, {"min_win_rate": float("nan")},
])
def test_invalid_selection_constraints_are_rejected(kwargs):
    with pytest.raises(ValueError):
        _run([PARAMS], **kwargs)
