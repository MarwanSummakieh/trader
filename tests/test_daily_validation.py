import pytest

from src.daily_validation import expanding_year_folds, select_training_winner, stitch_disjoint_curves


def test_expanding_training_strictly_precedes_disjoint_tests():
    folds = expanding_year_folds(last_session="2021-06-30")
    assert len(folds) == 3
    assert folds[0].as_dict() == {"train_start": "2016-01-01", "train_end": "2018-12-31",
                                  "test_start": "2019-01-01", "test_end": "2019-12-31"}
    assert folds[-1].train_end == "2020-12-31"
    assert folds[-1].test_end == "2021-06-30"
    for previous, following in zip(folds, folds[1:]):
        assert previous.test_end < following.test_start
    assert all(fold.train_end < fold.test_start for fold in folds)


@pytest.mark.parametrize("kwargs", [{"train_start":"2016-02-01"}, {"first_test_year":2018},
                                   {"last_session":"2018-12-31"}, {"minimum_train_years":0}])
def test_invalid_cv_horizons_rejected(kwargs):
    with pytest.raises(ValueError):
        expanding_year_folds(**kwargs)


def test_select_winner_uses_only_training_and_has_deterministic_ties():
    assert select_training_winner({"z":{"return_pct":4}, "a":{"return_pct":4},
                                   "b":{"return_pct":3}}) == "a"
    assert select_training_winner({"loser":{"return_pct":-3}, "best":{"return_pct":-1}}) == "best"


@pytest.mark.parametrize("metrics", [{}, {"a":{"return_pct":float("nan")}},
                                     {"a":{"return_pct":float("inf")}}])
def test_nonfinite_training_results_are_not_ranked(metrics):
    with pytest.raises(ValueError):
        select_training_winner(metrics)


def segment(dates, values):
    return {"metrics":{"starting_equity":100},
            "equity_curve":[{"date":day, "equity":value} for day,value in zip(dates,values)]}


def test_stitch_compounds_losses_and_gains_instead_of_summing_returns():
    result = stitch_disjoint_curves([
        segment(["2020-01-02","2020-12-31"],[110,120]),
        segment(["2021-01-04","2021-12-31"],[100,90]),
    ], starting_capital=10000)
    assert result["metrics"]["ending_equity"] == pytest.approx(10800)
    assert result["metrics"]["return_pct"] == pytest.approx(8)
    assert result["metrics"]["max_drawdown_pct"] == pytest.approx(-10)
    assert result["metrics"]["positive_folds"] == 1
    assert result["equity_curve"][2]["equity"] == pytest.approx(12000)


@pytest.mark.parametrize("segments", [
    [],
    [segment(["2020-01-03","2020-01-02"],[100,101])],
    [segment(["2020-01-02","2020-01-02"],[100,101])],
    [segment(["2020-01-02"],[float("nan")])],
    [segment(["2020-01-02"],[0])],
    [segment(["2020-01-02","2020-01-03"],[100,101]),segment(["2020-01-03"],[101])],
])
def test_invalid_or_overlapping_fold_curves_rejected(segments):
    with pytest.raises(ValueError):
        stitch_disjoint_curves(segments)
