"""Forex week on the dashboard.

The paper forex experiment (experiments/forex_week) runs on another machine,
which uploads its rendered page here after every tick:

    PUT /api/forex/page     store the page (Bearer FOREX_PUBLISH_TOKEN)
    GET /api/forex/status   whether a page exists and how old it is
    GET /api/forex/page     the page, restyled for the site, for the /forex frame

The upload is HTML with inline scripts, so it is never served as part of the
site itself: it goes out with a sandboxing policy and the site shows it in a
sandboxed frame. Whoever holds the token can change what /forex displays and
nothing else.
"""
from __future__ import annotations

import hmac
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

MAX_PAGE_BYTES = 2_000_000   # the page is about 120 KB; charts add little
# The publisher uploads when the page changes: every minute while the account
# holds a position or order, every five minutes while it is idle.
STALE_AFTER_SECONDS = 600

# The page reads these variables when its host defines them (fx_chart.py), so
# it takes the site's look without the experiment's code changing. Values
# mirror the tokens in static/index.html.
THEME = """<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&display=swap">
<style>
:root{color-scheme:dark;--foreground:#ededf0;--muted-foreground:#9a9ba6;--card:#15161b;--popover:#1c1d24;
--border:rgba(255,255,255,.09);--success:#3ecf8e;--destructive:#f2617a;--radius:14px;
--font-sans:'Geist',system-ui,-apple-system,'Segoe UI',sans-serif;
--fb-page:#0c0d10;--fb-grid:#23252d;--fb-axis:#3a3c47;--fb-c1:#6ea8fe;--fb-c2:#f0a35e;--fb-c3:#a78bfa}
html{background:#0c0d10}body{margin:0!important}.fx{max-width:none!important}
.fx h1{font-size:22px;font-weight:600;letter-spacing:-.02em}.fx h2{font-weight:600}
.fx .tile .v{font-weight:600;letter-spacing:-.02em}
</style>"""

# The frame cannot be measured from outside, so it reports its own height.
RESIZE = """<script>(()=>{const el=document.documentElement,post=()=>parent.postMessage(
{source:'forex-page',height:Math.ceil(el.getBoundingClientRect().height)},'*');
new ResizeObserver(post).observe(el);addEventListener('load',post);post()})();</script>"""

FRAME_POLICY = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
                "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")

_REFRESH = re.compile(r"<meta\s+http-equiv=[\"']?refresh[\"']?[^>]*>", re.IGNORECASE)


def for_site(html: str) -> str:
    """Restyle an uploaded page for the /forex frame. The site reloads the
    frame when a new upload arrives, so the page's own timer is removed."""
    html = _REFRESH.sub("", html)
    head = html.lower().find("</head>")
    html = html[:head] + THEME + html[head:] if head >= 0 else THEME + html
    body = html.lower().rfind("</body>")
    return html[:body] + RESIZE + html[body:] if body >= 0 else html + RESIZE


class ForexPage:
    """The last uploaded page, kept beside the ledgers so it survives restarts."""

    def __init__(self, path: str | os.PathLike, token: str = ""):
        self.path = Path(path)
        self.token = token.strip()

    def authorized(self, header: str | None) -> bool:
        scheme, _, given = (header or "").partition(" ")
        return (bool(self.token) and scheme.lower() == "bearer"
                and hmac.compare_digest(given.strip().encode(), self.token.encode()))

    def save(self, body: bytes) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(body)
            os.replace(temp, self.path)   # a reader never sees half a page
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
        return self.status()

    def read(self) -> str | None:
        try:
            return self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def status(self) -> dict:
        try:
            stat = self.path.stat()
        except OSError:
            return {"available": False, "accepting_uploads": bool(self.token), "updated_at": None,
                    "age_seconds": None, "stale": None, "bytes": 0}
        updated = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        age = max(0, int((datetime.now(timezone.utc) - updated).total_seconds()))
        return {"available": True, "accepting_uploads": bool(self.token),
                "updated_at": updated.isoformat(timespec="seconds"), "age_seconds": age,
                "stale": age > STALE_AFTER_SECONDS, "bytes": stat.st_size}


def make_forex_api(page: ForexPage) -> APIRouter:
    router = APIRouter()

    @router.put("/page")
    async def upload(request: Request):
        if not page.token:
            raise HTTPException(503, "Forex uploads are off: FOREX_PUBLISH_TOKEN is not set on the server")
        if not page.authorized(request.headers.get("authorization")):
            raise HTTPException(401, "Invalid upload token", headers={"WWW-Authenticate": "Bearer"})
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_PAGE_BYTES:
            raise HTTPException(413, f"Page is larger than {MAX_PAGE_BYTES:,} bytes")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_PAGE_BYTES:
                raise HTTPException(413, f"Page is larger than {MAX_PAGE_BYTES:,} bytes")
        try:
            text = bytes(body).decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(400, "Page must be UTF-8 text") from None
        if not text.lstrip().lower().startswith(("<!doctype html", "<html")):
            raise HTTPException(400, "Page must be an HTML document")
        return {"ok": True, **page.save(bytes(body))}

    @router.get("/status")
    def status():
        return page.status()

    @router.get("/page")
    def show():
        html = page.read()
        if html is None:
            raise HTTPException(404, "No forex page has been uploaded yet")
        return HTMLResponse(for_site(html), headers={
            "Content-Security-Policy": FRAME_POLICY, "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})

    return router
