"""Forex week page: the experiment's machine uploads rendered HTML and the
dashboard frames it at /forex. The upload is the only write endpoint on a
public site, so these tests pin who may write, what is accepted, and that the
stored page can only ever be served sandboxed."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import forex_page
from src.forex_page import ForexPage, for_site, make_forex_api

TOKEN = "test-upload-token"
PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Forex week</title>'
        '<meta http-equiv="refresh" content="60"><style>body{margin:16px}</style></head>'
        '<body><div class="fx"><h1>Forex week: $100 paper account</h1>€</div></body></html>')


def _client(tmp_path, token=TOKEN):
    app = FastAPI()
    app.include_router(make_forex_api(ForexPage(tmp_path / "forex" / "page.html", token)), prefix="/api/forex")
    return TestClient(app)


def _put(client, body=PAGE, token=TOKEN):
    return client.put("/api/forex/page", content=body.encode("utf-8") if isinstance(body, str) else body,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "text/html; charset=utf-8"})


def test_upload_then_page_and_status(tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/forex/status").json() == {
        "available": False, "accepting_uploads": True, "updated_at": None,
        "age_seconds": None, "stale": None, "bytes": 0}
    assert client.get("/api/forex/page").status_code == 404

    response = _put(client)
    assert response.status_code == 200          # the publisher treats anything else as a failure
    assert response.json()["ok"] is True

    status = client.get("/api/forex/status").json()
    assert status["available"] is True and status["stale"] is False
    assert status["bytes"] == len(PAGE.encode("utf-8"))
    assert status["updated_at"].endswith("+00:00")

    shown = client.get("/api/forex/page")
    assert shown.status_code == 200
    assert "Forex week: $100 paper account" in shown.text and "€" in shown.text
    # Stored exactly as sent; restyling happens when it is served.
    assert (tmp_path / "forex" / "page.html").read_text(encoding="utf-8") == PAGE


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer wrong", "Basic " + TOKEN, TOKEN,
                                    "Bearer " + TOKEN + "x", "Bearer " + TOKEN[:-1]])
def test_upload_needs_the_exact_token(tmp_path, header):
    client = _client(tmp_path)
    response = client.put("/api/forex/page", content=PAGE.encode(),
                          headers={"Authorization": header} if header is not None else {})
    assert response.status_code == 401
    assert client.get("/api/forex/status").json()["available"] is False


@pytest.mark.parametrize("header", [None, "Bearer ", "Bearer anything"])
def test_uploads_are_off_without_a_configured_token(tmp_path, header):
    """An unset token must never be matched by an empty or missing one."""
    client = _client(tmp_path, token="")
    response = client.put("/api/forex/page", content=PAGE.encode(),
                          headers={"Authorization": header} if header is not None else {})
    assert response.status_code == 503
    status = client.get("/api/forex/status").json()
    assert status["available"] is False and status["accepting_uploads"] is False


def test_rejects_oversized_and_non_html_uploads(tmp_path, monkeypatch):
    client = _client(tmp_path)
    assert _put(client).status_code == 200
    monkeypatch.setattr(forex_page, "MAX_PAGE_BYTES", 64)
    assert _put(client, PAGE + " " * 100).status_code == 413
    monkeypatch.undo()
    assert _put(client, '{"not": "a page"}').status_code == 400
    assert _put(client, b"<!doctype html>\xff\xfe").status_code == 400
    # A refused upload leaves the last good page in place.
    assert "Forex week: $100 paper account" in client.get("/api/forex/page").text


def test_page_is_only_ever_served_sandboxed(tmp_path):
    client = _client(tmp_path)
    _put(client, PAGE.replace("€", "<script>document.title='uploaded'</script>"))
    shown = client.get("/api/forex/page")
    policy = shown.headers["content-security-policy"]
    # `sandbox` without allow-same-origin gives the page an origin of its own,
    # even when someone opens the API address directly instead of /forex.
    assert policy.startswith("sandbox allow-scripts;")
    assert "allow-same-origin" not in policy and "allow-top-navigation" not in policy
    assert "default-src 'none'" in policy and "frame-ancestors 'self'" in policy
    assert shown.headers["cache-control"] == "no-store"
    assert shown.headers["x-content-type-options"] == "nosniff"


def test_for_site_restyles_without_touching_the_content():
    out = for_site(PAGE)
    assert "http-equiv" not in out                       # the site reloads the frame itself
    assert out.index("--foreground") < out.index("</head>")   # theme lands in the head, after the page's own styles
    assert out.index("body{margin:16px}") < out.index("--foreground")
    assert out.index("forex-page") < out.index("</body>")     # height reporter runs inside the body
    assert '<div class="fx"><h1>Forex week: $100 paper account</h1>€</div>' in out
    # A page without head or body tags still gets both additions.
    bare = for_site("<!doctype html><p>hi")
    assert "--foreground" in bare and "forex-page" in bare and "<p>hi" in bare


def test_status_reports_a_stale_page(tmp_path, monkeypatch):
    client = _client(tmp_path)
    _put(client)
    monkeypatch.setattr(forex_page, "STALE_AFTER_SECONDS", -1)
    assert client.get("/api/forex/status").json()["stale"] is True
