"""Forex week page: another machine uploads a rendered dashboard and this site
serves it. The upload endpoint is public-facing, so these tests pin down who
may write, what may be written, and that the stored page is served sandboxed."""

import importlib
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
from src import forex_page

PAGE = "<!doctype html><html><head><title>fx</title></head><body>equity $123.45</body></html>"
AUTH = {"Authorization": "Bearer s3cret"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FOREX_PAGE_DIR", str(tmp_path / "forex"))
    monkeypatch.setenv("FOREX_PUBLISH_TOKEN", "s3cret")
    app = FastAPI()
    app.include_router(forex_page.router)
    with TestClient(app) as c:
        yield c


def test_nothing_published_yet_shows_placeholder(client):
    assert client.get("/api/forex/status").json()["published"] is False
    r = client.get("/forex/page")
    assert r.status_code == 200 and "Nothing has been published" in r.text


def test_upload_then_page_is_served_sandboxed(client):
    r = client.put("/api/forex/page", content=PAGE.encode(), headers=AUTH)
    assert r.status_code == 200 and r.json()["published"] is True and r.json()["stale"] is False
    page = client.get("/forex/page")
    assert page.text == PAGE
    csp = page.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts;") and "default-src 'none'" in csp
    assert page.headers["cache-control"] == "no-store"
    status = client.get("/api/forex/status").json()
    assert status["bytes"] == len(PAGE) and status["publishing_enabled"] is True


def test_upload_needs_the_right_token(client):
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic s3cret"}):
        assert client.put("/api/forex/page", content=PAGE.encode(), headers=headers).status_code == 401
    assert client.get("/api/forex/status").json()["published"] is False


def test_upload_is_off_when_no_token_is_configured(client, monkeypatch):
    monkeypatch.delenv("FOREX_PUBLISH_TOKEN")
    # an empty bearer value must not match an unset token
    for headers in (AUTH, {"Authorization": "Bearer "}):
        assert client.put("/api/forex/page", content=PAGE.encode(), headers=headers).status_code == 503
    assert client.get("/api/forex/status").json()["publishing_enabled"] is False


def test_upload_rejects_non_html_and_oversized_pages(client, monkeypatch):
    assert client.put("/api/forex/page", content=b'{"not": "html"}', headers=AUTH).status_code == 400
    assert client.put("/api/forex/page", content=b"\xff\xfe\x00bad", headers=AUTH).status_code == 400
    monkeypatch.setattr(forex_page, "MAX_PAGE_BYTES", 50)
    assert client.put("/api/forex/page", content=PAGE.encode(), headers=AUTH).status_code == 413
    assert client.get("/api/forex/status").json()["published"] is False


def test_old_upload_is_reported_stale(client, monkeypatch):
    client.put("/api/forex/page", content=PAGE.encode(), headers=AUTH)
    monkeypatch.setattr(forex_page, "STALE_AFTER_SECONDS", -1)
    assert client.get("/api/forex/status").json()["stale"] is True


def test_shell_frames_the_page_in_a_sandbox(client):
    r = client.get("/forex")
    assert r.status_code == 200
    assert '<iframe src="/forex/page" sandbox="allow-scripts"' in r.text


def test_server_serves_forex_routes_before_the_static_mount(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "stocks.db"))
    monkeypatch.setenv("CRYPTO_DB_PATH", str(tmp_path / "crypto.db"))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.delenv("FOREX_PAGE_DIR", raising=False)
    monkeypatch.delenv("FOREX_PUBLISH_TOKEN", raising=False)
    importlib.reload(config)
    sys.modules.pop("server", None)
    server = importlib.import_module("server")
    try:
        with TestClient(server.app) as c:
            assert "Forex week" in c.get("/forex").text
            assert c.get("/api/forex/status").json() == {
                "published": False, "published_at": None, "age_seconds": None, "stale": None,
                "bytes": 0, "publishing_enabled": False}
            assert 'href="/forex"' in c.get("/").text
        # with no FOREX_PAGE_DIR the page lives next to the ledger
        assert forex_page._page_path() == str(tmp_path / "forex" / "dashboard.html")
    finally:
        sys.modules.pop("server", None)
        monkeypatch.undo()
        importlib.reload(config)
