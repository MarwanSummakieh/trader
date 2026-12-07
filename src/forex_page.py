"""Forex week page: a dashboard published to this site from another machine.

The forex paper-trading experiment does not run in this stack. The machine that
runs it uploads its rendered, self-contained dashboard page here, so it can be
followed from the same site as the stock and crypto bots:

    GET  /forex             site header plus the uploaded page in a sandboxed frame
    GET  /forex/page        the uploaded page itself
    GET  /api/forex/status  when the page was last uploaded
    PUT  /api/forex/page    upload it (Authorization: Bearer $FOREX_PUBLISH_TOKEN)

Uploading is off unless FOREX_PUBLISH_TOKEN is set in the environment. The page
is stored next to the ledgers (FOREX_PAGE_DIR, default "<folder of DB_PATH>/forex")
so it survives a container restart.

The uploaded page is untrusted content: it is framed with `sandbox` and served
with a Content-Security-Policy that gives it no network access, so it cannot
read or call anything on this site even if the token leaks.
"""
from __future__ import annotations

import hmac
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

import config

MAX_PAGE_BYTES = 2_000_000
STALE_AFTER_SECONDS = 600   # the uploader runs every minute; ten quiet minutes means it has stopped
PAGE_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; "
                               "script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}

router = APIRouter()


def _page_path() -> str:
    folder = os.environ.get("FOREX_PAGE_DIR") or os.path.join(
        os.path.dirname(os.path.abspath(config.DB_PATH)), "forex")
    return os.path.join(folder, "dashboard.html")


def _token() -> str:
    return os.environ.get("FOREX_PUBLISH_TOKEN", "").strip()


def _status() -> dict:
    path = _page_path()
    out = {"published": False, "published_at": None, "age_seconds": None, "stale": None,
           "bytes": 0, "publishing_enabled": bool(_token())}
    if os.path.isfile(path):
        st = os.stat(path)
        age = max(time.time() - st.st_mtime, 0.0)
        out.update(published=True, bytes=st.st_size, age_seconds=round(age),
                   stale=age > STALE_AFTER_SECONDS,
                   published_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"))
    return out


@router.get("/api/forex/status")
def forex_status():
    return _status()


@router.put("/api/forex/page")
async def publish_forex_page(request: Request):
    token = _token()
    if not token:
        raise HTTPException(503, "publishing is not configured (FOREX_PUBLISH_TOKEN is not set)")
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
        raise HTTPException(401, "bad or missing token")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_PAGE_BYTES:
        raise HTTPException(413, "page too large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_PAGE_BYTES:
            raise HTTPException(413, "page too large")
    try:
        text = bytes(body).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "page must be UTF-8 HTML") from None
    if not text.lstrip().lower().startswith("<!doctype html"):
        raise HTTPException(400, "page must be an HTML document")
    path = _page_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(bytes(body))
    os.replace(tmp, path)
    return _status()


@router.get("/forex/page")
def forex_page():
    path = _page_path()
    if not os.path.isfile(path):
        return HTMLResponse(_EMPTY, headers=PAGE_HEADERS)
    with open(path, "rb") as f:
        return Response(f.read(), media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)


@router.get("/forex")
def forex_shell():
    return HTMLResponse(_SHELL, headers={"Cache-Control": "no-store"})


_EMPTY = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="60">
<style>body{margin:0;padding:3rem 1.5rem;background:#0a0a0c;color:rgba(236,238,232,.64);
font:15px/1.5 system-ui,sans-serif;text-align:center}</style></head>
<body>Nothing has been published here yet. The page appears once the machine running the
forex experiment uploads it.</body></html>"""

_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#0a0a0c" />
  <title>Forex week · Trader</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500&family=Space+Grotesk:wght@600;700&display=swap" rel="stylesheet" />
  <style>
    *, *::before, *::after { margin: 0; padding: 0; box-sizing: border-box; }
    html, body { height: 100%; }
    body { background: #0a0a0c; color: #eceee8; font-family: 'Geist', system-ui, -apple-system, sans-serif;
           display: flex; flex-direction: column; }
    a { color: inherit; text-decoration: none; }
    header { border-bottom: 1px solid rgba(255,255,255,.08); flex: none; }
    .hrow { max-width: 80rem; margin: 0 auto; padding: .6rem 2rem; min-height: 3.6rem; display: flex;
            align-items: center; gap: 1rem; flex-wrap: wrap; }
    .brand { display: inline-flex; align-items: center; gap: .75rem; }
    .brand-mark { color: #50e380; font-size: 1.2rem; }
    .brand-name { font-family: 'Space Grotesk', system-ui, sans-serif; font-weight: 700; letter-spacing: -.02em; }
    .nav { display: flex; align-items: center; gap: .25rem; }
    .nav a { padding: .45rem .85rem; border-radius: .6rem; font-size: .875rem; font-weight: 500;
             color: rgba(236,238,232,.64); }
    .nav a:hover { background: rgba(255,255,255,.04); color: #eceee8; }
    .nav a.active { background: rgba(255,255,255,.07); color: #eceee8; }
    #fresh { margin-left: auto; font-family: 'Geist Mono', ui-monospace, monospace; font-size: .75rem;
             color: rgba(236,238,232,.64); display: inline-flex; align-items: center; gap: .5rem; }
    #fresh::before { content: ""; width: .5rem; height: .5rem; border-radius: 50%; background: rgba(236,238,232,.4); }
    #fresh.live::before { background: #50e380; }
    #fresh.stale { color: #ffb27a; }
    #fresh.stale::before { background: #ffb27a; }
    iframe { flex: 1; width: 100%; border: 0; display: block; background: #0a0a0c; }
    @media (max-width: 40rem) { .hrow { padding: .6rem 1.25rem; } .brand-name { display: none; } }
  </style>
</head>
<body>
<header>
  <div class="hrow">
    <a class="brand" href="/"><span class="brand-mark">◈</span><span class="brand-name">Trader</span></a>
    <nav class="nav" aria-label="Instance">
      <a href="/">Stocks</a>
      <a href="/crypto">Crypto</a>
      <a href="/forex" class="active" aria-current="page">Forex week</a>
    </nav>
    <span id="fresh" role="status">checking…</span>
  </div>
</header>
<iframe src="/forex/page" sandbox="allow-scripts" title="Forex week paper-trading dashboard"></iframe>
<script>
(() => {
  const el = document.getElementById('fresh');
  const ago = s => s < 90 ? 'just now' : s < 5400 ? Math.round(s / 60) + ' min ago' : Math.round(s / 3600) + ' h ago';
  async function check() {
    try {
      const s = await (await fetch('/api/forex/status', { cache: 'no-store' })).json();
      if (!s.published) { el.className = ''; el.textContent = 'not published yet'; return; }
      el.className = s.stale ? 'stale' : 'live';
      el.textContent = s.stale
        ? 'last update ' + ago(s.age_seconds) + ' · the machine running it may be asleep'
        : 'updated ' + ago(s.age_seconds);
    } catch (e) { el.className = 'stale'; el.textContent = 'status unavailable'; }
  }
  check();
  setInterval(check, 30000);
})();
</script>
</body>
</html>
"""
