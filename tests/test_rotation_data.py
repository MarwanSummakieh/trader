from pathlib import Path

import exchange_calendars
import numpy as np
import pandas as pd
import pytest

from src.rotation_data import get_rotation_closes
from src.strategies import ROTATION_UNIVERSE, monthly_rotation_targets


def download(symbol, **kwargs):
    assert kwargs["auto_adjust"] is True
    assert kwargs["end"] == "2026-10-01"
    start, end = pd.Timestamp(kwargs["start"]), pd.Timestamp(kwargs["end"])
    cal = exchange_calendars.get_calendar("XNYS", start=start - pd.Timedelta(days=10),
                                         end=end + pd.Timedelta(days=10))
    dates = cal.sessions_in_range(start, end - pd.Timedelta(days=1))
    return pd.DataFrame({"Close": 100 + np.arange(len(dates)) / 10}, index=dates)


def test_complete_month_cache_excludes_current_session_and_is_reused(tmp_path):
    closes = get_rotation_closes("2026-10-12", tmp_path, downloader=download)
    assert closes.index[-1] == pd.Timestamp("2026-09-30")
    assert list(closes.columns) == list(ROTATION_UNIVERSE)
    assert monthly_rotation_targets(closes, "2026-10-12", 12, 3).ready
    def offline(*args, **kwargs):
        raise AssertionError("cached panel must not download")
    pd.testing.assert_frame_equal(closes, get_rotation_closes("2026-10-29", tmp_path, downloader=offline))


@pytest.mark.parametrize("bad", ["gap", "nan", "current_month"])
def test_incomplete_or_developing_panel_never_publishes_cache(tmp_path, bad):
    def invalid(symbol, **kwargs):
        frame = download(symbol, **kwargs)
        if symbol == "QQQ":
            if bad == "gap":
                frame = frame.iloc[:-1]
            elif bad == "nan":
                frame.iloc[-1, 0] = np.nan
            else:
                frame.loc[pd.Timestamp("2026-10-01")] = 150
        return frame
    with pytest.raises(ValueError):
        get_rotation_closes("2026-10-12", tmp_path, downloader=invalid)
    assert not list(tmp_path.rglob("*.csv"))


def test_changed_cached_signal_is_refused(tmp_path):
    get_rotation_closes("2026-10-12", tmp_path, downloader=download)
    csv = tmp_path / "2026-10" / "closes.csv"
    csv.write_text(csv.read_text().replace("100", "101", 1))
    with pytest.raises(ValueError, match="hash or protocol"):
        get_rotation_closes("2026-10-12", tmp_path, downloader=download)


def test_partially_published_cache_is_refused(tmp_path):
    directory = tmp_path / "2026-10"
    directory.mkdir()
    (directory / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="incomplete monthly"):
        get_rotation_closes("2026-10-12", tmp_path, downloader=download)
