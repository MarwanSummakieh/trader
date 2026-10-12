"""The shadow CLI must remain offline by default and separate from trading state."""

from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

import shadow_strategy as cli
from src.strategies import ROTATION_UNIVERSE


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        stamp = cli.ET.localize(datetime(2026, 10, 12, 12, 0))
        return stamp.astimezone(tz) if tz is not None else stamp.replace(tzinfo=None)


def create_state(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "datetime", FixedDateTime)
    path = tmp_path / "shadow.json"
    assert cli.main(["init", "--state", str(path)]) == 0
    return path


def write_prices(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    for index, ticker in enumerate(ROTATION_UNIVERSE):
        pd.DataFrame({
            "Date": ["2025-09-30", "2026-03-31", "2026-09-30", "2026-10-13"],
            "Open": [90.0, 95.0, 100.0 + index, 110.0 + index],
            "Close": [91.0, 96.0, 101.0 + index, 111.0 + index],
        }).to_csv(path / f"{ticker}.csv", index=False)


def test_init_starts_tomorrow_in_et_without_historical_credit(monkeypatch, tmp_path, capsys):
    path = create_state(monkeypatch, tmp_path)
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["start"] == "2026-10-13"
    assert state["status"] == "pending"
    assert not state["as_of"]
    output = capsys.readouterr().out
    assert "no historical returns have been credited" in output
    assert "synthetic total-return units" in output


def test_init_never_overwrites_existing_state(monkeypatch, tmp_path):
    path = create_state(monkeypatch, tmp_path)
    before = path.read_bytes()
    assert cli.main(["init", "--state", str(path), "--start", "2026-10-14"]) == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize("start", ["2026-10-11", "2026-10-12"])
def test_init_rejects_backdated_or_same_day_start(monkeypatch, tmp_path, start):
    monkeypatch.setattr(cli, "datetime", FixedDateTime)
    path = tmp_path / "backdated.json"
    assert cli.main(["init", "--state", str(path), "--start", start]) == 1
    assert not path.exists()


@pytest.mark.parametrize("command", ["init", "update", "status"])
def test_legacy_db_paths_are_rejected_without_reading_or_changing_them(tmp_path, command):
    path = tmp_path / "ledger.db"
    path.write_bytes(b"SQLite format 3\x00protected trading state")
    before = path.read_bytes()
    assert cli.main([command, "--state", str(path)]) == 1
    assert path.read_bytes() == before


def test_price_panels_keep_frozen_universe_and_written_session_dates(tmp_path):
    write_prices(tmp_path)
    for ticker in ROTATION_UNIVERSE:
        path = tmp_path / f"{ticker}.csv"
        frame = pd.read_csv(path)
        frame["Date"] = frame["Date"] + "T00:00:00+00:00"
        frame.to_csv(path, index=False)
    opens, closes = cli.load_price_panels(tmp_path)
    assert list(opens.columns) == list(ROTATION_UNIVERSE)
    assert opens.index.equals(closes.index)
    assert opens.index[-1] == pd.Timestamp("2026-10-13")
    assert opens.index.tz is None


def test_missing_constituent_session_is_not_forward_filled(tmp_path):
    write_prices(tmp_path)
    path = tmp_path / "QQQ.csv"
    pd.read_csv(path).iloc[:-1].to_csv(path, index=False)
    with pytest.raises(ValueError, match="mismatched daily sessions"):
        cli.load_price_panels(tmp_path)


def test_update_is_offline_by_default_and_preserves_fixed_data_dir(monkeypatch, tmp_path):
    path = create_state(monkeypatch, tmp_path)
    prices = tmp_path / "prices"
    write_prices(prices)
    import src.shadow as shadow

    captured = {}

    def update(state_path, *, opens, closes):
        captured.update(path=state_path, opens=opens, closes=closes)
        return shadow.read_shadow(state_path)

    monkeypatch.setattr(shadow, "update_shadow", update)
    monkeypatch.setattr(cli, "refresh_prices", lambda *args, **kwargs: pytest.fail("offline update downloaded prices"))
    assert cli.main(["update", "--state", str(path), "--data-dir", str(prices)]) == 0
    assert captured["path"] == path
    assert list(captured["opens"].columns) == list(ROTATION_UNIVERSE)
    assert len(captured["closes"]) == 4


def test_update_missing_prices_does_not_change_journal(monkeypatch, tmp_path):
    path = create_state(monkeypatch, tmp_path)
    before = path.read_bytes()
    assert cli.main(["update", "--state", str(path), "--data-dir", str(tmp_path / "missing")]) == 1
    assert path.read_bytes() == before


def test_refresh_uses_separate_cache_and_fixed_journal_history(monkeypatch, tmp_path):
    path = create_state(monkeypatch, tmp_path)
    state = json.loads(path.read_text(encoding="utf-8"))
    refreshed = tmp_path / "shadow-prices"
    monkeypatch.setattr(cli, "REFRESH_DATA_DIR", refreshed)
    captured = {}

    def refresh(data_dir, *, history_start):
        captured.update(data_dir=data_dir, history_start=history_start)
        write_prices(data_dir)

    import src.shadow as shadow

    monkeypatch.setattr(cli, "refresh_prices", refresh)
    monkeypatch.setattr(shadow, "update_shadow", lambda state_path, **kwargs: shadow.read_shadow(state_path))
    assert cli.main(["update", "--state", str(path), "--data-dir", str(tmp_path / "unused"), "--refresh"]) == 0
    assert captured == {"data_dir": refreshed, "history_start": state["history_start"]}
    assert not (tmp_path / "unused").exists()


def test_price_download_uses_adjusted_fixed_history_for_every_constituent(monkeypatch, tmp_path):
    calls = []

    def download(ticker, **kwargs):
        calls.append((ticker, kwargs))
        return pd.DataFrame({"Open": [100.0, 102.0], "Close": [101.0, 103.0]},
                            index=pd.to_datetime(["2026-10-12", "2026-10-13"]))

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(download=download))
    cli.refresh_prices(tmp_path, history_start="2025-09-01")
    assert [ticker for ticker, _ in calls] == list(ROTATION_UNIVERSE)
    assert all(kwargs["auto_adjust"] is True and kwargs["start"] == "2025-09-01"
               and "period" not in kwargs for _, kwargs in calls)
    opens, closes = cli.load_price_panels(tmp_path)
    assert opens.iloc[0, 0] == 100.0
    assert closes.iloc[-1, -1] == 103.0


