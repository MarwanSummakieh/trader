"""Upload the live forex dashboard to the trader website so it can be followed from anywhere.

The website runs on the NAS and cannot see this PC's files, so this PC sends
the rendered page to it (`PUT /api/forex/page`, shown at /forex). It runs after
every tick as the second action of the ForexWeekBot scheduled task.

Silent by design: it does nothing when no token is set or the page has not
changed, and failures go to publish.log. Run it by hand with --verbose to see
what happens, and --force to upload even if nothing changed.

The token is the same value as FOREX_PUBLISH_TOKEN in the website's .env. It is
read from %USERPROFILE%\\.fx_week_publish_token, outside the repository.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE / "dashboard.html"
MARKER = HERE / ".published"
LOG = HERE / "publish.log"
URL = os.environ.get("FX_PUBLISH_URL", "https://trader.marwansummakieh.me/api/forex/page")
TOKEN_PATH = Path(os.environ.get("FX_PUBLISH_TOKEN_FILE") or Path.home() / ".fx_week_publish_token")


def for_website(html: str) -> str:
    """The website is dark-only, so use the page's dark colours whatever the visitor's system theme is."""
    return html.replace("@media (prefers-color-scheme:dark){:root{", "@media all{:root{", 1)


def log(line: str) -> None:
    old = LOG.read_text(encoding="utf-8").splitlines()[-200:] if LOG.exists() else []
    LOG.write_text("\n".join(old + [f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC {line}"]) + "\n",
                   encoding="utf-8")


def publish(force: bool = False) -> str:
    if not TOKEN_PATH.exists() or not PAGE.exists():
        return "skipped: no token file" if PAGE.exists() else "skipped: no dashboard yet"
    mtime = PAGE.stat().st_mtime
    try:
        last = json.loads(MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    if not force and last.get("mtime") == mtime:
        return "skipped: page unchanged"
    import requests

    body = for_website(PAGE.read_text(encoding="utf-8")).encode("utf-8")
    try:
        r = requests.put(URL, data=body, timeout=20, headers={
            "Authorization": "Bearer " + TOKEN_PATH.read_text(encoding="utf-8").strip(),
            "Content-Type": "text/html; charset=utf-8", "User-Agent": "fx-week-publisher"})
    except requests.RequestException as err:
        log(f"upload failed: {type(err).__name__}")
        return f"failed: {type(err).__name__}"
    if r.status_code != 200:
        if last.get("error") != r.status_code:      # log a standing problem once, not every minute
            log(f"upload rejected: HTTP {r.status_code} {r.text[:160]!r}")
        MARKER.write_text(json.dumps({"mtime": None, "error": r.status_code}), encoding="utf-8")
        return f"rejected: HTTP {r.status_code}"
    MARKER.write_text(json.dumps({"mtime": mtime, "at": time.time()}), encoding="utf-8")
    return f"published {len(body):,} bytes"


def main(argv: list) -> int:
    if sys.stdout is None or sys.stderr is None:   # pythonw has no console
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        result = publish(force="--force" in argv)
    except Exception as err:   # never let the scheduled task die noisily
        log(f"error: {type(err).__name__}: {err}")
        result = f"error: {err}"
    if "--verbose" in argv:
        print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
