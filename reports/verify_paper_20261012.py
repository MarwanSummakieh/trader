"""Isolated future-session smoke test; fixture profits are not market results.

Run from the repository root after `shadow_strategy.py update --refresh`.
Copies the frozen paper book into a temporary directory, appends explicitly
synthetic future bars, and never changes the original paper book or a ledger.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shadow_strategy import load_price_panels
from src.shadow import read_shadow, update_shadow


def main():
    state_path = ROOT / "cache/rotation-shadow/state.json"
    original = state_path.read_bytes()
    state = read_shadow(state_path)
    if state["start"] != "2026-10-13" or state["tracks"]:
        raise RuntimeError("This dated smoke test requires the original, unstarted October 13 book")
    opens, closes = load_price_panels(ROOT / "cache/rotation-shadow/prices")
    opens, closes = opens.loc[:"2026-10-09"].copy(), closes.loc[:"2026-10-09"].copy()
    anchor = closes.iloc[-1].copy()
    for day, open_factor, close_factor in (("2026-10-12", 1.0, 1.005),
                                          ("2026-10-13", 1.01, 1.02),
                                          ("2026-10-14", 1.015, 0.98)):
        opens.loc[pd.Timestamp(day)] = anchor * open_factor
        closes.loc[pd.Timestamp(day)] = anchor * close_factor
    checks = {}
    with tempfile.TemporaryDirectory(prefix="trader-shadow-smoke-") as directory:
        copy = Path(directory) / "synthetic-book.json"
        shutil.copyfile(state_path, copy)
        pending = update_shadow(copy, opens, closes,
                                now=datetime(2026, 10, 13, 20, 14, tzinfo=timezone.utc))
        assert pending["tracks"] == {} and pending["status"] == "pending"
        checks["developing_first_session_excluded"] = True
        first = update_shadow(copy, opens, closes,
                              now=datetime(2026, 10, 13, 20, 15, tzinfo=timezone.utc))
        assert len(first["tracks"]) == 6
        expected = 10_000 * 1.02 / 1.01 / 1.001
        for name in ("buy_hold_QQQ_full", "buy_hold_SPY_full"):
            assert np.isclose(first["tracks"][name]["metrics"]["ending_equity"], expected)
            assert first["tracks"][name]["metrics"]["terminal_exit_cost"] == 0
        checks["first_session_entry_cost_and_open_book_cash_conservation"] = True
        later_time = datetime(2026, 10, 14, 20, 15, tzinfo=timezone.utc)
        later = update_shadow(copy, opens, closes, now=later_time)
        for name in first["tracks"]:
            assert later["tracks"][name]["equity_curve"][0] == first["tracks"][name]["equity_curve"][0]
            assert later["tracks"][name]["final_cash"] >= 0
        checks["adverse_session_preserves_earlier_marks_and_no_borrowing"] = True
        assert later["tracks"]["buy_hold_QQQ_full"]["metrics"]["return_pct"] < 0
        saved = copy.read_bytes()
        assert update_shadow(copy, opens, closes, now=later_time) == later
        assert copy.read_bytes() == saved
        checks["restart_and_repeat_update_are_idempotent"] = True
        missing_day = pd.Timestamp("2026-10-13")
        try:
            update_shadow(copy, opens.drop(missing_day), closes.drop(missing_day), now=later_time)
        except ValueError:
            pass
        else:
            raise AssertionError("A shared missing session was accepted")
        assert copy.read_bytes() == saved
        checks["shared_vendor_gap_blocks_without_rewriting_book"] = True
        status = subprocess.run([sys.executable, str(ROOT / "shadow_strategy.py"), "status",
                                 "--state", str(copy), "--json"], cwd=ROOT,
                                capture_output=True, text=True, check=True)
        assert json.loads(status.stdout) == later
        checks["separate_cli_process_reads_persisted_book"] = True
    assert state_path.read_bytes() == original
    checks["original_prospective_book_unchanged"] = True
    result = {"test": "synthetic future-session smoke; no performance claim",
              "created_at_utc": datetime.now(timezone.utc).isoformat(),
              "checks": checks, "passed": all(checks.values()),
              "actual_book": {"start": state["start"], "status": state["status"],
                              "as_of": state["as_of"], "tracks": len(state["tracks"]),
                              "sha256_unchanged": hashlib.sha256(original).hexdigest()},
              "fixture_dates": ["2026-10-12", "2026-10-13", "2026-10-14"],
              "access": "Temporary virtual-book writes only; no broker connections or trading ledgers"}
    destination = ROOT / "reports/paper-smoke-20261012.json"
    destination.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
