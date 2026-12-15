"""Dashboard for the stocks week experiment: one self-contained HTML page.

Candlestick charts are drawn as inline SVG, with everything the account and the
analyst put on them: entries, stops, targets, pending orders, drawn levels,
zones and trend lines, scheduled news events, trade outcomes, and a numbered
flag for every logged decision.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from html import escape

import pandas as pd

import st_paper as fx
import st_review

W, H = 712, 350            # price chart viewBox
ML, MR, MT, MB = 6, 60, 28, 22
VIEWS = (("v1", "5min", 156, "5-minute candles, 2 sessions"), ("v2", "30min", 104, "30-minute candles, 8 sessions"))

CSS = """
:root{--fb-ink:#191919;--fb-ink2:#666;--fb-grid:#e7e7e7;--fb-axis:#c2c2c2;--fb-card:#fff;--fb-page:#f9f9f9;
--fb-up:#008a17;--fb-down:#dc3c3d;--fb-c1:#257de0;--fb-c2:#f47230;--fb-c3:#6a4ce2;--fb-line:rgba(11,11,11,.1)}
@media (prefers-color-scheme:dark){:root{--fb-ink:#efefef;--fb-ink2:#9c9c9c;--fb-grid:#303030;--fb-axis:#474747;
--fb-card:#191919;--fb-page:#0b0b0b;--fb-up:#0aac23;--fb-down:#eb6263;--fb-c1:#338ced;--fb-c2:#e76624;
--fb-c3:#9887ef;--fb-line:rgba(255,255,255,.1)}}
.fx{--ink:var(--foreground,var(--fb-ink));--ink2:var(--muted-foreground,var(--fb-ink2));--grid:var(--fb-grid);
--axis:var(--fb-axis);--surf:var(--card,var(--fb-card));--up:var(--success,var(--fb-up));
--down:var(--destructive,var(--fb-down));--c1:var(--fb-c1);--c2:var(--fb-c2);--c3:var(--fb-c3);
--hair:var(--border,var(--fb-line));color:var(--ink);font-family:var(--font-sans,system-ui,-apple-system,"Segoe UI",sans-serif);
font-size:14px;line-height:1.45;max-width:1040px;margin:0 auto}
.fx *{box-sizing:border-box}
.fx h1{font-size:19px;margin:0 0 2px}.fx h2{font-size:15px;margin:0}.fx h3{font-size:13px;margin:14px 0 6px}
.fx .muted{color:var(--ink2)}.fx .small{font-size:12px}
.fx .card{background:var(--surf);border:1px solid var(--hair);border-radius:var(--radius,10px);padding:16px;margin:12px 0}
.fx .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:10px;margin:12px 0}
.fx .tile{background:var(--surf);border:1px solid var(--hair);border-radius:var(--radius,10px);padding:12px 14px}
.fx .tile .k{font-size:12px;color:var(--ink2)}.fx .tile .v{font-size:21px;font-weight:650}
.fx .tile.hero .v{font-size:30px}.fx .tile .s{font-size:12px;color:var(--ink2)}
.fx .pos{color:var(--up)}.fx .neg{color:var(--down)}
.fx svg{display:block;width:100%;height:auto;touch-action:pan-y}
.fx svg text{font-family:inherit;fill:var(--ink2);font-size:10.5px}
.fx svg .lbl{fill:var(--ink);paint-order:stroke;stroke:var(--surf);stroke-width:3px;stroke-linejoin:round}
.fx .head{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.fx table{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}
.fx th{text-align:left;font-weight:500;color:var(--ink2);border-bottom:1px solid var(--hair);padding:4px 8px 4px 0}
.fx td{padding:5px 8px 5px 0;border-bottom:1px solid var(--hair);vertical-align:top}
.fx .scroll{overflow-x:auto}
.fx input[name=tf]{position:absolute;opacity:0;pointer-events:none}
.fx .seg{display:inline-flex;border:1px solid var(--hair);border-radius:8px;overflow:hidden;margin-top:8px}
.fx .seg label{padding:5px 11px;font-size:12.5px;cursor:pointer;color:var(--ink2)}
.fx #tf1:checked~.seg label[for=tf1],.fx #tf2:checked~.seg label[for=tf2]{background:var(--ink);color:var(--surf)}
.fx #tf1:focus-visible~.seg label[for=tf1],.fx #tf2:focus-visible~.seg label[for=tf2]{outline:2px solid var(--c1)}
.fx .v2{display:none}.fx #tf2:checked~.body .v2{display:block}.fx #tf2:checked~.body .v1{display:none}
.fx .key{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--ink2);margin-top:8px}
.fx .key span{display:inline-flex;align-items:center;gap:5px}.fx .key svg{width:22px;height:8px;display:inline-block}
.fx .dec{display:grid;grid-template-columns:26px 1fr;gap:2px 8px;margin:10px 0}
.fx .dec .n{width:22px;height:22px;border-radius:50%;background:var(--ink);color:var(--surf);font-size:12px;
font-weight:650;display:flex;align-items:center;justify-content:center}
.fx .dec .t{font-weight:600}.fx .dec p{margin:2px 0 0;white-space:pre-wrap}
.fx .dec .n.l{border-radius:6px;width:26px;background:var(--c3)}
.fx .tag{display:inline-block;border:1px solid var(--hair);border-radius:6px;padding:0 6px;font-size:11px;color:var(--ink2)}
.fx .tiles.mini .tile{padding:9px 12px}.fx .tiles.mini .tile .v{font-size:17px}
.fx ul.feed{list-style:none;padding:0;margin:0;font-size:12.5px}.fx ul.feed li{padding:4px 0;border-bottom:1px solid var(--hair)}
#fxtip{position:fixed;display:none;pointer-events:none;z-index:9;background:var(--popover,var(--fb-card));
color:var(--foreground,var(--fb-ink));border:1px solid var(--border,var(--fb-line));border-radius:8px;padding:7px 9px;
font:12px/1.4 var(--font-sans,system-ui,sans-serif);box-shadow:0 4px 14px rgba(0,0,0,.18);font-variant-numeric:tabular-nums}
#fxtip .tt{color:var(--muted-foreground,var(--fb-ink2));margin-bottom:2px}#fxtip span{display:block}
#fxtip b{font-weight:650;margin-right:6px}
"""

JS = """
(()=>{const tip=document.getElementById('fxtip');
document.querySelectorAll('svg[data-c]').forEach(svg=>{
const d=JSON.parse(svg.dataset.c),x0=+svg.dataset.x0,st=+svg.dataset.st,vw=+svg.dataset.w,dp=+svg.dataset.dp,
hair=svg.querySelector('.hairline');
svg.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect(),vx=(e.clientX-r.left)/r.width*vw;
let i=Math.floor((vx-x0)/st);i=Math.max(0,Math.min(d.length-1,i));const p=d[i],cx=x0+(i+.5)*st;
hair.setAttribute('x1',cx);hair.setAttribute('x2',cx);hair.style.display='';tip.replaceChildren();
const h=document.createElement('div');h.className='tt';h.textContent=p[0];tip.append(h);
(p.length>2?['open','high','low','close']:['equity']).forEach((k,j)=>{const s=document.createElement('span'),
b=document.createElement('b');b.textContent=p.length>2?p[j+1].toFixed(dp):'$'+p[1].toFixed(2);s.append(b,k);tip.append(s)});
tip.style.display='block';const tw=tip.offsetWidth;
tip.style.left=(e.clientX+14+tw>innerWidth?e.clientX-14-tw:e.clientX+14)+'px';tip.style.top=(e.clientY+14)+'px'});
svg.addEventListener('pointerleave',()=>{hair.style.display='none';tip.style.display='none'})});
try{const k='fx-tf',s=localStorage.getItem(k);if(s&&document.getElementById(s))document.getElementById(s).checked=true;
document.querySelectorAll('input[name=tf]').forEach(i=>i.addEventListener('change',()=>localStorage.setItem(k,i.id)))}catch(e){}
})();
"""


# ---- small formatters ------------------------------------------------------
def money(x: float, signed: bool = False) -> str:
    if signed:
        return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}"
    return f"${x:,.2f}"


def cls(x: float) -> str:
    return "pos" if x > 0 else "neg" if x < 0 else ""


def local_tz():
    return datetime.now().astimezone().tzinfo


def tz_label() -> str:
    off = datetime.now().astimezone().utcoffset().total_seconds() / 3600
    return f"UTC{off:+g}"


def loc(t, pattern="%a %d %b %H:%M") -> str:
    return fx.ts(t).tz_convert(local_tz()).strftime(pattern)


def ohlc(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()


def nice_ticks(lo: float, hi: float, n: int = 5) -> list:
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step) * step
    return [first + i * step for i in range(int((hi - first) / step) + 1)]


# ---- price chart -----------------------------------------------------------
def price_chart(pair, df, state, mids, rule, n, view) -> str:
    full = ohlc(df, rule)
    c = full.tail(n)
    days = c.index.normalize()
    if len(c) and days[0] != days[-1] and (days == days[0]).sum() < (full.index.normalize() == days[0]).sum():
        c = c[days != days[0]]          # start at a session open, not part-way through an older day
    if len(c) < 5:
        return f'<p class="muted {view}">Not enough price data for {pair} yet.</p>'
    secs = pd.Timedelta(rule).total_seconds()
    future = max(10, int(len(c) * 0.16))          # blank room on the right for what comes next
    pw, ph = W - ML - MR, H - MT - MB
    step = pw / (len(c) + future)
    right = W - MR
    tsec = [t.timestamp() for t in c.index]

    def xt(t) -> float:
        s = fx.ts(t).timestamp()
        if s >= tsec[-1]:
            i = len(c) - 1 + (s - tsec[-1]) / secs
        elif s <= tsec[0]:
            i = (s - tsec[0]) / secs
        else:
            k = max(j for j in range(len(tsec)) if tsec[j] <= s)
            i = k + min((s - tsec[k]) / secs, 1.0)
        return ML + (i + 0.5) * step

    positions = [p for p in state["positions"] if p["pair"] == pair]
    orders = [o for o in state["orders"] if o["pair"] == pair]
    closed = [t for t in state["closed"] if t["pair"] == pair and fx.ts(t["closed_at"]) >= c.index[0]]
    marks = [a for a in state["annotations"] if a["pair"] == pair]
    lo, hi = float(c["Low"].min()), float(c["High"].max())
    rng = (hi - lo) or 0.01
    wanted = [v for p in positions for v in (p["entry"], p["sl"], p["tp"])]
    wanted += [v for o in orders for v in (o["price"], o["sl"], o["tp"])]
    wanted += [v for t in closed for v in (t["entry"], t["exit"])]
    wanted += [a[k] for a in marks if a["kind"] != "line" for k in ("p1", "p2") if a.get(k)]
    for v in wanted:
        if v is not None and lo - 1.2 * rng <= v <= hi + 1.2 * rng:
            lo, hi = min(lo, v), max(hi, v)
    pad = (hi - lo) * 0.07 or max(hi * 0.001, 0.01)   # a price that has not moved still gets an axis
    lo, hi = lo - pad, hi + pad

    def yp(p) -> float:
        return MT + (hi - p) / (hi - lo) * ph

    visible = lambda p: p is not None and lo <= p <= hi
    dp = 2
    uid = f"{pair}{view}"
    out = [f'<svg class="{view}" viewBox="0 0 {W} {H}" role="img" aria-label="{pair} candlestick chart" '
           f'data-x0="{ML}" data-st="{step:.4f}" data-w="{W}" data-dp="{dp}" data-c="{{DATA}}">',
           f'<defs><clipPath id="cp{uid}"><rect x="{ML}" y="{MT}" width="{pw}" height="{ph}"/></clipPath></defs>']

    # grid, price axis, day separators
    for v in nice_ticks(lo, hi):
        y = yp(v)
        out.append(f'<line x1="{ML}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" stroke="var(--grid)"/>'
                   f'<text x="{right + 6}" y="{y + 3.5:.1f}">{v:.{dp}f}</text>')
    local = c.index.tz_convert(local_tz())
    hour_every = 2 if secs <= 900 else 0
    label_x = -1e9                      # where the last time label was written, so two never overlap
    for i, t in enumerate(local):
        x = ML + i * step
        if i == 0 or t.date() != local[i - 1].date():
            if i:
                out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{MT}" y2="{H - MB}" stroke="var(--axis)"/>')
            out.append(f'<text x="{x + 3:.1f}" y="{H - 7}" style="fill:var(--ink)">{t:%a %d}</text>')
            label_x = x + 24
        elif hour_every and t.minute == 0 and t.hour % hour_every == 0 and t.hour and x - label_x > 46:
            label_x = x
            out.append(f'<text x="{x:.1f}" y="{H - 7}" text-anchor="middle">{t:%H:%M}</text>')
    out.append(f'<line x1="{ML}" x2="{right}" y1="{H - MB}" y2="{H - MB}" stroke="var(--axis)"/>')

    over = [f'<g clip-path="url(#cp{uid})">']
    # shaded zones sit behind the candles
    for a in marks:
        if a["kind"] == "zone":
            y1, y2 = yp(min(a["p2"], hi)), yp(max(a["p1"], lo))
            if y2 > y1:
                over.append(f'<rect x="{ML}" y="{y1:.1f}" width="{pw}" height="{y2 - y1:.1f}" '
                            f'fill="var(--c3)" opacity=".13"/>')
    # candles: hollow = up, filled = down
    paths = {"uw": [], "ub": [], "dw": [], "db": []}
    bw = max(1.2, step * 0.64)
    for i, (o, h, l, cl) in enumerate(zip(c["Open"], c["High"], c["Low"], c["Close"])):
        x = ML + (i + 0.5) * step
        top, bot = yp(max(o, cl)), yp(min(o, cl))
        bot = max(bot, top + 1)
        k = "u" if cl >= o else "d"
        paths[k + "w"].append(f"M{x:.1f} {yp(h):.1f}V{top:.1f}M{x:.1f} {bot:.1f}V{yp(l):.1f}")
        paths[k + "b"].append(f"M{x - bw / 2:.1f} {top:.1f}h{bw:.1f}v{bot - top:.1f}h{-bw:.1f}z")
    over.append(f'<path d="{"".join(paths["uw"])}" stroke="var(--up)" fill="none"/>'
                f'<path d="{"".join(paths["ub"])}" stroke="var(--up)" fill="var(--surf)"/>'
                f'<path d="{"".join(paths["dw"])}" stroke="var(--down)" fill="none"/>'
                f'<path d="{"".join(paths["db"])}" stroke="var(--down)" fill="var(--down)"/>')

    # horizontal lines: (price, x-start, label, colour, dash, width)
    lines = []
    for a in marks:
        if a["kind"] == "level" and visible(a["p1"]):
            lines.append((a["p1"], ML, f'{a["label"]} {fx.fmt(pair, a["p1"])}', "var(--c3)", "", 1.4))
        elif a["kind"] == "zone":
            mid = (max(a["p1"], lo) + min(a["p2"], hi)) / 2
            if visible(mid):
                lines.append((mid, None, f'{a["label"]} {fx.fmt(pair, a["p1"])} to {fx.fmt(pair, a["p2"])}',
                              "var(--c3)", "", 0))
    q = 1.0
    for o in orders:
        x0 = max(ML, min(xt(o["created_at"]), right - 40))
        d = 1 if o["side"] == "long" else -1
        name = f'#{o["id"]} {"buy" if d > 0 else "sell"} {o["kind"]}'
        if o.get("active_from") and not o.get("armed"):
            name += f' (asleep until {loc(o["active_from"], "%a %H:%M")})'
        if visible(o["price"]):
            lines.append((o["price"], x0, f'{name} {fx.fmt(pair, o["price"])}', "var(--c1)", "2 3", 1.6))
        for key, tag, colour in (("sl", "stop", "var(--down)"), ("tp", "target", "var(--up)")):
            if visible(o.get(key)):
                lines.append((o[key], x0, f'#{o["id"]} {tag} if filled {fx.fmt(pair, o[key])}', colour, "1 4", 1.1))
    for p in positions:
        x0 = max(ML, min(xt(p["opened_at"]), right - 40))
        if visible(p["entry"]):
            now_pnl = fx.pnl_usd(p, fx.exit_price(p, mids[pair]), mids)
            lines.append((p["entry"], x0, f'#{p["id"]} {p["side"]} entry {fx.fmt(pair, p["entry"])} '
                          f'({money(now_pnl, True)} now)', "var(--ink)", "", 1.6))
        for key, tag, colour in (("sl", "trailing stop" if p.get("trail") else "stop", "var(--down)"),
                                 ("tp", "target", "var(--up)")):
            if visible(p.get(key)):
                result = fx.pnl_usd(p, p[key], mids)
                lines.append((p[key], x0, f'#{p["id"]} {tag} {fx.fmt(pair, p[key])} ({money(result, True)})',
                              colour, "6 4", 1.6))
    labels = []
    for price, x0, text, colour, dash, width in lines:
        y = yp(price)
        if width:
            over.append(f'<line x1="{x0:.1f}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" stroke="{colour}" '
                        f'stroke-width="{width}"{f" stroke-dasharray={chr(34)}{dash}{chr(34)}" if dash else ""}/>')
        labels.append([y - 4 if width else y + 4, text])

    # trend lines, extended to the right edge
    for a in marks:
        if a["kind"] == "line":
            x1, x2, y1, y2 = xt(a["t1"]), xt(a["t2"]), yp(a["p1"]), yp(a["p2"])
            if x2 - x1 > 0.5:
                ye = y2 + (y2 - y1) / (x2 - x1) * (right - x2)
                over.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{right}" y2="{ye:.1f}" stroke="var(--c2)" '
                            f'stroke-width="1.6"/>')
                if MT < ye < H - MB:
                    labels.append([ye - 4, a["label"]])

    # scheduled news events
    for e in state["events"]:
        x = xt(e["t"])
        if ML + 2 < x < right - 1:
            anchor = "end" if x > right - 110 else "start"
            over.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{MT}" y2="{H - MB}" stroke="var(--ink2)" '
                        f'stroke-dasharray="3 3"/>')
            over.append(f'<text class="lbl" x="{x + (-4 if anchor == "end" else 4):.1f}" y="{H - MB - 6}" '
                        f'text-anchor="{anchor}">{escape(e["label"])} {loc(e["t"], "%a %H:%M")}</text>')

    # trades: triangle at the entry, dot at the exit, joined by a line coloured by result
    for t in closed + positions:
        xe, ye = xt(t["opened_at"]), yp(t["entry"])
        s = 5.5 if t["side"] == "long" else -5.5
        if "exit" in t:
            xx, yx = xt(t["closed_at"]), yp(t["exit"])
            colour = "var(--up)" if t["pnl"] >= 0 else "var(--down)"
            over.append(f'<line x1="{xe:.1f}" y1="{ye:.1f}" x2="{xx:.1f}" y2="{yx:.1f}" stroke="{colour}" '
                        f'stroke-width="1.6" stroke-dasharray="1 3" stroke-linecap="round"/>'
                        f'<circle cx="{xx:.1f}" cy="{yx:.1f}" r="4.5" fill="{colour}" stroke="var(--surf)" stroke-width="2"/>')
            over.append(f'<text class="lbl" x="{xx + 8:.1f}" y="{yx + 4:.1f}">{money(t["pnl"], True)}</text>')
        over.append(f'<path d="M{xe:.1f} {ye - s:.1f}l5.5 {2 * s:.1f}h-11z" fill="var(--ink)" stroke="var(--surf)" '
                    f'stroke-width="2" stroke-linejoin="round"/>')

    # line labels, right-aligned and pushed apart so they do not overlap
    labels.sort()
    for i in range(1, len(labels)):
        labels[i][0] = max(labels[i][0], labels[i - 1][0] + 12)
    for y, text in labels:
        over.append(f'<text class="lbl" x="{right - 5}" y="{min(max(y, MT + 10), H - MB - 3):.1f}" '
                    f'text-anchor="end">{escape(text)}</text>')
    over.append("</g>")
    out += over

    # numbered decision flags along the top
    for d in state["decisions"]:
        if d.get("pair") in (pair, None):
            x = xt(d["t"])
            if ML + 8 <= x <= right - 8:
                out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="22" y2="{H - MB}" stroke="var(--ink)" '
                           f'stroke-width="1" stroke-dasharray="2 4" opacity=".7"/>'
                           f'<circle cx="{x:.1f}" cy="12" r="9" fill="var(--ink)"/>'
                           f'<text x="{x:.1f}" y="15.5" text-anchor="middle" '
                           f'style="fill:var(--surf);font-weight:650">{d["n"]}</text>')

    # current price tag on the axis
    last = float(c["Close"].iloc[-1])
    y = yp(last)
    out.append(f'<line x1="{ML + len(c) * step:.1f}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" stroke="var(--ink2)" '
               f'stroke-dasharray="1 3"/><rect x="{right + 1}" y="{y - 8:.1f}" width="{MR - 2}" height="16" rx="3" '
               f'fill="var(--ink)"/><text x="{right + 5}" y="{y + 3.5:.1f}" style="fill:var(--surf);font-weight:650">'
               f'{fx.fmt(pair, last)}</text>')
    out.append(f'<line class="hairline" y1="{MT}" y2="{H - MB}" stroke="var(--ink2)" style="display:none"/></svg>')
    data = [[t.strftime("%a %d %b %H:%M"), round(o, dp), round(h, dp), round(l, dp), round(cl, dp)]
            for t, o, h, l, cl in zip(local, c["Open"], c["High"], c["Low"], c["Close"])]
    return "".join(out).replace("{DATA}", escape(json.dumps(data, separators=(",", ":")), quote=True))


# ---- equity chart ----------------------------------------------------------
def equity_chart(state) -> str:
    curve = state["equity_curve"]
    if len(curve) < 2:
        return '<p class="muted">The equity line starts once the market opens and the first prices arrive.</p>'
    eh, top, bottom = 170, 14, 22
    vals = [e["equity"] for e in curve]
    lo, hi = min(vals + [fx.START_BALANCE]), max(vals + [fx.START_BALANCE])
    pad = (hi - lo) * 0.12 or 1.0
    lo, hi = max(lo - pad, 0), hi + pad
    pw = W - ML - MR
    step = pw / len(vals)
    yp = lambda v: top + (hi - v) / (hi - lo) * (eh - top - bottom)
    out = [f'<svg viewBox="0 0 {W} {eh}" role="img" aria-label="Account equity over time" data-x0="{ML}" '
           f'data-st="{step:.4f}" data-w="{W}" data-dp="2" data-c="{{DATA}}">']
    for v in nice_ticks(lo, hi, 4):
        out.append(f'<line x1="{ML}" x2="{W - MR}" y1="{yp(v):.1f}" y2="{yp(v):.1f}" stroke="var(--grid)"/>'
                   f'<text x="{W - MR + 6}" y="{yp(v) + 3.5:.1f}">${v:,.0f}</text>')
    y0 = yp(fx.START_BALANCE)
    out.append(f'<line x1="{ML}" x2="{W - MR}" y1="{y0:.1f}" y2="{y0:.1f}" stroke="var(--ink2)" stroke-dasharray="4 4"/>'
               f'<text class="lbl" x="{ML + 4}" y="{y0 - 4:.1f}">start ${fx.START_BALANCE:.0f}</text>')
    prev = None
    for i, e in enumerate(curve):
        day = loc(e["t"], "%a %d")
        if day != prev and i:
            x = ML + i * step
            out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top}" y2="{eh - bottom}" stroke="var(--axis)"/>'
                       f'<text x="{x + 3:.1f}" y="{eh - 7}" style="fill:var(--ink)">{day}</text>')
        prev = day
    pts = " ".join(f"{ML + (i + 0.5) * step:.1f},{yp(v):.1f}" for i, v in enumerate(vals))
    xl, yl = ML + (len(vals) - 0.5) * step, yp(vals[-1])
    out.append(f'<polyline points="{pts}" fill="none" stroke="var(--c1)" stroke-width="2" stroke-linejoin="round"/>'
               f'<circle cx="{xl:.1f}" cy="{yl:.1f}" r="4" fill="var(--c1)" stroke="var(--surf)" stroke-width="2"/>'
               f'<text class="lbl" x="{xl - 8:.1f}" y="{yl - 8:.1f}" text-anchor="end" style="font-weight:650">'
               f'{money(vals[-1])}</text>'
               f'<line x1="{ML}" x2="{W - MR}" y1="{eh - bottom}" y2="{eh - bottom}" stroke="var(--axis)"/>'
               f'<line class="hairline" y1="{top}" y2="{eh - bottom}" stroke="var(--ink2)" style="display:none"/></svg>')
    data = [[loc(e["t"]), e["equity"]] for e in curve]
    return "".join(out).replace("{DATA}", escape(json.dumps(data, separators=(",", ":")), quote=True))


# ---- page ------------------------------------------------------------------
def pairs_to_show(state) -> list:
    order = [p["pair"] for p in state["positions"]] + [o["pair"] for o in state["orders"]]
    order += [d["pair"] for d in reversed(state["decisions"]) if d.get("pair")]
    order += [t["pair"] for t in reversed(state["closed"])]
    order += [a["pair"] for a in reversed(state["annotations"])]
    order += list(fx.ALWAYS)
    return list(dict.fromkeys(order))[:4]


def key_item(label: str, stroke: str, dash: str = "", vertical: bool = False) -> str:
    geo = 'x1="11" x2="11" y1="0" y2="8"' if vertical else 'x1="0" x2="22" y1="4" y2="4"'
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<span><svg viewBox="0 0 22 8"><line {geo} stroke="{stroke}" stroke-width="2"{d}/></svg>{label}</span>'


def table(headers: list, rows: list, empty: str) -> str:
    if not rows:
        return f'<p class="muted small">{empty}</p>'
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def decision_html(d: dict) -> str:
    where = d["pair"] if d.get("pair") else "whole market"
    return (f'<div class="dec"><div class="n">{d["n"]}</div><div><div class="t">{escape(d["title"])}</div>'
            f'<div class="muted small">{loc(d["t"])} · {where} · equity {money(d["equity"])}</div>'
            f'<p>{escape(d["text"])}</p></div></div>')


# ---- self-review -----------------------------------------------------------
def excursion_chart(trades: list) -> str:
    """One row per closed trade: how far price went against and in favour, and where the trade got out."""
    rows = trades[-12:]
    lab, rgt, rh, top, bottom = 124, 104, 26, 22, 24
    span_l = 1.08 * max([t["mae"] for t in rows] + [t["risk_pips"] or 0 for t in rows] + [0.5])
    span_r = 1.08 * max([t["mfe"] for t in rows] + [t["goal_pips"] or 0 for t in rows] + [0.5])
    hgt, pw = top + rh * len(rows) + bottom, W - lab - rgt
    x = lambda v: lab + (v + span_l) / (span_l + span_r) * pw
    base = top + rh * len(rows)
    out = [f'<svg viewBox="0 0 {W} {hgt}" role="img" aria-label="Best and worst point of each closed trade, in percent">']
    for v in nice_ticks(-span_l, span_r, 6):
        out.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{top}" y2="{base}" stroke="var(--grid)"/>'
                   f'<text x="{x(v):.1f}" y="{base + 14}" text-anchor="middle">{v:+.0f}</text>')
    out.append(f'<line x1="{x(0):.1f}" x2="{x(0):.1f}" y1="{top - 4}" y2="{base}" stroke="var(--ink2)"/>'
               f'<text x="{x(0) - 7:.1f}" y="12" text-anchor="end">← against me</text>'
               f'<text x="{x(0) + 7:.1f}" y="12">in my favour →</text>'
               f'<text x="{W - rgt + 8}" y="{base + 14}">% of entry</text>')
    for i, t in enumerate(rows):
        y = top + i * rh + rh / 2
        colour = "var(--up)" if t["pnl"] > 0 else "var(--down)"
        r_txt = f' · {t["r"]:+.1f}R' if t["r"] is not None else ""
        out.append(f'<g><title>#{t["id"]} {escape(t["verdict"])}</title>'
                   f'<text x="{ML}" y="{y + 3.5:.1f}" style="fill:var(--ink)">#{t["id"]} {t["pair"]} '
                   f'{t["side"]}</text>'
                   f'<rect x="{x(-t["mae"]):.1f}" y="{y - 5:.1f}" width="{x(0) - x(-t["mae"]):.1f}" height="10" '
                   f'fill="var(--down)" fill-opacity=".3"/>'
                   f'<rect x="{x(0):.1f}" y="{y - 5:.1f}" width="{x(t["mfe"]) - x(0):.1f}" height="10" '
                   f'fill="var(--up)" fill-opacity=".3"/>')
        if t["risk_pips"]:
            out.append(f'<line x1="{x(-t["risk_pips"]):.1f}" x2="{x(-t["risk_pips"]):.1f}" y1="{y - 9:.1f}" '
                       f'y2="{y + 9:.1f}" stroke="var(--down)" stroke-width="2"/>')
        if t["goal_pips"]:
            out.append(f'<line x1="{x(t["goal_pips"]):.1f}" x2="{x(t["goal_pips"]):.1f}" y1="{y - 9:.1f}" '
                       f'y2="{y + 9:.1f}" stroke="var(--up)" stroke-width="2"/>')
        px = min(max(t["pips"], -span_l), span_r)
        out.append(f'<circle cx="{x(px):.1f}" cy="{y:.1f}" r="4.5" fill="{colour}" stroke="var(--surf)" stroke-width="2"/>'
                   f'<text x="{W - rgt + 8}" y="{y + 3.5:.1f}"><tspan style="fill:{colour};font-weight:650">'
                   f'{money(t["pnl"], True)}</tspan>{r_txt}</text></g>')
    out.append('</svg>')
    key = ('<div class="key"><span>pale bar = furthest the price went against me (left) and in my favour (right) '
           'while the trade was open</span><span>● where I got out</span>'
           f'{key_item("my stop", "var(--down)", vertical=True)}{key_item("my target", "var(--up)", vertical=True)}'
           '<span>R = result ÷ amount risked</span></div>')
    return "".join(out) + key


def review_card(state, bars, mids, now) -> str:
    rv = st_review.build(state, bars, mids, now)
    s, hl, fs = rv["summary"], rv["health"], rv["forecast_score"]
    pct = lambda v: "-" if v is None else f"{v * 100:.0f}%"
    if not hl["runs"]:
        algo, algo_sub = "-", "no live runs yet"
    else:
        algo = "on time" if not hl["late_runs"] else f"{hl['late_runs']} late"
        algo_sub = (f"{hl['runs']} runs · prices {hl['avg_delay_min']:.1f} min old"
                    + (f" · {hl['feed_misses']} feed gaps" if hl["feed_misses"] else ""))
    stats = [
        ("Win rate", pct(s["win_rate"]), f"{s['wins']} of {s['n']} closed trades"),
        ("Average trade", "-" if s["avg_r"] is None else f"{s['avg_r']:+.2f}R", "R = result ÷ amount risked"),
        ("Kept of best move", pct(s["kept"]), "winners only"),
        ("Spread paid", money(s["spread_usd"]), "the cost of trading"),
        ("Forecasts right", f"{fs['right']} of {fs['scored']}" if fs["scored"] else "-", "direction calls, scored later"),
        ("Algorithm", algo, algo_sub),
    ]
    h = ['<div class="card"><h2>Self-review: is the bot getting better?</h2>'
         '<p class="muted small" style="margin:4px 0 0">At every check-in I grade my own trades, my forecasts and the '
         'algorithm, then change the playbook or the code. Every change is listed at the bottom of this card.</p>'
         '<div class="tiles mini">']
    for k, v, sub_ in stats:
        h.append(f'<div class="tile"><div class="k">{k}</div><div class="v">{v}</div><div class="s">{sub_}</div></div>')
    h.append('</div><h3>Each closed trade: how far it went for and against me</h3>')
    if rv["trades"]:
        h.append(excursion_chart(rv["trades"]))
        rows = []
        for t in reversed(rv["trades"]):
            after = "-" if t["after_for"] is None else f"+{t['after_for']:.0f} / −{t['after_against']:.0f}"
            rows.append([f"#{t['id']}", f"{t['pair']} {t['side']}",
                         f'<span class="{cls(t["pnl"])}">{money(t["pnl"], True)}</span>',
                         "-" if t["r"] is None else f"{t['r']:+.1f}", f"+{t['mfe']:.0f} / −{t['mae']:.0f}", after,
                         escape(t["verdict"])])
        h.append('<h3>Post-mortems</h3>')
        h.append(table(["", "Trade", "Result", "R", "Best / worst (%)", "4h after exit (for / against, %)",
                        "What it shows"], rows, ""))
    else:
        h.append('<p class="muted small">No closed trades yet. Each one gets a row here showing whether the stop was '
                 'too tight, the exit too early, or the idea simply wrong.</p>')
    if rv["forecasts"]:
        cell = lambda f, k: "-" if f[k] is None else f"{f[k]:+.2f}%" + ("" if f[k + "_final"] else " so far")
        rows = [[f["n"], f"{f['pair']} {f['expect']}", cell(f, "h4"), cell(f, "h24"), f["result"] or "pending",
                 escape(f["title"])] for f in reversed(rv["forecasts"])]
        h.append('<h3>Forecast scorecard (moves counted in the direction I called)</h3>')
        h.append(table(["Decision", "Call", "After 4h", "After 24h", "Result", ""], rows, ""))
    h.append('<h3>Lessons and what changed because of them</h3>')
    if rv["lessons"]:
        for l in reversed(rv["lessons"]):
            ev = f' · evidence: trades {", ".join("#" + str(i) for i in l["trades"])}' if l.get("trades") else ""
            h.append(f'<div class="dec"><div class="n l">L{l["n"]}</div><div><div class="t">{escape(l["title"])} '
                     f'<span class="tag">{l["kind"]}</span></div>'
                     f'<div class="muted small">{loc(l["t"])}{ev}</div><p>{escape(l["text"])}</p></div></div>')
    else:
        h.append('<p class="muted small">No lessons yet. The first review comes at the first check-in after a trade closes.</p>')
    h.append('</div>')
    return "".join(h)


def render(state: dict, bars: dict, mids: dict, now: pd.Timestamp, live: bool = True) -> str:
    eq, um = fx.equity(state, mids), fx.used_margin(state)
    notional = sum(p["notional_usd"] for p in state["positions"])
    open_pnl = eq - state["balance"]
    change = eq / fx.START_BALANCE - 1
    market_live = min(now - df.index[-1] for df in bars.values()) < fx.STALE_AFTER
    left = (fx.WINDOW_CLOSE - now).total_seconds() / 3600
    if state["finished"]:
        phase = "Experiment finished"
    elif now < fx.WINDOW_OPEN:
        phase = f"Starts when the market opens, {loc(fx.WINDOW_OPEN)}"
    else:
        phase = f"{'Market live' if market_live else 'Market closed or data delayed'} · {max(left, 0):.0f}h left"
    tiles = [
        ("hero", "Account value", money(eq), f'<span class="{cls(change)}">{change * 100:+.1f}%</span> '
         f'on the ${fx.START_BALANCE:.0f} start ({eq / fx.START_BALANCE:.2f}x)'),
        ("", "Open trades P&L", f'<span class="{cls(open_pnl)}">{money(open_pnl, True)}</span>',
         f"{len(state['positions'])} open, {len(state['orders'])} pending"),
        ("", "Leverage in use", f"{notional / eq if eq > 0 else 0:.1f}x", f"limit {fx.MAX_LEVERAGE:.0f}x"),
        ("", "Margin level", f"{eq / um * 100:.0f}%" if um else "none",
         f"liquidated at {fx.STOP_OUT_LEVEL * 100:.0f}%" if um else "no margin in use"),
        ("", "Closed trades", f"{len(state['closed'])}",
         f"{sum(1 for t in state['closed'] if t['pnl'] > 0)} winners, "
         f"{money(sum(t['pnl'] for t in state['closed']), True)} realized"),
    ]
    h = ['<div class="fx">',
         f'<div class="head"><div><h1>Stocks week: ${fx.START_BALANCE:.0f} paper account</h1>'
         f'<div class="muted small">{phase} · updated {loc(now)} ({tz_label()}) · fake money</div></div></div>',
         '<div class="tiles">']
    for kind, k, v, s in tiles:
        h.append(f'<div class="tile {kind}"><div class="k">{k}</div><div class="v">{v}</div><div class="s">{s}</div></div>')
    h.append('</div>')
    h.append(f'<div class="card"><h2>Account value over time</h2>{equity_chart(state)}</div>')

    h.append('<input type="radio" name="tf" id="tf1" checked><input type="radio" name="tf" id="tf2">'
             f'<div class="seg"><label for="tf1">{VIEWS[0][3]}</label><label for="tf2">{VIEWS[1][3]}</label></div>'
             '<div class="body">')
    key = "".join([
        '<span>▯ hollow candle = price rose</span><span>▮ filled = fell</span>',
        key_item("entry", "var(--ink)"), key_item("stop loss", "var(--down)", "6 4"),
        key_item("target", "var(--up)", "6 4"), key_item("pending order", "var(--c1)", "2 3"),
        key_item("my level or zone", "var(--c3)"), key_item("trend line", "var(--c2)"),
        key_item("news event", "var(--ink2)", "3 3", vertical=True),
        '<span>▲▼ trade entry, ● exit</span><span>① decision, explained below the chart</span>'])
    for pair in pairs_to_show(state):
        if pair not in bars:
            continue
        df = bars[pair]
        last = float(df["Close"].iloc[-1])
        day = df[df.index < df.index[-1].normalize()]["Close"]      # bars before today = the previous close
        chg = (last / float(day.iloc[-1]) - 1) * 100 if len(day) else 0.0
        h.append(f'<div class="card"><div class="head"><h2>{pair}</h2>'
                 f'<div class="small"><b>{fx.fmt(pair, last)}</b> <span class="{cls(chg)}">{chg:+.2f}%</span> '
                 f'<span class="muted">since the previous close · times in {tz_label()}</span></div></div>')
        for view, rule, n, _ in VIEWS:
            h.append(price_chart(pair, df, state, mids, rule, n, view))
        h.append(f'<div class="key">{key}</div>')
        mine = [d for d in state["decisions"] if d.get("pair") in (pair, None)][-3:]
        for d in reversed(mine):
            h.append(decision_html(d))
        h.append('</div>')

    pos_rows = []
    for p in state["positions"]:
        px = fx.exit_price(p, mids[p["pair"]])
        pnl = fx.pnl_usd(p, px, mids)
        stop = fx.fmt(p["pair"], p["sl"]) + (f" (trails {p['trail']:g}%)" if p.get("trail") else "")
        pos_rows.append([f"#{p['id']}", p["pair"], p["side"], f"{p['units']:,}", f"${p['notional_usd']:,.0f}",
                         fx.fmt(p["pair"], p["entry"]), fx.fmt(p["pair"], px), stop, fx.fmt(p["pair"], p["tp"]),
                         f'<span class="{cls(pnl)}">{money(pnl, True)}</span>', escape(p["note"])])
    ord_rows = [[f"#{o['id']}", o["pair"], f"{'buy' if o['side'] == 'long' else 'sell'} {o['kind']}"
                 + (f" (asleep until {loc(o['active_from'])})" if o.get("active_from") and not o.get("armed") else ""),
                 fx.fmt(o["pair"], o["price"]),
                 f"{o['units']:,} units" if o.get("units") else f"{o['lev']:g}x equity",
                 fx.fmt(o["pair"], o["sl"]), fx.fmt(o["pair"], o["tp"]),
                 loc(o["expire"]) if o.get("expire") else "-", escape(o["note"])] for o in state["orders"]]
    done_rows = [[f"#{t['id']}", t["pair"], t["side"], f"{t['units']:,}", fx.fmt(t["pair"], t["entry"]),
                  fx.fmt(t["pair"], t["exit"]), f'<span class="{cls(t["pnl"])}">{money(t["pnl"], True)}</span>',
                  t["reason"], loc(t["opened_at"], "%a %H:%M"), loc(t["closed_at"], "%a %H:%M"), escape(t["note"])]
                 for t in reversed(state["closed"])]
    h.append('<div class="card"><h2>Trades</h2><h3>Open positions</h3>')
    h.append(table(["", "Pair", "Side", "Units", "Size", "Entry", "Now", "Stop", "Target", "P&L", "Thesis"],
                   pos_rows, "No open positions."))
    h.append('<h3>Pending orders (the algorithm fills these when price gets there)</h3>')
    h.append(table(["", "Pair", "Type", "Trigger", "Size", "Stop", "Target", "Expires", "Thesis"],
                   ord_rows, "No pending orders."))
    h.append('<h3>Closed trades</h3>')
    h.append(table(["", "Pair", "Side", "Units", "Entry", "Exit", "P&L", "Closed by", "Opened", "Closed", "Thesis"],
                   done_rows, "No closed trades yet."))
    h.append('</div>')

    h.append(review_card(state, bars, mids, now))
    h.append('<div class="card"><h2>Decision log</h2>')
    if state["decisions"]:
        h += [decision_html(d) for d in reversed(state["decisions"])]
    else:
        h.append('<p class="muted small">No decisions yet. The first one is due just after the US open on Wednesday.</p>')
    h.append('</div>')
    feed = "".join(f'<li><span class="muted">{loc(e["t"], "%a %H:%M")}</span> {escape(e["text"])}</li>'
                   for e in reversed(state["log"][-40:]))
    h.append(f'<div class="card"><h2>Activity</h2>'
             f'{f"<ul class=feed>{feed}</ul>" if feed else "<p class=muted>Nothing has happened yet.</p>"}</div>')
    h.append('</div></div><div id="fxtip"></div>')

    refresh = '<meta http-equiv="refresh" content="60"><style>html{background:var(--fb-page)}body{margin:16px}</style>' if live else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>Stocks week</title>'
            f'{refresh}<style>{CSS}</style></head><body>{"".join(h)}<script>{JS}</script></body></html>')
