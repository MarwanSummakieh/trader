"""Prospective book integrity, unavailable data and virtual cash conservation."""
from datetime import datetime, timezone
import json

import exchange_calendars
import numpy as np
import pandas as pd
import pytest

from src.shadow import create_shadow, read_shadow, update_shadow
from src.strategies import ROTATION_UNIVERSE


CREATED = datetime(2026, 8, 3, 18, tzinfo=timezone.utc)
FIRST_CLOSE = datetime(2026, 8, 4, 21, tzinfo=timezone.utc)
LATER = datetime(2026, 8, 10, 21, tzinfo=timezone.utc)


@pytest.fixture
def panels():
    dates = exchange_calendars.get_calendar("XNYS", start="2025-07-01", end="2026-08-11").sessions
    closes = pd.DataFrame({symbol: 100 * (1 + 0.0002 * (i + 1)) ** np.arange(len(dates))
                           for i, symbol in enumerate(ROTATION_UNIVERSE)}, index=dates)
    return closes * 0.999, closes


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "shadow.json"
    create_shadow(path, "2026-08-04", created_at=CREATED)
    return path


def test_future_only_and_no_existing_book_overwrite(book, tmp_path):
    contents = book.read_bytes()
    with pytest.raises(FileExistsError):
        create_shadow(book, "2026-08-05", created_at=CREATED)
    assert book.read_bytes() == contents
    with pytest.raises(ValueError, match="after today's"):
        create_shadow(tmp_path / "backdated.json", "2026-08-03", created_at=CREATED)
    ledger = tmp_path / "ledger.db"
    ledger.write_bytes(b"real ledger")
    with pytest.raises(ValueError, match="separate .json"):
        create_shadow(ledger, "2026-08-04", created_at=CREATED)
    assert ledger.read_bytes() == b"real ledger"


def test_developing_or_future_bar_cannot_create_paper_return(book, panels):
    before_close = datetime(2026, 8, 4, 20, 14, tzinfo=timezone.utc)
    result = update_shadow(book, *panels, now=before_close)
    assert result["status"] == "pending"
    assert result["tracks"] == {}
    assert result["observed_prices"][-1]["date"] == "2026-08-03"
    assert read_shadow(book) == result


def test_first_completed_session_costs_and_marks_holdings_without_liquidating(book, panels):
    result = update_shadow(book, *panels, now=FIRST_CLOSE)
    assert result["as_of"] == "2026-08-04"
    track = result["tracks"]["buy_hold_QQQ_full"]
    metrics = track["metrics"]
    # Fully invested at the recorded open; entry costs consume cash. The
    # open-to-close gain is earned, and no invented terminal sale is charged.
    expected = 10_000 / 1.001 / 0.999
    assert metrics["ending_equity"] == pytest.approx(expected)
    assert metrics["total_cost"] == pytest.approx(10_000 / 1.001 * 0.001)
    assert metrics["terminal_exit_cost"] == 0
    assert metrics["cagr_pct"] is None
    assert track["final_holdings"]["QQQ"] > 0
    assert track["final_cash"] == pytest.approx(0, abs=1e-8)
    assert track["rebalances"][0]["signal_date"] is None
    rotation = result["tracks"]["rotation_full"]
    assert rotation["rebalances"][0]["signal_date"] == "2026-07-31"


def test_append_retains_prior_marks_and_repeated_update_is_idempotent(book, panels):
    first = update_shadow(book, *panels, now=FIRST_CLOSE)
    later = update_shadow(book, *panels, now=LATER)
    for name, track in first["tracks"].items():
        assert later["tracks"][name]["equity_curve"][0] == track["equity_curve"][0]
    before = book.read_bytes()
    assert update_shadow(book, *panels, now=LATER) == later
    assert book.read_bytes() == before


def test_uniform_adjustment_rebase_preserves_returns_and_prior_marks(book, panels):
    original = update_shadow(book, *panels, now=FIRST_CLOSE)
    factors = pd.Series({symbol: 0.4 + i / 10 for i, symbol in enumerate(ROTATION_UNIVERSE)})
    rebased = update_shadow(book, panels[0] * factors, panels[1] * factors, now=LATER)
    for name in original["tracks"]:
        assert rebased["tracks"][name]["equity_curve"][0] == original["tracks"][name]["equity_curve"][0]
    assert rebased["observed_prices"][:len(original["observed_prices"])] == original["observed_prices"]