def test_incomplete_download_does_not_replace_previous_price_cache(monkeypatch, tmp_path):
    existing = tmp_path / "SPY.csv"
    existing.write_text("existing validated cache", encoding="utf-8")

    def download(ticker, **kwargs):
        dates = ["2026-10-12", "2026-10-13"] if ticker != "DBC" else ["2026-10-09", "2026-10-12"]
        return pd.DataFrame({"Open": [100.0, 102.0], "Close": [101.0, 103.0]},
                            index=pd.to_datetime(dates))

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(download=download))
    with pytest.raises(ValueError, match="mismatched daily sessions"):
        cli.refresh_prices(tmp_path, history_start="2025-09-01")
    assert existing.read_text(encoding="utf-8") == "existing validated cache"
    assert list(tmp_path.iterdir()) == [existing]


def test_status_reports_full_and_capped_tracks_with_closing_drawdown(capsys):
    cli.print_status({
        "start": "2026-10-13", "as_of": "2026-10-14", "status": "tracking",
        "tracks": {
            "rotation_full": {"metrics": {"ending_equity": 10_100.0, "return_pct": 1.0,
                                            "max_drawdown_pct": -2.0, "mean_exposure_pct": 100.0}},
            "rotation_capped": {"metrics": {"ending_equity": 10_045.0, "return_pct": 0.45,
                                              "max_drawdown_pct": -0.9, "mean_exposure_pct": 45.0}},
        },
    })
    output = capsys.readouterr().out
    assert "rotation_full: equity $10,100.00" in output
    assert "rotation_capped: equity $10,045.00" in output
    assert "closing drawdown -2.00%" in output
    assert "mean exposure 45.00%" in output
    assert "2026-10-14" in output


def test_fresh_process_cannot_import_broker_ledger_or_config(tmp_path):
    # pytest's conftest imports production config, so use a new process to
    # establish the actual CLI dependency boundary.
    source = """
import builtins
import sys
original_import = builtins.__import__
def guarded_import(name, *args, **kwargs):
    if name in {'config', 'src.broker', 'src.ledger', 'src.portfolio'} or name.endswith('.broker'):
        raise AssertionError('Forbidden trading import: ' + name)
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded_import
import shadow_strategy
raise SystemExit(shadow_strategy.main(['init', '--state', sys.argv[1], '--start', '2099-01-01']))
"""
    result = subprocess.run(
        [sys.executable, "-c", source, str(tmp_path / "isolated.json")],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "isolated.json").exists()
