"""Self-review for the stocks week bot.

Measures three things so each check-in can improve on the last one:
  trades     what each closed trade did while open and after it was closed
  forecasts  whether the direction called in a decision turned out right
  executor   whether the every-minute algorithm kept up with the market

This module only measures. Conclusions are drawn by the strategist at the
check-in and logged with `st_paper.py learn`.
"""
from __future__ import annotations

import re

import pandas as pd

import st_paper as fx

AFTER = pd.Timedelta(hours=4)          # how long after an exit we keep watching the price
STOP_EXITS = ("stop-loss", "trailing stop", "margin stop-out")
FORECAST_NOISE = 0.3                   # percent; a smaller move counts as neither right nor wrong


def session(t) -> str:
    t = fx.ts(t)
    since_open = (t - t.normalize() - fx.SESSION[0]).total_seconds() / 3600
    return "first hour" if since_open < 1 else "last hour" if since_open >= 5.5 else "midday"


def trade_review(t: dict, bars: dict, mids: dict) -> dict:
    """Post-mortem of one closed trade. Distances are percent of the entry price, at the price the trade
    could exit at. The keys keep the forex engine's names: "pips" means percent here."""
    pair, pp, hs = t["pair"], fx.pct(t["entry"]), fx.half_spread(t["pair"])
    d = 1 if t["side"] == "long" else -1
    entry, out = t["entry"], t["exit"]
    result = d * (out - entry) / pp
    sl0, tp0 = t.get("sl0", t.get("sl")), t.get("tp0", t.get("tp"))
    risk = abs(entry - sl0) / pp if sl0 is not None else None
    goal = abs(tp0 - entry) / pp if tp0 is not None else None
    opened, closed = fx.ts(t["opened_bar"]), fx.ts(t["closed_at"]).floor("min")
    mfe, mae = max(result, 0.0), max(-result, 0.0)   # best and worst point while the trade was open
    after_for = after_against = None
    target_after = False
    df = bars.get(pair)
    if df is not None and len(df):
        during = df[(df.index > opened) & (df.index < closed)]
        if len(during):
            hi, lo = float(during["High"].max()), float(during["Low"].min())
            mfe = max(mfe, ((hi - hs - entry) if d == 1 else (entry - lo - hs)) / pp)
            mae = max(mae, ((entry - lo + hs) if d == 1 else (hi + hs - entry)) / pp)
        later = df[(df.index > closed) & (df.index <= closed + AFTER)]
        if len(later):
            hi, lo = float(later["High"].max()), float(later["Low"].min())
            after_for = max(((hi - hs - out) if d == 1 else (out - lo - hs)) / pp, 0.0)
            after_against = max(((out - lo + hs) if d == 1 else (hi + hs - out)) / pp, 0.0)
            if tp0 is not None:
                target_after = (hi - hs >= tp0) if d == 1 else (lo + hs <= tp0)
    stopped = t["reason"] in STOP_EXITS
    if stopped and t["pnl"] < 0 and target_after:
        verdict = "Stopped out, then price reached the target: right idea, stop too tight or entry too early"
    elif t["pnl"] <= 0 and risk and mfe >= risk:
        verdict = "Was ahead by the full risk and gave it back: a break-even or trailing stop was missing"
    elif stopped and t["pnl"] < 0 and risk and mfe < 0.3 * risk:
        verdict = "Wrong from the start: price never moved in favour"
    elif stopped and t["pnl"] < 0 and after_against is not None and risk and after_against >= risk:
        verdict = f"The stop did its job: price ran another {after_against:.1f}% against"
    elif t["pnl"] > 0 and mfe > 0 and result < 0.4 * mfe:
        verdict = f"Kept {result / mfe * 100:.0f}% of the best move: exit too slow or trail too wide"
    elif t["reason"] == "take-profit" and goal and after_for is not None and after_for >= 0.5 * goal:
        verdict = f"Target hit, then price ran another {after_for:.1f}%: target was tight"
    elif t["pnl"] > 0:
        verdict = "Worked as planned"
    else:
        verdict = "Loss within the plan"
    return {
        "id": t["id"], "pair": pair, "side": t["side"], "pnl": t["pnl"], "reason": t["reason"],
        "entry_kind": t.get("entry_kind", "market"), "session": session(t["opened_at"]),
        "pips": round(result, 2), "risk_pips": round(risk, 2) if risk else None,
        "goal_pips": round(goal, 2) if goal else None, "r": round(result / risk, 2) if risk else None,
        "mfe": round(mfe, 2), "mae": round(mae, 2),
        "kept": round(result / mfe, 2) if mfe > 0 and result > 0 else None,
        "after_for": None if after_for is None else round(after_for, 2),
        "after_against": None if after_against is None else round(after_against, 2),
        "target_after": bool(target_after),
        "spread_usd": round(t["units"] * fx.half_spread(pair) * 2, 3),
        "minutes": int((fx.ts(t["closed_at"]) - fx.ts(t["opened_at"])).total_seconds() // 60),
        "verdict": verdict, "note": t.get("note", ""),
    }


def forecast_review(dec: dict, bars: dict, now: pd.Timestamp) -> dict | None:
    """Score a decision that called a direction: where was the price 4 and 24 hours later?"""
    pair = dec.get("pair")
    if not dec.get("expect") or pair not in bars or dec.get("price") is None:
        return None
    df, t0, pp = bars[pair], fx.ts(dec["t"]), fx.pct(dec["price"])
    d = 1 if dec["expect"] == "up" else -1
    out = {"n": dec["n"], "pair": pair, "expect": dec["expect"], "title": dec["title"]}
    for hours in (4, 24):
        when = t0 + pd.Timedelta(hours=hours)
        seen = df[(df.index > t0) & (df.index <= when)]
        if not len(seen):
            out[f"h{hours}"] = out[f"h{hours}_final"] = None
            continue
        move = d * (float(seen["Close"].iloc[-1]) - dec["price"]) / pp
        out[f"h{hours}"] = round(move, 2)
        out[f"h{hours}_final"] = bool(now >= when)
    score = out["h24"] if out.get("h24_final") else out["h4"] if out.get("h4_final") else None
    out["result"] = (None if score is None else "right" if score >= FORECAST_NOISE
                     else "wrong" if score <= -FORECAST_NOISE else "flat")
    return out


def order_price(t: dict, state: dict) -> float | None:
    """The price an entry order was resting at, or None for a market entry.

    Fills made before the engine recorded it on the position are read from the account log.
    """
    if t.get("order_price") is not None:
        return float(t["order_price"])
    if t.get("from_order") is None:
        return None
    placed = re.compile(rf"Placed order #{int(t['from_order'])} \w+ \w+ \w+ at ([0-9.]+)")
    for e in state.get("log", []):
        m = placed.match(e.get("text", ""))
        if m:
            return float(m.group(1))
    return None


def entry_review(t: dict, state: dict, mids: dict) -> dict | None:
    """How far from its order price an entry filled. Positive slip is a worse price than asked for."""
    want = order_price(t, state)
    if want is None:
        return None
    pair, pp = t["pair"], fx.pct(t["entry"])
    d = 1 if t["side"] == "long" else -1
    slip = d * (t["entry"] - want) / pp
    return {
        "id": t["id"], "pair": pair, "side": t["side"], "kind": t.get("entry_kind", "market"),
        "open": "exit" not in t, "want": want, "got": t["entry"], "slip": round(slip, 3),
        "cost_usd": round(slip * pp * t["units"], 2),
    }


def group(rows: list, key: str) -> dict:
    out = {}
    for r in rows:
        g = out.setdefault(r[key], {"n": 0, "wins": 0, "pnl": 0.0})
        g["n"] += 1
        g["wins"] += int(r["pnl"] > 0)
        g["pnl"] = round(g["pnl"] + r["pnl"], 2)
    return out


def build(state: dict, bars: dict, mids: dict, now: pd.Timestamp) -> dict:
    trades = [trade_review(t, bars, mids) for t in state["closed"]]
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    rs = [t["r"] for t in trades if t["r"] is not None]
    kept = [t["kept"] for t in trades if t["kept"] is not None]
    gross_win, gross_loss = sum(t["pnl"] for t in wins), -sum(t["pnl"] for t in losses)
    forecasts = [f for f in (forecast_review(d, bars, now) for d in state["decisions"]) if f]
    scored = [f for f in forecasts if f["result"] in ("right", "wrong")]
    h = state.get("health", {})
    errors = []
    if fx.LOG_PATH.exists():
        errors = fx.LOG_PATH.read_text(encoding="utf-8").splitlines()[-5:]
    return {
        "trades": trades,
        "summary": {
            "n": len(trades), "wins": len(wins),
            "win_rate": len(wins) / len(trades) if trades else None,
            "net": round(sum(t["pnl"] for t in trades), 2),
            "avg_win": round(gross_win / len(wins), 2) if wins else None,
            "avg_loss": round(-gross_loss / len(losses), 2) if losses else None,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
            "kept": round(sum(kept) / len(kept), 2) if kept else None,
            "spread_usd": round(sum(t["spread_usd"] for t in trades), 2),
            "stopped_then_right": sum(1 for t in trades if t["verdict"].startswith("Stopped out, then")),
            "by_pair": group(trades, "pair"), "by_reason": group(trades, "reason"),
            "by_entry": group(trades, "entry_kind"), "by_session": group(trades, "session"),
        },
        "entries": [e for e in (entry_review(t, state, mids) for t in state["closed"] + state["positions"]) if e],
        "forecasts": forecasts,
        "forecast_score": {"right": sum(1 for f in scored if f["result"] == "right"), "scored": len(scored)},
        "health": {
            "runs": h.get("runs", 0), "resting_runs": h.get("resting_runs", 0),
            "late_runs": h.get("late_runs", 0), "worst_catchup": h.get("worst_catchup", 0),
            "feed_misses": h.get("feed_misses", 0),
            "avg_delay_min": round(h["age_sum"] / h["runs"], 1) if h.get("runs") else None,
            "errors": errors,
        },
        "lessons": state.get("lessons", []),
    }


def text(rv: dict) -> str:
    """Plain-text review for the check-in to read."""
    s, out = rv["summary"], []
    num = lambda v, f="{:+.2f}": "-" if v is None else f.format(v)
    out.append("== TRADES ==")
    if not rv["trades"]:
        out.append("No closed trades yet.")
    else:
        out.append(f"{s['n']} closed, {s['wins']} winners ({s['win_rate'] * 100:.0f}%), net ${s['net']:+.2f}, "
                   f"avg win ${num(s['avg_win'])}, avg loss ${num(s['avg_loss'])}, "
                   f"profit factor {num(s['profit_factor'], '{:.2f}')}, avg result {num(s['avg_r'])}R, "
                   f"winners kept {num(s['kept'] and s['kept'] * 100, '{:.0f}')}% of their best move, "
                   f"spread paid ${s['spread_usd']:.2f}, stopped-then-right {s['stopped_then_right']}")
        for name, key in (("pair", "by_pair"), ("exit", "by_reason"), ("entry", "by_entry"), ("session", "by_session")):
            parts = [f"{k}: {g['wins']}/{g['n']} won, ${g['pnl']:+.2f}" for k, g in s[key].items()]
            out.append(f"  by {name}: " + "; ".join(parts))
        for t in rv["trades"]:
            out.append(
                f"  #{t['id']} {t['side']} {t['pair']} ({t['entry_kind']} entry, {t['session']}, {t['minutes']} min) "
                f"${t['pnl']:+.2f} = {t['pips']:+.2f}% = {num(t['r'])}R | stop {num(t['risk_pips'], '{:.2f}')}% "
                f"target {num(t['goal_pips'], '{:.2f}')}% | best +{t['mfe']:.2f}% worst -{t['mae']:.2f}% | "
                f"4h after exit: {num(t['after_for'], '+{:.2f}%')} for, {num(t['after_against'], '-{:.2f}%')} against | "
                f"closed by {t['reason']} | {t['verdict']} | thesis: {t['note']}")
    entries = rv.get("entries") or []
    if entries:
        out.append("== ENTRY FILLS (order price against the price filled; + is worse than asked) ==")
        for kind in sorted({e["kind"] for e in entries}):
            es = [e for e in entries if e["kind"] == kind]
            out.append(f"  {kind} entries: {len(es)}, average slip {sum(e['slip'] for e in es) / len(es):+.3f}%, "
                       f"total cost ${sum(e['cost_usd'] for e in es):+.2f}")
        for e in entries:
            out.append(f"  #{e['id']} {e['side']} {e['pair']} {e['kind']} at {fx.fmt(e['pair'], e['want'])}, "
                       f"filled {fx.fmt(e['pair'], e['got'])}: {e['slip']:+.3f}% = ${e['cost_usd']:+.2f}"
                       f"{' (still open)' if e['open'] else ''}")
    out.append("== FORECASTS (decisions logged with --expect) ==")
    if not rv["forecasts"]:
        out.append("None yet.")
    for f in rv["forecasts"]:
        marks = [f"{h}h {num(f[f'h{h}'], '{:+.2f}')}%{'' if f[f'h{h}_final'] else ' so far'}"
                 for h in (4, 24) if f[f"h{h}"] is not None]
        out.append(f"  decision {f['n']} {f['pair']} {f['expect']}: {', '.join(marks) or 'too early'} "
                   f"-> {f['result'] or 'pending'} | {f['title']}")
    fs = rv["forecast_score"]
    if fs["scored"]:
        out.append(f"  {fs['right']} of {fs['scored']} scored forecasts right "
                   f"(a move under {FORECAST_NOISE:g}% counts as flat and is not scored)")
    h = rv["health"]
    out.append("== EXECUTOR (the every-minute algorithm) ==")
    out.append(f"{h['runs']} runs with the market live, {h['resting_runs']} of them with something resting; "
               f"late (more than 3 bars behind) {h['late_runs']} times, worst catch-up {h['worst_catchup']} bars; "
               f"price feed gaps {h['feed_misses']}; newest price on average "
               f"{num(h['avg_delay_min'], '{:.1f}')} min old")
    out.append("tick.log tail: " + (" || ".join(h["errors"]) if h["errors"] else "no errors logged"))
    out.append("== LESSONS SO FAR ==")
    if not rv["lessons"]:
        out.append("None yet.")
    for l in rv["lessons"]:
        out.append(f"  L{l['n']} ({l['kind']}, {l['t'][:16]}): {l['title']}")
    return "\n".join(out)
