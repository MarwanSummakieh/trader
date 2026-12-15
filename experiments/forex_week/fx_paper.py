"""Paper forex account and execution algorithm for the one-week $100 experiment.

Fake money only. Prices are Yahoo Finance 1-minute bars (treated as mid) with a
fixed retail spread per pair. A Windows scheduled task runs `tick` every minute:
it replays the new bars and executes whatever is resting in the account
(stop losses, targets, trailing stops, pending entry orders, timed exits,
margin stop-out), then redraws the dashboard. Because execution is a replay of
bars, a tick that runs late produces the same fills as one that ran on time.

Usage (from the repo root):
    .venv\\Scripts\\python.exe experiments\\forex_week\\fx_paper.py <command> ...
Run with -h for the command list. All times on the command line are UTC.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(os.environ.get("FX_HOME") or Path(__file__).resolve().parent)
STATE_PATH = HERE / "state.json"
JOURNAL_PATH = HERE / "journal.md"
CACHE_PATH = HERE / "bars_cache.pkl"
LOCK_PATH = HERE / ".lock"
LOG_PATH = HERE / "tick.log"
DASHBOARD_PATH = HERE / "dashboard.html"   # live page, reloads itself every minute
SNAPSHOT_PATH = HERE / "snapshot.html"     # same page without the reload, for sharing
SNAPSHOT_DIR = HERE / "snapshots"

# ---- fixed rules -----------------------------------------------------------
START_BALANCE = 100.0
MAX_LEVERAGE = 100.0         # margin = notional / 100
STOP_OUT_LEVEL = 0.5         # everything is liquidated when equity <= 50% of used margin
WINDOW_OPEN = pd.Timestamp("2026-12-06 22:00", tz="UTC")   # Sunday FX open
WINDOW_CLOSE = pd.Timestamp("2026-12-11 21:00", tz="UTC")  # Friday, 1h before the close
STALE_AFTER = pd.Timedelta(minutes=20)                     # no market orders on older quotes

# pair -> typical retail spread in pips
PAIRS = {
    "EURUSD": 1.0, "USDJPY": 1.2, "GBPUSD": 1.4, "AUDUSD": 1.2, "USDCAD": 1.6,
    "USDCHF": 1.5, "NZDUSD": 1.8, "EURJPY": 1.8, "GBPJPY": 2.6, "EURGBP": 1.4,
}
MINUTE = pd.Timedelta(minutes=1)


class TradeError(Exception):
    pass


# ---- pure helpers ----------------------------------------------------------
def pip(pair: str) -> float:
    return 0.01 if pair.endswith("JPY") else 0.0001


def half_spread(pair: str) -> float:
    return PAIRS[pair] * pip(pair) / 2


def usd_per(ccy: str, mids: dict) -> float:
    """USD value of one unit of `ccy` at the given mid prices."""
    if ccy == "USD":
        return 1.0
    if ccy + "USD" in mids:
        return mids[ccy + "USD"]
    if "USD" + ccy in mids:
        return 1.0 / mids["USD" + ccy]
    raise TradeError(f"no conversion rate for {ccy}")


def exit_price(pos: dict, mid: float) -> float:
    """Price received when closing at this mid: longs sell the bid, shorts buy the ask."""
    h = half_spread(pos["pair"])
    return mid - h if pos["side"] == "long" else mid + h


def pnl_usd(pos: dict, price: float, mids: dict) -> float:
    sign = 1 if pos["side"] == "long" else -1
    return sign * pos["units"] * (price - pos["entry"]) * usd_per(pos["pair"][3:], mids)


def used_margin(state: dict) -> float:
    return sum(p["margin"] for p in state["positions"])


def equity(state: dict, mids: dict) -> float:
    return state["balance"] + sum(
        pnl_usd(p, exit_price(p, mids[p["pair"]]), mids) for p in state["positions"]
    )


def ts(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def new_state(now: pd.Timestamp) -> dict:
    return {
        "balance": START_BALANCE, "last_mark": now.isoformat(), "next_id": 1,
        "positions": [], "orders": [], "closed": [], "equity_curve": [],
        "annotations": [], "events": [], "decisions": [], "log": [], "finished": False,
        "lessons": [], "health": {},
    }


def check_pair_side(pair: str, side: str) -> None:
    if pair not in PAIRS:
        raise TradeError(f"unknown pair {pair}; allowed: {', '.join(PAIRS)}")
    if side not in ("long", "short"):
        raise TradeError("side must be long or short")


def check_open(state: dict, now: pd.Timestamp) -> None:
    if state["finished"]:
        raise TradeError("experiment is finished")
    if not (WINDOW_OPEN <= now < WINDOW_CLOSE):
        raise TradeError(f"outside the experiment window ({WINDOW_OPEN} to {WINDOW_CLOSE})")


def stops_from(pair, side, entry, sl, tp, sl_pips, tp_pips):
    """Resolve absolute or pip-distance stops against an entry price and validate them."""
    d = 1 if side == "long" else -1
    if sl is None and sl_pips is not None:
        sl = round(entry - d * sl_pips * pip(pair), 6)
    if tp is None and tp_pips is not None:
        tp = round(entry + d * tp_pips * pip(pair), 6)
    if sl is not None and (sl - entry) * d >= 0:
        raise TradeError(f"{side} stop loss {sl} is on the wrong side of entry {entry:.5f}")
    if tp is not None and (tp - entry) * d <= 0:
        raise TradeError(f"{side} target {tp} is on the wrong side of entry {entry:.5f}")
    return sl, tp


# ---- engine ----------------------------------------------------------------
def close_position(state, pos, price, when, reason, mids) -> dict:
    pnl = pnl_usd(pos, price, mids)
    state["balance"] += pnl
    state["positions"] = [p for p in state["positions"] if p["id"] != pos["id"]]
    done = dict(pos, exit=round(price, 6), closed_at=ts(when).isoformat(),
                pnl=round(pnl, 4), reason=reason)
    state["closed"].append(done)
    return done


def add_position(state, pair, side, units, entry, when, mids, **extra) -> dict:
    notional = units * usd_per(pair[:3], mids)
    pos = {
        "id": state["next_id"], "pair": pair, "side": side, "units": int(units),
        "entry": round(entry, 6), "sl": extra.get("sl"), "tp": extra.get("tp"),
        "trail": extra.get("trail") or None, "trail_after": extra.get("trail_after") or None,
        "close_at": extra.get("close_at"), "margin": round(notional / MAX_LEVERAGE, 4),
        "notional_usd": round(notional, 2), "opened_at": ts(when).isoformat(),
        "opened_bar": ts(when).floor("min").isoformat(), "note": extra.get("note", ""),
        # kept for the self-review: the stop and target as first set, and how the trade was entered
        "sl0": extra.get("sl"), "tp0": extra.get("tp"), "entry_kind": extra.get("entry_kind", "market"),
    }
    state["next_id"] += 1
    state["positions"].append(pos)
    return pos


def fill_order(state, od, price, when, mids) -> list:
    """Turn a triggered pending order into a position, sized at the moment it fills."""
    state["orders"] = [o for o in state["orders"] if o["id"] != od["id"]]
    eq = equity(state, mids)
    base_usd = usd_per(od["pair"][:3], mids)
    want = od["units"] if od.get("units") else int(eq * od["lev"] / base_usd)
    room = int(max(eq - used_margin(state), 0.0) * MAX_LEVERAGE / base_usd)
    units = min(want, room)
    if units < 1:
        return [dict(od, event="cancel", reason="cancelled: no free margin", at=ts(when).isoformat())]
    pos = add_position(state, od["pair"], od["side"], units, price, when, mids,
                       sl=od.get("sl"), tp=od.get("tp"), trail=od.get("trail"),
                       trail_after=od.get("trail_after"), close_at=od.get("close_at"),
                       note=od.get("note", ""), entry_kind=od["kind"])
    pos["from_order"] = od["id"]
    pos["order_price"] = od["price"]   # kept for the self-review: entry slippage = entry against this
    out = [dict(pos, event="fill", reason="filled", kind=od["kind"], at=ts(when).isoformat())]
    if od.get("oco"):
        for other in [o for o in state["orders"] if o.get("oco") == od["oco"]]:
            state["orders"].remove(other)
            out.append(dict(other, event="cancel", reason="cancelled: other side filled",
                            at=ts(when).isoformat()))
    return out


def process_bars(state: dict, bars: dict, upto: pd.Timestamp) -> tuple[list, dict]:
    """Replay 1-minute bars after the last mark and execute everything resting.

    Per bar, in order: timed exits, stop losses, targets, trailing-stop updates,
    pending entry orders, then the margin stop-out. Conservative fills: a stop is
    checked before a target inside the same bar, a stop gapped through fills at
    the bar open, a target or limit fills at its own price, and a trailing stop
    only tightens after the bar that made the new high or low.
    Returns (events, mids as of `upto`).
    """
    last = ts(state["last_mark"])
    mids, rows = {}, {}
    for pair, df in bars.items():
        prior = df[df.index <= last]
        if len(prior):
            mids[pair] = float(prior["Close"].iloc[-1])
        elif len(df):
            mids[pair] = float(df["Open"].iloc[0])
        win = df[(df.index > last) & (df.index <= upto)]
        rows[pair] = {
            t: (float(o), float(h), float(l), float(c))
            for t, o, h, l, c in zip(win.index, win["Open"], win["High"], win["Low"], win["Close"])
        }
    times = sorted(set().union(*[set(r) for r in rows.values()])) if rows else []
    events = []
    for t in times:
        for pos in list(state["positions"]):
            bar = rows[pos["pair"]].get(t)
            if bar is None or t <= ts(pos["opened_bar"]):
                continue
            o, h, l, _ = bar
            hs, pp, is_long = half_spread(pos["pair"]), pip(pos["pair"]), pos["side"] == "long"
            sl, tp = pos.get("sl"), pos.get("tp")
            stop_name = "trailing stop" if pos.get("trailed") else "stop-loss"
            done = None
            if pos.get("close_at") and t >= ts(pos["close_at"]):
                done = (o - hs if is_long else o + hs, "timed exit")
            elif is_long:
                if sl is not None and l - hs <= sl:
                    done = (min(sl, o - hs), stop_name)
                elif tp is not None and h - hs >= tp:
                    done = (tp, "take-profit")
            else:
                if sl is not None and h + hs >= sl:
                    done = (max(sl, o + hs), stop_name)
                elif tp is not None and l + hs <= tp:
                    done = (tp, "take-profit")
            if done:
                events.append(close_position(state, pos, done[0], t, done[1], mids))
                continue
            if pos.get("trail"):
                best = h - hs if is_long else l + hs
                gain = best - pos["entry"] if is_long else pos["entry"] - best
                if gain >= (pos.get("trail_after") or 0) * pp:
                    new = best - pos["trail"] * pp if is_long else best + pos["trail"] * pp
                    if sl is None or (new > sl if is_long else new < sl):
                        pos["sl"], pos["trailed"] = round(new, 6), True
        for od in list(state["orders"]):
            if not any(o["id"] == od["id"] for o in state["orders"]):
                continue  # already cancelled by its OCO partner in this bar
            if od.get("expire") and t >= ts(od["expire"]):
                state["orders"] = [o for o in state["orders"] if o["id"] != od["id"]]
                events.append(dict(od, event="cancel", reason="expired", at=t.isoformat()))
                continue
            bar = rows[od["pair"]].get(t)
            if bar is None or t <= ts(od["created_bar"]):
                continue
            o, h, l, _ = bar
            hs, is_long, price, fill = half_spread(od["pair"]), od["side"] == "long", od["price"], None
            if od.get("active_from") and not od.get("armed"):
                # opt-in (--active-from): the order sleeps until its time. If the market is already
                # past its price when it wakes, it is cancelled, as placing it then would be rejected.
                if t < ts(od["active_from"]):
                    continue
                if not order_makes_sense(od["side"], od["kind"], price, o - hs, o + hs):
                    state["orders"] = [x for x in state["orders"] if x["id"] != od["id"]]
                    events.append(dict(od, event="cancel", at=t.isoformat(),
                                       reason="cancelled: price was already past it when it switched on"))
                    continue
                od["armed"] = True
            if od["kind"] == "stop":
                if is_long and h + hs >= price:
                    fill = max(price, o + hs)
                elif not is_long and l - hs <= price:
                    fill = min(price, o - hs)
            elif (is_long and l + hs <= price) or (not is_long and h - hs >= price):
                fill = price
            if fill is not None:
                events.extend(fill_order(state, od, fill, t, mids))
        for pair, r in rows.items():
            if t in r:
                mids[pair] = r[t][3]
        if state["positions"]:
            worst = {}
            for pos in state["positions"]:
                bar = rows[pos["pair"]].get(t)
                hs = half_spread(pos["pair"])
                if bar is None or t <= ts(pos["opened_bar"]):
                    worst[pos["id"]] = exit_price(pos, mids[pos["pair"]])
                else:
                    worst[pos["id"]] = bar[2] - hs if pos["side"] == "long" else bar[1] + hs
            eq = state["balance"] + sum(pnl_usd(p, worst[p["id"]], mids) for p in state["positions"])
            if eq <= STOP_OUT_LEVEL * used_margin(state):
                for pos in list(state["positions"]):
                    events.append(close_position(state, pos, worst[pos["id"]], t, "margin stop-out", mids))
                state["balance"] = max(state["balance"], 0.0)
    if times:
        state["last_mark"] = max(last, times[-1]).isoformat()
    return events, mids


def open_position(state, pair, side, mids, now, units=None, lev=None, sl=None, tp=None,
                  sl_pips=None, tp_pips=None, trail=None, trail_after=None, close_at=None, note=""):
    check_open(state, now)
    check_pair_side(pair, side)
    eq = equity(state, mids)
    base_usd = usd_per(pair[:3], mids)
    if units is None:
        if lev is None:
            raise TradeError("give --units or --lev")
        units = int(eq * lev / base_usd)
    if units <= 0:
        raise TradeError("position size must be positive")
    hs = half_spread(pair)
    entry = mids[pair] + hs if side == "long" else mids[pair] - hs
    out = mids[pair] - hs if side == "long" else mids[pair] + hs   # where it could be closed now
    sl, tp = stops_from(pair, side, entry, sl, tp, sl_pips, tp_pips)
    if sl is not None and ((side == "long" and sl >= out) or (side == "short" and sl <= out)):
        raise TradeError("stop loss is inside the spread; it would trigger at once")
    margin = units * base_usd / MAX_LEVERAGE
    free = eq - used_margin(state)
    if margin > free:
        raise TradeError(f"not enough free margin: need ${margin:.2f}, have ${free:.2f} "
                         f"(max extra notional ${max(free, 0) * MAX_LEVERAGE:,.0f})")
    return add_position(state, pair, side, units, entry, now, mids, sl=sl, tp=tp, trail=trail,
                        trail_after=trail_after, close_at=close_at, note=note)


def order_makes_sense(side, kind, price, bid, ask) -> bool:
    """A stop order sits beyond the market in its own direction, a limit order on the pullback side."""
    return {("long", "stop"): price > ask, ("short", "stop"): price < bid,
            ("long", "limit"): price < ask, ("short", "limit"): price > bid}[(side, kind)]


def place_order(state, pair, side, kind, price, mids, now, units=None, lev=None, sl=None, tp=None,
                sl_pips=None, tp_pips=None, trail=None, trail_after=None, expire=None, oco=None,
                close_at=None, note="", active_from=None):
    """Rest a pending entry. stop = enter on a breakout through `price`; limit = enter on a pullback to it.

    `active_from` (opt-in): the executor ignores the order until that time, so a bracket around a
    release can be placed hours ahead without ordinary drift triggering it.
    """
    if state["finished"] or now >= WINDOW_CLOSE:
        raise TradeError("experiment is finished")
    check_pair_side(pair, side)
    if kind not in ("stop", "limit"):
        raise TradeError("order kind must be stop or limit")
    if units is None and lev is None:
        raise TradeError("give --units or --lev")
    hs = half_spread(pair)
    bid, ask = mids[pair] - hs, mids[pair] + hs
    if not order_makes_sense(side, kind, price, bid, ask):
        raise TradeError(f"{side} {kind} at {price} makes no sense with bid {bid:.5f} / ask {ask:.5f}")
    if active_from:
        if ts(active_from) >= WINDOW_CLOSE:
            raise TradeError("--active-from is after the experiment ends")
        if expire and ts(active_from) >= ts(expire):
            raise TradeError("--active-from must be earlier than --expire")
    sl, tp = stops_from(pair, side, price, sl, tp, sl_pips, tp_pips)
    od = {
        "id": state["next_id"], "pair": pair, "side": side, "kind": kind, "price": price,
        "units": units, "lev": lev, "sl": sl, "tp": tp, "trail": trail or None,
        "trail_after": trail_after or None, "expire": ts(expire).isoformat() if expire else None,
        "oco": oco, "close_at": ts(close_at).isoformat() if close_at else None,
        "created_at": now.isoformat(), "created_bar": now.floor("min").isoformat(), "note": note,
    }
    if active_from:
        od["active_from"] = ts(active_from).isoformat()
    state["next_id"] += 1
    state["orders"].append(od)
    return od


# ---- market data -----------------------------------------------------------
FEED_MISSES = 0   # pairs Yahoo returned nothing for in the latest load_bars call


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[["Open", "High", "Low", "Close"]].dropna()
    idx = df.index
    df.index = (idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")).floor("min")
    df = df.groupby(level=0).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"})
    # a bad tick must not trigger stops: cap each wick at 1% beyond the bar's body
    body_hi, body_lo = df[["Open", "Close"]].max(axis=1), df[["Open", "Close"]].min(axis=1)
    df["High"] = df["High"].clip(lower=body_hi, upper=body_hi * 1.01)
    df["Low"] = df["Low"].clip(lower=body_lo * 0.99, upper=body_lo)
    return df


def load_bars(now: pd.Timestamp) -> dict:
    """1-minute bars for every pair: local cache topped up from Yahoo."""
    import yfinance as yf

    global FEED_MISSES
    FEED_MISSES = 0
    cache = {}
    if CACHE_PATH.exists():
        try:
            cache = pd.read_pickle(CACHE_PATH)
        except Exception:
            cache = {}
    complete = all(p in cache and len(cache[p]) for p in PAIRS)
    gap = now - min(cache[p].index[-1] for p in PAIRS) if complete else None
    if gap is None:
        period = "7d"
    elif gap < pd.Timedelta(minutes=10) and (now.hour, now.minute) > (0, 20):
        period = "1d"
    else:
        period = "5d"
    tickers = [p + "=X" for p in PAIRS]
    fresh = {}
    try:
        raw = yf.download(tickers, period=period, interval="1m", group_by="ticker",
                          progress=False, auto_adjust=False, threads=True)
        for p in PAIRS:
            fresh[p] = _clean(raw[p + "=X"])
    except Exception:
        fresh = {}
    out = {}
    for p in PAIRS:
        if p not in fresh or fresh[p].empty:
            try:
                fresh[p] = _clean(yf.Ticker(p + "=X").history(period=period, interval="1m"))
            except Exception:
                fresh[p] = pd.DataFrame(columns=["Open", "High", "Low", "Close"])
        FEED_MISSES += int(fresh[p].empty)
        parts = [d for d in (cache.get(p), fresh[p]) if d is not None and len(d)]
        if not parts:
            raise TradeError(f"no price data for {p}")
        df = pd.concat(parts)
        df = df[~df.index.duplicated(keep="last")].sort_index()
        out[p] = df[df.index >= now - pd.Timedelta(days=10)]
    save_cache(out, now)
    return out


# ---- persistence and output ------------------------------------------------
def replace_file(tmp, dest, tries: int = 6, wait: float = 0.25) -> None:
    """os.replace that outlasts a brief lock on the old file.

    On Windows the swap fails with PermissionError while any other program has
    the old file open (a virus scan, a git status, a sync client). Those locks
    last a fraction of a second, so try again before giving up.
    """
    for attempt in range(tries):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)


def log_error(now: pd.Timestamp, text: str) -> None:
    lines = LOG_PATH.read_text(encoding="utf-8").splitlines()[-300:] if LOG_PATH.exists() else []
    lines.append(f"{now:%Y-%m-%d %H:%M} UTC {text}")
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_cache(out: dict, now: pd.Timestamp) -> bool:
    """Write the price cache. It only saves a download, so a run never stops because of it:
    on failure the bars already in memory are used and the next run downloads the gap again."""
    try:
        tmp = CACHE_PATH.with_suffix(".tmp")
        pd.to_pickle(out, tmp)
        replace_file(tmp, CACHE_PATH)
        return True
    except OSError as err:
        try:
            log_error(now, f"price cache not saved, run continued: {type(err).__name__}: {err}")
        except OSError:
            pass
        return False



class Lock:
    """One writer at a time: the every-minute tick and the CLI share state.json."""

    def __enter__(self):
        deadline = time.time() + 90
        while True:
            try:
                self.fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - LOCK_PATH.stat().st_mtime > 180:
                        LOCK_PATH.unlink()
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise TradeError("account is busy (lock held); try again")
                time.sleep(0.5)

    def __exit__(self, *exc):
        os.close(self.fd)
        try:
            LOCK_PATH.unlink()
        except OSError:
            pass


def load_state() -> dict:
    if not STATE_PATH.exists():
        raise TradeError("no state.json yet; run `init` first")
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    for key, default in new_state(pd.Timestamp.now(tz="UTC")).items():
        state.setdefault(key, default)
    return state


def save_state(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    replace_file(tmp, STATE_PATH)


def append_journal(text: str) -> None:
    with JOURNAL_PATH.open("a", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n\n")


def record(state: dict, when, text: str, journal: bool = True) -> None:
    """Add a line to the activity feed shown on the dashboard, and to the journal."""
    state["log"].append({"t": ts(when).isoformat(timespec="minutes"), "text": text})
    if journal:
        append_journal(f"- ({ts(when):%a %Y-%m-%d %H:%M} UTC) {text}")


def fmt(pair: str, price) -> str:
    if price is None:
        return "-"
    return f"{price:.3f}" if pair.endswith("JPY") else f"{price:.5f}"


def describe_event(e: dict) -> str:
    pair = e["pair"]
    if "exit" in e:
        return (f"#{e['id']} {e['side']} {e['units']:,} {pair} closed by {e['reason']} at "
                f"{fmt(pair, e['exit'])}, P&L ${e['pnl']:+.2f}")
    if e.get("event") == "fill":
        return (f"Order filled: #{e['id']} {e['side']} {e['units']:,} {pair} at {fmt(pair, e['entry'])} "
                f"({e['kind']} entry, notional ${e['notional_usd']:,.0f}), SL {fmt(pair, e['sl'])}, "
                f"TP {fmt(pair, e['tp'])}")
    return f"Order #{e['id']} {e['side']} {e['kind']} {pair} at {fmt(pair, e['price'])} {e['reason']}"


def note_health(state, bars, prev, upto, resting, ages) -> None:
    """Count how well the executor kept up while the market was live, for the self-review."""
    h = state.setdefault("health", {})
    idx = bars["EURUSD"].index
    behind = int(((idx > prev) & (idx <= upto)).sum())   # bars replayed in this run; 1 or 2 = on time
    h["runs"] = h.get("runs", 0) + 1
    h["age_sum"] = round(h.get("age_sum", 0.0) + min(ages.values()).total_seconds() / 60, 2)
    h["feed_misses"] = h.get("feed_misses", 0) + FEED_MISSES
    if resting:
        h["resting_runs"] = h.get("resting_runs", 0) + 1
        h["late_runs"] = h.get("late_runs", 0) + int(behind > 3)
        h["worst_catchup"] = max(h.get("worst_catchup", 0), behind)


def sync(state: dict, now: pd.Timestamp):
    """Fetch prices, replay bars since the last mark, auto-finish after the window."""
    bars = load_bars(now)
    upto = min(now.floor("min") - MINUTE, WINDOW_CLOSE)
    prev, resting = ts(state["last_mark"]), bool(state["positions"] or state["orders"])
    events, _ = process_bars(state, bars, upto)
    mids = {p: float(df["Close"].iloc[-1]) for p, df in bars.items()}
    ages = {p: now - df.index[-1] for p, df in bars.items()}
    live = min(ages.values()) < STALE_AFTER
    if live and not state["finished"]:
        note_health(state, bars, prev, upto, resting, ages)
    for e in events:
        when = e.get("closed_at") or e.get("at")
        line = "Algorithm: " + describe_event(e)
        print(line)
        record(state, when, line)
    if now >= WINDOW_CLOSE and not state["finished"]:
        end_mids = {p: float(df[df.index <= WINDOW_CLOSE]["Close"].iloc[-1]) for p, df in bars.items()}
        for pos in list(state["positions"]):
            done = close_position(state, pos, exit_price(pos, end_mids[pos["pair"]]),
                                  WINDOW_CLOSE, "experiment end", end_mids)
            record(state, WINDOW_CLOSE, describe_event(done))
            events.append(done)
        state["orders"] = []
        state["finished"] = True
    eq = equity(state, mids)
    curve = state["equity_curve"]
    due = not curve or now - ts(curve[-1]["t"]) >= pd.Timedelta(minutes=5)
    if events or (live and due):
        curve.append({"t": now.isoformat(timespec="minutes"), "equity": round(eq, 4),
                      "balance": round(state["balance"], 4)})
    return bars, mids, ages


def write_dashboard(state, bars, mids, now) -> None:
    import fx_chart

    for path, live in ((DASHBOARD_PATH, True), (SNAPSHOT_PATH, False)):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(fx_chart.render(state, bars, mids, now, live=live), encoding="utf-8")
        replace_file(tmp, path)


def print_status(state: dict, mids: dict, ages: dict, now: pd.Timestamp) -> None:
    eq, um = equity(state, mids), used_margin(state)
    live = min(ages.values()) < STALE_AFTER
    notional = sum(p["notional_usd"] for p in state["positions"])
    print(f"Time {now:%Y-%m-%d %H:%M} UTC | market {'LIVE' if live else 'CLOSED/STALE'} | "
          f"{'FINISHED' if state['finished'] else 'running'}")
    print(f"Balance ${state['balance']:.2f} | Equity ${eq:.2f} ({(eq / START_BALANCE - 1) * 100:+.1f}% "
          f"since start) | Used margin ${um:.2f} | Free margin ${eq - um:.2f}")
    print(f"Leverage in use {notional / eq if eq > 0 else 0:.1f}x of {MAX_LEVERAGE:.0f}x | "
          f"max new notional ${max(eq - um, 0) * MAX_LEVERAGE:,.0f}")
    if not state["finished"]:
        left = (WINDOW_CLOSE - now).total_seconds() / 3600
        print(f"Window closes {WINDOW_CLOSE:%a %Y-%m-%d %H:%M} UTC ({max(left, 0):.1f}h left)")
    if um:
        print(f"Margin level {eq / um * 100:.0f}% (stop-out at {STOP_OUT_LEVEL * 100:.0f}%)")
    if not state["positions"]:
        print("No open positions.")
    for p in state["positions"]:
        px = exit_price(p, mids[p["pair"]])
        sign = 1 if p["side"] == "long" else -1
        pips = sign * (px - p["entry"]) / pip(p["pair"])
        extra = f" trail {p['trail']:g}p" if p.get("trail") else ""
        extra += f" close-at {p['close_at'][:16]}" if p.get("close_at") else ""
        print(f"  POS #{p['id']} {p['side']:5} {p['units']:>7,} {p['pair']} entry {fmt(p['pair'], p['entry'])} "
              f"now {fmt(p['pair'], px)} ({pips:+.1f} pips, ${pnl_usd(p, px, mids):+.2f}) "
              f"SL {fmt(p['pair'], p['sl'])} TP {fmt(p['pair'], p['tp'])}{extra} "
              f"notional ${p['notional_usd']:,.0f} | {p['note']}")
    for o in state["orders"]:
        size = f"{o['units']:,} units" if o.get("units") else f"{o['lev']:g}x equity"
        extra = f" oco {o['oco']}" if o.get("oco") else ""
        if o.get("active_from") and not o.get("armed"):
            extra += f" ASLEEP until {o['active_from'][:16]}"
        extra += f" expires {o['expire'][:16]}" if o.get("expire") else ""
        print(f"  ORDER #{o['id']} {o['side']} {o['kind']} {o['pair']} at {fmt(o['pair'], o['price'])} "
              f"({size}) SL {fmt(o['pair'], o['sl'])} TP {fmt(o['pair'], o['tp'])}{extra} | {o['note']}")
    print(f"Closed trades: {len(state['closed'])}, realized ${sum(c['pnl'] for c in state['closed']):+.2f}")


def print_quotes(bars: dict, now: pd.Timestamp) -> None:
    print(f"{'pair':7} {'mid':>9} {'sprd':>4} {'1h%':>6} {'24h%':>6} {'5d%':>6} "
          f"{'5d low':>9} {'5d high':>9} {'ATR1h':>6} {'trend1h':>8} {'age':>6}")
    for pair, full in bars.items():
        df = full[full.index >= full.index[-1] - pd.Timedelta(days=5)]
        c = df["Close"]
        last = float(c.iloc[-1])

        def chg(delta):
            past = c[c.index <= c.index[-1] - delta]
            return (last / float(past.iloc[-1]) - 1) * 100 if len(past) else float("nan")

        h1 = df.resample("1h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
        prev = h1["Close"].shift(1)
        tr = pd.concat([h1["High"] - h1["Low"], (h1["High"] - prev).abs(), (h1["Low"] - prev).abs()],
                       axis=1).max(axis=1)
        atr = float(tr.tail(14).mean()) / pip(pair)
        e20 = float(h1["Close"].ewm(span=20).mean().iloc[-1])
        e50 = float(h1["Close"].ewm(span=50).mean().iloc[-1])
        trend = "up" if last > e20 > e50 else "down" if last < e20 < e50 else "mixed"
        age = (now - df.index[-1]).total_seconds() / 60
        print(f"{pair:7} {fmt(pair, last):>9} {PAIRS[pair]:>4.1f} {chg(pd.Timedelta(hours=1)):>+6.2f} "
              f"{chg(pd.Timedelta(hours=24)):>+6.2f} {(last / float(c.iloc[0]) - 1) * 100:>+6.2f} "
              f"{fmt(pair, float(df['Low'].min())):>9} {fmt(pair, float(df['High'].max())):>9} "
              f"{atr:>6.1f} {trend:>8} {age:>5.0f}m")
    print("mid = Yahoo last; sprd and ATR1h in pips; 5d = last five days of bars; age = minutes since last bar")


def daily_trend(df: pd.DataFrame) -> dict | None:
    """The bigger picture from daily bars: what five days of minute bars cannot show.

    df has High, Low, Close, one row per day, oldest first (about three months).
    """
    if df is None or len(df) < 25:
        return None
    c = df["Close"].astype(float)
    last, lo, hi = float(c.iloc[-1]), float(df["Low"].min()), float(df["High"].max())
    e20, e50 = float(c.ewm(span=20).mean().iloc[-1]), float(c.ewm(span=50).mean().iloc[-1])
    steps = [1 if d > 0 else -1 if d < 0 else 0 for d in c.diff().dropna()]
    streak = 0
    for s in reversed(steps):                 # closes in a row in the direction of the latest one
        if s == 0 or (streak and s != (1 if streak > 0 else -1)):
            break
        streak += s
    return {"last": last, "m1": (last / float(c.iloc[-22]) - 1) * 100, "m3": (last / float(c.iloc[0]) - 1) * 100,
            "low": lo, "high": hi, "pos": (last - lo) / (hi - lo) * 100 if hi > lo else 50.0,
            "trend": "up" if last > e20 > e50 else "down" if last < e20 < e50 else "mixed", "streak": streak}


def load_daily() -> dict:
    """Three months of daily bars per pair from Yahoo. A pair that fails is left out; never raises."""
    out = {}
    try:
        import yfinance as yf
    except Exception:
        return out
    for p in PAIRS:
        try:
            df = yf.Ticker(p + "=X").history(period="3mo", interval="1d")[["High", "Low", "Close"]].dropna()
            if len(df):
                out[p] = df
        except Exception:
            continue
    return out


def print_daily(daily: dict) -> None:
    print(f"\n{'pair':7} {'1mo%':>6} {'3mo%':>6} {'3mo low':>9} {'3mo high':>9} {'in range':>8} {'trendD':>7} {'streak':>7}")
    for pair in PAIRS:
        t = daily_trend(daily.get(pair))
        if t is None:
            print(f"{pair:7} no daily data")
            continue
        print(f"{pair:7} {t['m1']:>+6.2f} {t['m3']:>+6.2f} {fmt(pair, t['low']):>9} {fmt(pair, t['high']):>9} "
              f"{t['pos']:>7.0f}% {t['trend']:>7} {t['streak']:>+7d}")
    print("daily bars, about three months; in range = where the price sits between the 3-month low (0%) and high "
          "(100%); trendD = daily trend (price against its 20- and 50-day averages); streak = daily closes in a row "
          "up (+) or down (-)")


def print_report(state: dict, mids: dict) -> None:
    eq = equity(state, mids)
    closed = state["closed"]
    wins = [c for c in closed if c["pnl"] > 0]
    print(f"Start ${START_BALANCE:.2f} -> equity ${eq:.2f} ({(eq / START_BALANCE - 1) * 100:+.1f}%, "
          f"{eq / START_BALANCE:.2f}x)")
    print(f"Trades closed {len(closed)}, winners {len(wins)}, "
          f"win rate {len(wins) / len(closed) * 100 if closed else 0:.0f}%, "
          f"realized ${sum(c['pnl'] for c in closed):+.2f}")
    curve = [START_BALANCE] + [e["equity"] for e in state["equity_curve"]]
    peak, dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak if peak else 0.0)
    print(f"Equity high ${max(curve):.2f}, low ${min(curve):.2f}, max drawdown {dd * 100:.1f}% (5-minute samples)")
    for c in closed:
        print(f"  #{c['id']} {c['side']:5} {c['units']:>7,} {c['pair']} {fmt(c['pair'], c['entry'])} -> "
              f"{fmt(c['pair'], c['exit'])} ${c['pnl']:+.2f} [{c['reason']}] "
              f"{c['opened_at'][:16]} -> {c['closed_at'][:16]} | {c['note']}")


# ---- CLI -------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("init", "status", "tick", "dashboard", "close-all", "cancel-all", "finish", "report",
                 "review"):
        sub.add_parser(name)
    q = sub.add_parser("quotes")
    q.add_argument("--daily", action="store_true",
                   help="also print the 1-month and 3-month trend of every pair from daily bars")

    def sizing_and_stops(p):
        p.add_argument("--units", type=int)
        p.add_argument("--lev", type=float, help="size as a multiple of equity (at fill time for orders)")
        p.add_argument("--sl", type=float, help="stop loss price")
        p.add_argument("--tp", type=float, help="target price")
        p.add_argument("--sl-pips", type=float, help="stop loss as pips from entry")
        p.add_argument("--tp-pips", type=float, help="target as pips from entry")
        p.add_argument("--trail", type=float, help="trailing stop distance in pips")
        p.add_argument("--trail-after", type=float, help="start trailing after this many pips of profit")
        p.add_argument("--close-at", help="UTC time to close the position regardless of price")
        p.add_argument("--note", default="")

    o = sub.add_parser("open", help="market order now")
    o.add_argument("pair")
    o.add_argument("side", choices=["long", "short"])
    sizing_and_stops(o)
    d = sub.add_parser("order", help="pending entry executed by the algorithm")
    d.add_argument("pair")
    d.add_argument("side", choices=["long", "short"])
    d.add_argument("kind", choices=["stop", "limit"])
    d.add_argument("price", type=float)
    sizing_and_stops(d)
    d.add_argument("--expire", help="UTC time after which the order is cancelled")
    d.add_argument("--oco", help="group name: when one order in the group fills, the rest cancel")
    d.add_argument("--active-from", help="UTC time before which the algorithm ignores the order (it can "
                                         "still expire); if price is already past it then, it is cancelled")
    c = sub.add_parser("close")
    c.add_argument("id", type=int)
    c.add_argument("--note", default="")
    x = sub.add_parser("cancel")
    x.add_argument("id", type=int)
    m = sub.add_parser("modify", help="change the stops on an open position")
    m.add_argument("id", type=int)
    m.add_argument("--sl", type=float)
    m.add_argument("--tp", type=float)
    m.add_argument("--trail", type=float, help="0 switches trailing off")
    m.add_argument("--trail-after", type=float)
    m.add_argument("--close-at")
    lv = sub.add_parser("level", help="draw a horizontal line on a pair's chart")
    lv.add_argument("pair")
    lv.add_argument("price", type=float)
    lv.add_argument("label")
    zn = sub.add_parser("zone", help="shade a price band on a pair's chart")
    zn.add_argument("pair")
    zn.add_argument("low", type=float)
    zn.add_argument("high", type=float)
    zn.add_argument("label")
    ln = sub.add_parser("line", help="draw a trend line through two (UTC time, price) points")
    ln.add_argument("pair")
    ln.add_argument("t1")
    ln.add_argument("p1", type=float)
    ln.add_argument("t2")
    ln.add_argument("p2", type=float)
    ln.add_argument("label")
    ev = sub.add_parser("event", help="mark a scheduled news event on every chart")
    ev.add_argument("time")
    ev.add_argument("label")
    um = sub.add_parser("unmark", help="remove drawings by id, or all drawings for a pair")
    um.add_argument("ids", nargs="*", type=int)
    um.add_argument("--pair")
    dc = sub.add_parser("decide", help="log a decision; it becomes a numbered flag on the chart")
    dc.add_argument("--pair")
    dc.add_argument("--title", required=True)
    dc.add_argument("--text", required=True)
    dc.add_argument("--expect", choices=["up", "down"],
                    help="the direction this decision forecasts for --pair; scored later by `review`")
    lr = sub.add_parser("learn", help="log a lesson from the self-review and what was changed because of it")
    lr.add_argument("--kind", required=True, choices=["strategy", "algorithm", "process"])
    lr.add_argument("--title", required=True)
    lr.add_argument("--text", required=True)
    lr.add_argument("--trades", nargs="*", type=int, default=[], help="trade ids that are the evidence")
    return ap


def run(args, now: pd.Timestamp) -> None:
    state = load_state()
    bars, mids, ages = sync(state, now)
    stamp = f"{now:%a %Y-%m-%d %H:%M} UTC"
    cmd = args.cmd

    if cmd == "quotes":
        print_quotes(bars, now)
        if getattr(args, "daily", False):
            print_daily(load_daily())
    elif cmd == "open":
        pair = args.pair.upper()
        if pair in ages and ages[pair] > STALE_AFTER:
            raise TradeError(f"{pair} quote is {ages[pair]} old; market closed or data stale")
        pos = open_position(state, pair, args.side, mids, now, units=args.units, lev=args.lev,
                            sl=args.sl, tp=args.tp, sl_pips=args.sl_pips, tp_pips=args.tp_pips,
                            trail=args.trail, trail_after=args.trail_after,
                            close_at=ts(args.close_at).isoformat() if args.close_at else None, note=args.note)
        q = usd_per(pair[3:], mids)
        risk = abs(pos["entry"] - pos["sl"]) * pos["units"] * q if pos["sl"] is not None else None
        gain = abs(pos["tp"] - pos["entry"]) * pos["units"] * q if pos["tp"] is not None else None
        line = (f"Opened #{pos['id']} {pos['side']} {pos['units']:,} {pair} at {fmt(pair, pos['entry'])}, "
                f"SL {fmt(pair, pos['sl'])}, TP {fmt(pair, pos['tp'])}, notional ${pos['notional_usd']:,.0f}, "
                f"${pos['units'] * pip(pair) * q:.3f}/pip, "
                f"risk {'$%.2f' % risk if risk is not None else 'stop-out only'}, "
                f"reward {'$%.2f' % gain if gain is not None else 'open'}. {args.note}")
        print(line)
        record(state, now, line)
    elif cmd == "order":
        pair = args.pair.upper()
        od = place_order(state, pair, args.side, args.kind, args.price, mids, now, units=args.units,
                         lev=args.lev, sl=args.sl, tp=args.tp, sl_pips=args.sl_pips, tp_pips=args.tp_pips,
                         trail=args.trail, trail_after=args.trail_after, expire=args.expire, oco=args.oco,
                         close_at=args.close_at, note=args.note, active_from=args.active_from)
        size = f"{od['units']:,} units" if od.get("units") else f"{od['lev']:g}x equity at fill"
        wake = f", asleep until {od['active_from'][:16]} UTC" if od.get("active_from") else ""
        line = (f"Placed order #{od['id']} {od['side']} {od['kind']} {pair} at {fmt(pair, od['price'])} "
                f"({size}), SL {fmt(pair, od['sl'])}, TP {fmt(pair, od['tp'])}{wake}. {args.note}")
        print(line)
        record(state, now, line)
    elif cmd in ("cancel", "cancel-all"):
        targets = [o for o in state["orders"] if cmd == "cancel-all" or o["id"] == args.id]
        if cmd == "cancel" and not targets:
            raise TradeError(f"no pending order #{args.id}")
        for od in targets:
            state["orders"].remove(od)
            line = f"Cancelled order #{od['id']} {od['side']} {od['kind']} {od['pair']} at {fmt(od['pair'], od['price'])}"
            print(line)
            record(state, now, line)
    elif cmd in ("close", "close-all", "finish"):
        targets = [p for p in state["positions"] if cmd != "close" or p["id"] == args.id]
        if cmd == "close" and not targets:
            raise TradeError(f"no open position #{args.id}")
        for pos in targets:
            e = close_position(state, pos, exit_price(pos, mids[pos["pair"]]), now, "manual close", mids)
            line = f"{describe_event(e)}. {getattr(args, 'note', '')}"
            print(line)
            record(state, now, line)
        if cmd == "finish":
            state["orders"] = []
            state["finished"] = True
            print("Experiment marked finished.")
    elif cmd == "modify":
        pos = next((p for p in state["positions"] if p["id"] == args.id), None)
        if pos is None:
            raise TradeError(f"no open position #{args.id}")
        pair, out = pos["pair"], exit_price(pos, mids[pos["pair"]])
        d = 1 if pos["side"] == "long" else -1
        sl = args.sl if args.sl is not None else pos["sl"]
        tp = args.tp if args.tp is not None else pos["tp"]
        if (sl is not None and (sl - out) * d >= 0) or (tp is not None and (tp - out) * d <= 0):
            raise TradeError(f"stops must bracket the current exit price {fmt(pair, out)}")
        pos["sl"], pos["tp"] = sl, tp
        if args.trail is not None:
            pos["trail"] = args.trail or None
        if args.trail_after is not None:
            pos["trail_after"] = args.trail_after or None
        if args.close_at:
            pos["close_at"] = ts(args.close_at).isoformat()
        line = (f"Modified #{pos['id']} {pair}: SL {fmt(pair, sl)}, TP {fmt(pair, tp)}"
                + (f", trail {pos['trail']:g} pips" if pos.get("trail") else ""))
        print(line)
        record(state, now, line)
    elif cmd in ("level", "zone", "line"):
        pair = args.pair.upper()
        check_pair_side(pair, "long")
        mark = {"id": state["next_id"], "pair": pair, "kind": cmd, "label": args.label,
                "t": now.isoformat(timespec="minutes")}
        if cmd == "level":
            mark["p1"] = args.price
        elif cmd == "zone":
            mark["p1"], mark["p2"] = min(args.low, args.high), max(args.low, args.high)
        else:
            mark.update(t1=ts(args.t1).isoformat(), p1=args.p1, t2=ts(args.t2).isoformat(), p2=args.p2)
            if ts(args.t1) >= ts(args.t2):
                raise TradeError("line needs t1 before t2")
        state["next_id"] += 1
        state["annotations"].append(mark)
        print(f"Drawing #{mark['id']} added to {pair}: {cmd} {args.label}")
    elif cmd == "event":
        state["events"].append({"id": state["next_id"], "t": ts(args.time).isoformat(), "label": args.label})
        state["next_id"] += 1
        print(f"Event marked: {ts(args.time):%a %H:%M} UTC {args.label}")
    elif cmd == "unmark":
        if not args.ids and not args.pair:
            raise TradeError("give drawing ids or --pair")
        keep = lambda a: a["id"] not in args.ids and a.get("pair") != (args.pair or "").upper()
        before = len(state["annotations"]) + len(state["events"])
        state["annotations"] = [a for a in state["annotations"] if keep(a)]
        state["events"] = [e for e in state["events"] if e["id"] not in args.ids]
        print(f"Removed {before - len(state['annotations']) - len(state['events'])} drawing(s).")
    elif cmd == "decide":
        pair = args.pair.upper() if args.pair else None
        if pair:
            check_pair_side(pair, "long")
        if args.expect and not pair:
            raise TradeError("--expect needs --pair")
        n = len(state["decisions"]) + 1
        eq = equity(state, mids)
        state["decisions"].append({"n": n, "t": now.isoformat(timespec="minutes"), "pair": pair,
                                   "title": args.title, "text": args.text, "equity": round(eq, 2),
                                   "expect": args.expect, "price": mids[pair] if pair else None})
        append_journal(f"### Decision {n}: {args.title}\n\n{stamp} | {pair or 'all pairs'} | "
                       f"equity ${eq:.2f}\n\n{args.text}")
        print(f"Decision {n} logged.")
    elif cmd == "learn":
        n = len(state["lessons"]) + 1
        state["lessons"].append({"n": n, "t": now.isoformat(timespec="minutes"), "kind": args.kind,
                                 "title": args.title, "text": args.text, "trades": args.trades,
                                 "equity": round(equity(state, mids), 2)})
        append_journal(f"### Lesson {n} ({args.kind}): {args.title}\n\n{stamp}\n\n{args.text}")
        print(f"Lesson {n} logged.")
    elif cmd == "report":
        print_report(state, mids)
    elif cmd == "review":
        import fx_review

        print(fx_review.text(fx_review.build(state, bars, mids, now)))

    save_state(state)
    write_dashboard(state, bars, mids, now)
    if cmd == "decide":
        SNAPSHOT_DIR.mkdir(exist_ok=True)
        shutil.copyfile(SNAPSHOT_PATH, SNAPSHOT_DIR / f"decision-{len(state['decisions']):02d}-{now:%Y%m%d-%H%M}.html")
    if cmd == "dashboard":
        print(f"Live page: {DASHBOARD_PATH}\nShareable copy: {SNAPSHOT_PATH}")
    elif cmd not in ("quotes", "report", "tick", "review"):
        print_status(state, mids, ages, now)


def tick(now: pd.Timestamp) -> int:
    """Entry point for the every-minute scheduled task. Silent; errors go to tick.log."""
    if sys.stdout is None or sys.stderr is None:   # pythonw has no console
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        if not STATE_PATH.exists():
            return 0
        peek = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        idle = not peek.get("positions") and not peek.get("orders")
        if peek.get("finished") or (idle and now.minute % 5):
            return 0   # nothing resting: a redraw every five minutes is enough
        with Lock():
            run(argparse.Namespace(cmd="tick"), now)
        return 0
    except Exception as err:   # never let the scheduled task die noisily
        log_error(now, f"{type(err).__name__}: {err}")
        return 1


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    now = pd.Timestamp.now(tz="UTC")
    if args.cmd == "tick":
        return tick(now)
    try:
        if args.cmd == "init":
            if STATE_PATH.exists():
                raise TradeError("state.json already exists; delete it by hand to start over")
            save_state(new_state(now))
            print(f"Paper account created with ${START_BALANCE:.2f}.")
            return 0
        with Lock():
            run(args, now)
        return 0
    except TradeError as err:
        print(f"REJECTED: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