@pytest.mark.parametrize("problem", ["missing_symbol", "nan", "changed_price", "missing_session"])
def test_bad_data_blocks_update_and_leaves_book_unchanged(book, panels, problem):
    update_shadow(book, *panels, now=FIRST_CLOSE)
    before = book.read_bytes()
    opens, closes = [panel.copy() for panel in panels]
    if problem == "missing_symbol":
        opens, closes = opens.drop(columns="QQQ"), closes.drop(columns="QQQ")
    elif problem == "nan":
        closes.loc["2026-08-05", "QQQ"] = np.nan
    elif problem == "changed_price":
        closes.loc["2026-08-03", "QQQ"] *= 1.02
    else:
        opens, closes = opens.drop(pd.Timestamp("2026-08-03")), closes.drop(pd.Timestamp("2026-08-03"))
    with pytest.raises(ValueError):
        update_shadow(book, opens, closes, now=LATER)
    assert book.read_bytes() == before


def test_tiny_vendor_rounding_cannot_rewrite_prior_marks(book, panels):
    first = update_shadow(book, *panels, now=FIRST_CLOSE)
    opens, closes = [panel.copy() for panel in panels]
    closes.loc["2026-08-04", "QQQ"] *= 1 + 1e-7
    later = update_shadow(book, opens, closes, now=LATER)
    for name in first["tracks"]:
        assert later["tracks"][name]["equity_curve"][0] == first["tracks"][name]["equity_curve"][0]


@pytest.mark.parametrize("field,value", [("start", "2026-07-01"),
                                        ("observed_prices", [{"date": "fake"}]),
                                        ("tracks", {"fake": {"return_pct": 999}})])
def test_edits_to_frozen_start_or_performance_are_detected(book, field, value):
    state = json.loads(book.read_text())
    state[field] = value
    book.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="edited or damaged"):
        read_shadow(book)


def test_code_change_requires_a_new_future_book(book, panels, monkeypatch):
    before = book.read_bytes()
    monkeypatch.setattr("src.shadow._code_hash", lambda name: "new-version")
    with pytest.raises(ValueError, match="changed since paper start"):
        update_shadow(book, *panels, now=FIRST_CLOSE)
    assert book.read_bytes() == before


def test_lock_prevents_concurrent_writer_and_remains_intact(book, panels):
    lock = book.with_name(book.name + ".lock")
    lock.write_text("other process")
    before = book.read_bytes()
    with pytest.raises(ValueError, match="locked"):
        update_shadow(book, *panels, now=FIRST_CLOSE)
    assert book.read_bytes() == before
    assert lock.read_text() == "other process"


def test_capped_and_full_tracks_are_separate_and_cash_is_not_borrowed(book, panels):
    result = update_shadow(book, *panels, now=LATER)
    for suffix, cap in (("full", 1.0), ("capped", 0.15)):
        track = result["tracks"][f"rotation_{suffix}"]
        weights = track["rebalances"][0]["target_weights"]
        assert max(weights.values()) <= cap
        assert sum(weights.values()) <= 1 + 1e-12
        assert track["final_cash"] >= 0
    assert result["tracks"]["rotation_capped"]["final_cash"] > 5_000
    assert result["tracks"]["buy_hold_QQQ_capped"]["final_cash"] > 8_000


def test_gap_shared_by_all_constituents_cannot_skip_a_trading_session(book, panels):
    before = book.read_bytes()
    opens, closes = [panel.drop(pd.Timestamp("2026-08-04")) for panel in panels]
    with pytest.raises(ValueError, match="every completed XNYS session"):
        update_shadow(book, opens, closes, now=LATER)
    assert book.read_bytes() == before


def test_market_holiday_is_not_a_missing_session(book, panels):
    # July 3 was the observed Independence Day holiday in 2026. Normal data
    # omit it and remain complete. A fabricated weekday bar must fail closed.
    assert pd.Timestamp("2026-07-03") not in panels[0].index
    assert update_shadow(book, *panels, now=FIRST_CLOSE)["status"] == "tracking"
    before = book.read_bytes()
    altered = []
    for panel in panels:
        extra = panel.loc[[pd.Timestamp("2026-07-02")]].copy()
        extra.index = pd.DatetimeIndex(["2026-07-03"])
        altered.append(pd.concat([panel, extra]).sort_index())
    with pytest.raises(ValueError, match="every completed XNYS session"):
        update_shadow(book, *altered, now=LATER)
    assert book.read_bytes() == before


def test_warmup_start_on_exchange_holiday_still_accepts_complete_history(tmp_path):
    path = tmp_path / "holiday-start.json"
    now = datetime(2026, 10, 12, 10, tzinfo=timezone.utc)
    create_shadow(path, "2026-10-13", created_at=now)
    calendar = exchange_calendars.get_calendar("XNYS", start="2025-08-20", end="2026-10-14")
    dates = calendar.sessions_in_range("2025-09-01", "2026-10-13")
    closes = pd.DataFrame(100.0, index=dates, columns=ROTATION_UNIVERSE)
    result = update_shadow(path, closes, closes, now=now)
    assert result["status"] == "pending"
    assert result["observed_prices"][0]["date"] == "2025-09-02"
