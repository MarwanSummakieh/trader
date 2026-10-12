"""Frozen prospective virtual portfolios, isolated from brokers and trade ledgers.

Each track starts with its own hypothetical $10,000. Prices are normalized
adjusted total-return units, never order quantities. Missing or revised data
blocks an update; it cannot fabricate an exit or rewrite an earlier paper mark.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, time, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

import exchange_calendars
import numpy as np
import pandas as pd

from .daily_research import RotationSpec, simulate_daily_rotation
from .strategies import ROTATION_UNIVERSE, monthly_rotation_targets


ET = ZoneInfo("America/New_York")
_SOURCE_DIR = Path(__file__).resolve().parent
_PROTOCOL = {
    "capital": 10_000.0, "cost_rate": 0.001,
    "lookback_months": 6, "top_n": 3,
    "universe": list(ROTATION_UNIVERSE), "leverage": 1,
    "max_position_caps": [1.0, 0.15],
    "risk_model": "monthly allocation; no stops or legacy stop-risk budgets",
    "selection": "6m top3 selected on 2016-2021 training; failed QQQ return comparison",
    "benchmarks": ["SPY", "QQQ"],
}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _code_hash(name: str) -> str:
    return hashlib.sha256((_SOURCE_DIR / name).read_bytes()).hexdigest()


def _frozen_digest(state: dict) -> str:
    keys = ("schema_version", "created_at_utc", "start", "history_start", "protocol",
            "signal_code_sha256", "engine_code_sha256", "journal_code_sha256", "calendar_version")
    return _digest({key: state[key] for key in keys})


def _now(value: datetime | None) -> datetime:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now must include a timezone")
    return value.astimezone(ET)


def _path(path: Path) -> Path:
    path = Path(path)
    if path.suffix.lower() != ".json":
        raise ValueError("shadow state must use a separate .json file")
    return path


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ValueError(f"shadow state locked: {lock}; inspect before removing a stale lock") from exc
    try:
        os.close(fd)
        yield
    finally:
        lock.unlink()


def _write(path: Path, state: dict):
    contents = json.dumps(state, indent=2, allow_nan=False) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_shadow(path: Path) -> dict:
    state = json.loads(_path(path).read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or state.get("protocol_sha256") != _digest(state.get("protocol"))):
        raise ValueError("invalid or edited shadow protocol")
    if state["protocol"] != _PROTOCOL:
        raise ValueError("unsupported shadow protocol; preserve this book and start a new future book")
    try:
        intact = (state["frozen_sha256"] == _frozen_digest(state)
                  and state["observed_sha256"] == _digest(state["observed_prices"])
                  and state["tracks_sha256"] == _digest(state["tracks"]))
    except KeyError as exc:
        raise ValueError("incomplete shadow state") from exc
    if not intact:
        raise ValueError("shadow state was edited or damaged; preserve the original book")
    return state


def create_shadow(path: Path, start: str, created_at: datetime | None = None) -> dict:
    """Create a future-only book; never overwrite an existing state file."""
    path, now = _path(path), _now(created_at)
    start_date = pd.Timestamp(start)
    if pd.isna(start_date) or start_date.tzinfo is not None or start_date != start_date.normalize():
        raise ValueError("start must be a session date, YYYY-MM-DD")
    if start_date.date() <= now.date():
        raise ValueError("paper start must be after today's ET date; historical backfill is research")
    history_start = start_date.replace(day=1) - pd.DateOffset(months=13)
    state = {
        "schema_version": 1, "created_at_utc": now.astimezone(timezone.utc).isoformat(),
        "start": start_date.date().isoformat(), "history_start": history_start.date().isoformat(),
        "status": "pending", "as_of": None,
        "message": "Waiting for the first completed session on or after the frozen start date.",
        "protocol": json.loads(json.dumps(_PROTOCOL)), "protocol_sha256": _digest(_PROTOCOL),
        "signal_code_sha256": _code_hash("strategies.py"),
        "engine_code_sha256": _code_hash("daily_research.py"),
        "journal_code_sha256": _code_hash("shadow.py"),
        "calendar_version": exchange_calendars.__version__,
        "tracks": {}, "observed_prices": [],
        "units": "normalized adjusted total-return units, not broker shares",
    }
    state["frozen_sha256"] = _frozen_digest(state)
    state["observed_sha256"] = _digest([])
    state["tracks_sha256"] = _digest({})
    with _locked(path):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite existing shadow state: {path}")
        _write(path, state)
    return state


def _panels(opens: pd.DataFrame, closes: pd.DataFrame, state: dict, now: datetime):
    if not isinstance(opens, pd.DataFrame) or not isinstance(closes, pd.DataFrame):
        raise ValueError("open and close prices must be DataFrames")
    if not opens.index.equals(closes.index):
        raise ValueError("open and close session calendars differ")
    if not isinstance(closes.index, pd.DatetimeIndex) or closes.index.tz is not None:
        raise ValueError("daily prices require timezone-naive session labels")
    if (not closes.index.is_unique or not closes.index.is_monotonic_increasing
            or closes.index.hasnans or not closes.index.equals(closes.index.normalize())):
        raise ValueError("session dates must be unique, ordered and midnight labels")
    for panel in (opens, closes):
        if panel.columns.has_duplicates or set(panel.columns) != set(ROTATION_UNIVERSE):
            raise ValueError("all nine frozen ETF constituents must be present")
    # Do not use a developing daily bar. A small post-close buffer avoids
    # treating a last-minute Yahoo snapshot as a completed close.
    today = pd.Timestamp(now.date())
    completed = closes.index <= today if now.time() >= time(16, 15) else closes.index < today
    use = completed & (closes.index >= pd.Timestamp(state["history_start"]))
    opens = opens.loc[use, list(ROTATION_UNIVERSE)].astype(float)
    closes = closes.loc[use, list(ROTATION_UNIVERSE)].astype(float)
    if opens.empty:
        raise ValueError("no completed daily history in the frozen warmup window")
    if (opens.index.weekday >= 5).any():
        raise ValueError("unexpected weekend ETF session")
    last_completed = today if now.time() >= time(16, 15) else today - pd.Timedelta(days=1)
    calendar = exchange_calendars.get_calendar(
        "XNYS", start=pd.Timestamp(state["history_start"]) - pd.Timedelta(days=10),
        end=today + pd.Timedelta(days=10))
    expected = calendar.sessions_in_range(state["history_start"], last_completed)
    if not opens.index.equals(expected):
        raise ValueError("ETF prices do not cover every completed XNYS session; update blocked")
    for panel in (opens, closes):
        values = panel.to_numpy()
        if not np.isfinite(values).all() or (values <= 0).any():
            raise ValueError("missing, nonfinite or nonpositive ETF price; update blocked")
    # Yahoo can uniformly rescale an entire adjusted-price history after a
    # dividend/split. Normalize to a fixed warmup anchor so this alone does
    # not change returns or synthetic holdings. Other revisions fail below.
    anchor = closes.iloc[0]
    return opens / anchor, closes / anchor


def update_shadow(path: Path, opens: pd.DataFrame, closes: pd.DataFrame,
                  now: datetime | None = None) -> dict:
    """Replay frozen future sessions and append marks; performs no broker IO.

    Previously observed normalized prices and dates must be preserved, within
    five parts per million for vendor/CSV rounding. Changes in protocol or
    engine code require a new future book rather than revising old performance.
    """
    path, now = _path(path), _now(now)
    with _locked(path):
        state = read_shadow(path)
        if now < datetime.fromisoformat(state["created_at_utc"]):
            raise ValueError("update time precedes creation of the frozen book")
        if state["calendar_version"] != exchange_calendars.__version__:
            raise ValueError("exchange calendar version changed; preserve book and start a new future book")
        for key, name in (("signal_code_sha256", "strategies.py"),
                          ("engine_code_sha256", "daily_research.py"),
                          ("journal_code_sha256", "shadow.py")):
            if state[key] != _code_hash(name):
                raise ValueError(f"{name} changed since paper start; preserve book and start a new future book")
        opens, closes = _panels(opens, closes, state, now)
        observed = [{"date": stamp.date().isoformat(),
                     "open": opens.loc[stamp].tolist(), "close": closes.loc[stamp].tolist()}
                    for stamp in closes.index]
        previous = state["observed_prices"]
        if len(previous) > len(observed):
            raise ValueError("data omits previously observed sessions")
        for before, after in zip(previous, observed):
            if (before["date"] != after["date"]
                    or not np.allclose(before["open"], after["open"], rtol=5e-6, atol=1e-10)
                    or not np.allclose(before["close"], after["close"], rtol=5e-6, atol=1e-10)):
                raise ValueError("previously observed daily prices changed; update blocked")
        # Retain exact earlier observations, even if acceptable rounding
        # changed: a successful update cannot revise an earlier paper mark.
        observed[:len(previous)] = previous
        for row in previous:
            stamp = pd.Timestamp(row["date"])
            opens.loc[stamp] = row["open"]
            closes.loc[stamp] = row["close"]
        state["observed_prices"] = observed
        state["observed_sha256"] = _digest(observed)
        sessions = closes.loc[state["start"]:].index
        if sessions.empty:
            state["message"] = "Waiting for the first completed session on or after the frozen start date."
            _write(path, state)
            return state
        # Validate the initial monthly signal even for passive tracks, so
        # a missing warmup constituent cannot silently change comparisons.
        decision = monthly_rotation_targets(closes, sessions[0], lookback_months=6, top_n=3)
        if not decision.ready:
            raise ValueError(f"monthly signal unavailable: {decision.reason}; book retained")
        end = sessions[-1].date().isoformat()
        tracks = {}
        for cap, suffix in ((1.0, "full"), (0.15, "capped")):
            spec = RotationSpec(6, 3, cap)
            shared = dict(start=state["start"], end=end, spec=spec,
                          cost_rate=_PROTOCOL["cost_rate"],
                          starting_capital=_PROTOCOL["capital"], liquidate_terminal=False)
            tracks[f"rotation_{suffix}"] = simulate_daily_rotation(opens, closes, **shared)
            for symbol in ("QQQ", "SPY"):
                tracks[f"buy_hold_{symbol}_{suffix}"] = simulate_daily_rotation(
                    opens, closes, fixed_weights={symbol: cap}, **shared)
        state.update(status="tracking", as_of=end, tracks=tracks,
                     message="Virtual marks after modeled transaction costs; no orders were submitted.")
        state["tracks_sha256"] = _digest(tracks)
        _write(path, state)
        return state
