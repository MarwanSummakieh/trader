"""Social pulse: Reddit and StockTwits attention, filtered and compared with its own history."""
from datetime import datetime, timedelta, timezone
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.market_monitor import MarketMonitor
from src.rotation_dashboard import RotationDashboard, make_rotation_api
import src.social_pulse as social
from src.social_pulse import SocialPulse, fingerprint, mentioned, tone
from tests.test_tactical_sleeve import parts, settle, tactical_runtime  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
OLD, YOUNG = NOW.timestamp() - 400 * 86400, NOW.timestamp() - 3 * 86400


class Response:
    def __init__(self, payload=None, status=200):
        self.status_code, self._payload = status, payload
        self.content = json.dumps(payload).encode()

    def json(self):
        if self._payload is None:
            raise ValueError("no body")
        return self._payload


class Web:
    """Stands in for Reddit and StockTwits; records every request."""

    def __init__(self, *, posts=None, users=None, streams=None, token_status=200):
        self.posts, self.users, self.streams = posts or {}, users or {}, streams or {}
        self.token_status, self.calls, self.logins = token_status, [], []

    def post(self, url, **kwargs):
        self.logins.append(kwargs)
        return Response({"access_token": "token-1", "expires_in": 3600}, self.token_status)

    def get(self, url, **kwargs):
        self.calls.append(url)
        assert kwargs["allow_redirects"] is False and kwargs["timeout"]
        if "/user/" in url:
            assert kwargs["headers"]["Authorization"] == "bearer token-1"
            user = self.users.get(url.split("/user/")[1].split("/")[0])
            if isinstance(user, int):
                return Response({}, user)
            return Response({"data": user}) if user else Response({}, 404)
        if "/r/" in url:
            rows = self.posts.get(url.split("/r/")[1].split("/")[0])
            if rows is None:
                return Response({}, 403)
            return Response({"data": {"children": [{"data": row} for row in rows]}})
        stream = self.streams.get(url.rsplit("/", 1)[1].removesuffix(".json"))
        if isinstance(stream, int):
            return Response({}, stream)
        return Response({"messages": stream}) if stream is not None else Response({}, 404)


def submission(identity, author, title, *, age_hours=1.0, body="", **extra):
    return {"id": identity, "author": author, "title": title, "selftext": body,
            "created_utc": (NOW - timedelta(hours=age_hours)).timestamp(), **extra}


def account(created=OLD, karma=500):
    return {"created_utc": created, "total_karma": karma}


def twit(identity, user, body, *, minutes_ago, sentiment=None, joined="2020-01-01"):
    return {"id": identity, "body": body, "created_at": (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z"),
            "entities": {"sentiment": {"basic": sentiment} if sentiment else None},
            "user": {"id": user, "join_date": joined}}


def pulse(tmp_path, web, **kwargs):
    kwargs.setdefault("reddit_id", "id")
    kwargs.setdefault("reddit_secret", "secret")
    kwargs.setdefault("subreddits", ("wallstreetbets",))
    kwargs.setdefault("funds", ("SPY",))
    return SocialPulse(tmp_path / "social", session=web, **kwargs)


# --- text rules --------------------------------------------------------------

def test_tickers_need_a_cashtag_unless_they_are_in_the_liquid_universe():
    assert mentioned("Bought $GME and SPY calls, TSLA next. COIN flip?") == ["GME", "SPY", "TSLA"]
    assert mentioned("I love COIN but $COIN is the ticker") == ["COIN"]
    assert mentioned("THIS IS THE BIGGEST SQUEEZE EVER NVDA AMD WILL FLY") == []  # all caps: nothing is trusted
    assert mentioned("I paid $500 USD, the CEO said YOLO") == []
    assert mentioned(" ".join(f"${chr(65 + i)}AB" for i in range(9))) == []  # a watchlist is not a view


def test_tone_and_fingerprint_are_simple_and_deterministic():
    assert tone("buying calls, this will moon") == 1 and tone("SPY puts, market will crash") == -1
    assert tone("what is an ETF?") == 0
    assert fingerprint("Join now!! SPY to 800, see https://a.example/x") == fingerprint("join now spy to 800 see https://b.example/y")
    assert fingerprint("$SPY puts") == ""  # too short to call a repeat


# --- reddit ------------------------------------------------------------------

def test_reddit_counts_people_not_posts_and_filters_noise(tmp_path):
    web = Web(posts={"wallstreetbets": [
        submission("a1", "alice", "NVDA calls before earnings, buying more"),
        submission("a2", "alice", "Still bullish on NVDA, bought again today"),
        submission("b1", "bob", "NVDA puts, this bubble will crash soon"),
        submission("c1", "newbie", "NVDA is going to moon, buy buy buy now"),
        submission("d1", "dora", "Free signals for $ZZZZ, join our group on telegram"),
        submission("e1", "erin", "NVDA calls before earnings, buying more"),   # copies alice word for word
        submission("f1", "[deleted]", "NVDA thoughts on the quarter ahead"),
        submission("g1", "mod", "Daily NVDA thread for everyone", stickied=True),
        submission("h1", "gone", "NVDA from a banned account, buy it now"),
        submission("i1", "old", "NVDA post from last week, long ago", age_hours=100)]},
        users={"alice": account(), "bob": account(), "newbie": account(created=YOUNG), "dora": account(),
               "erin": account()})
    reading = pulse(tmp_path, web).read(NOW)
    assert reading["sources"][0] == {"source": "Reddit", "available": True, "error": None}
    assert reading["reddit"]["posts"] == 7 and reading["reddit"]["kept"] == 3
    assert (reading["reddit"]["new_accounts"], reading["reddit"]["promotion"], reading["reddit"]["repeats"]) == (2, 1, 1)
    nvda = next(row for row in reading["tickers"] if row["symbol"] == "NVDA")
    assert (nvda["authors"], nvda["posts"], nvda["bullish"], nvda["bearish"], nvda["filtered"]) == (2, 3, 1, 1, 3)
    zzzz = next(row for row in reading["tickers"] if row["symbol"] == "ZZZZ")
    assert zzzz["authors"] == 0 and zzzz["filtered"] == 1 and "outside universe" in zzzz["flags"]
    assert reading["reddit"]["risk_language_pct"] == pytest.approx(200 / 3)
    assert web.logins[0]["auth"] == ("id", "secret") and web.logins[0]["data"] == {"grant_type": "client_credentials"}


def test_no_username_or_post_text_is_written_to_disk(tmp_path):
    web = Web(posts={"wallstreetbets": [submission("a1", "alice_the_trader", "NVDA calls before earnings, buying more")]},
              users={"alice_the_trader": account()})
    pulse(tmp_path, web).read(NOW)
    saved = (tmp_path / "social" / "state.json").read_text(encoding="utf-8")
    assert "alice" not in saved and "earnings" not in saved and "secret" not in saved and "token-1" not in saved
    assert "NVDA" in saved


def test_authors_are_checked_once_and_unchecked_posts_wait_for_the_next_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(social, "AUTHOR_LOOKUPS", 2)
    posts = [submission(f"p{i}", f"user{i}", f"AMD calls number {i}, buying before the print") for i in range(4)]
    web = Web(posts={"wallstreetbets": posts}, users={f"user{i}": account() for i in range(4)})
    reader = pulse(tmp_path, web)
    assert reader.read(NOW)["reddit"]["posts"] == 2
    second = reader.read(NOW + timedelta(minutes=16))
    assert second["reddit"]["posts"] == 4 and second["tickers"][0]["authors"] == 4
    reader.read(NOW + timedelta(minutes=32))
    assert sum("/user/" in url for url in web.calls) == 4 and len(web.logins) == 1  # nobody is looked up twice


def test_reading_is_cached_for_fifteen_minutes_and_survives_a_restart(tmp_path):
    web = Web(posts={"wallstreetbets": [submission("a1", "alice", "TSLA calls for the delivery numbers")]},
              users={"alice": account()}, streams={"SPY": []})
    reader = pulse(tmp_path, web)
    first = reader.read(NOW)
    assert reader.read(NOW + timedelta(minutes=10)) is first
    calls = len(web.calls)
    web.posts["wallstreetbets"] = []  # the post has scrolled out of the listing
    again = pulse(tmp_path, web).read(NOW + timedelta(minutes=20))
    assert again["tickers"][0]["symbol"] == "TSLA" and len(web.calls) > calls


def test_missing_credentials_and_dead_sources_are_reported_not_raised(tmp_path):
    reading = pulse(tmp_path, Web(streams={"SPY": 500}), reddit_id="", reddit_secret="").read(NOW)
    assert not reading["available"] and reading["tickers"] == [] and reading["funds"] == []
    assert reading["sources"][0]["error"] == "Reddit API credentials are not configured"
    assert reading["sources"][1]["error"] == "No fund stream could be read"
    denied = pulse(tmp_path / "b", Web(token_status=401)).read(NOW)
    assert "sign-in failed" in denied["sources"][0]["error"]
    partial = pulse(tmp_path / "c", Web(posts={"stocks": []}), subreddits=("stocks", "private")).read(NOW)
    assert partial["sources"][0] == {"source": "Reddit", "available": True, "error": "Skipped this refresh: private"}


def test_a_slow_source_cannot_hold_the_trading_cycle(tmp_path):
    ticks = iter(range(0, 10_000, 20))  # every look at the clock is twenty seconds later
    web = Web(posts={"wallstreetbets": [], "stocks": []}, streams={"SPY": [], "QQQ": []})
    reading = pulse(tmp_path, web, subreddits=("wallstreetbets", "stocks"), funds=("SPY", "QQQ"),
                    clock=lambda: next(ticks)).read(NOW)
    assert len(web.calls) == 1 and "stocks" in reading["sources"][0]["error"]


# --- stocktwits --------------------------------------------------------------

def stream(count=30, *, span_minutes=60, start_id=1000):
    """Thirty messages spread evenly: 29 intervals over the span."""
    return [twit(start_id + i, 100 + i, f"message number {i} about the index fund today",
                 minutes_ago=span_minutes * (count - 1 - i) / (count - 1),
                 sentiment=("Bullish" if i % 3 == 0 else "Bearish" if i % 3 == 1 else None)) for i in range(count)]


def test_stocktwits_rate_comes_from_how_little_time_the_newest_messages_span(tmp_path):
    reading = pulse(tmp_path, Web(streams={"SPY": stream(span_minutes=60)}), reddit_id="").read(NOW)
    spy = reading["funds"][0]
    assert spy["symbol"] == "SPY" and spy["per_hour"] == pytest.approx(29.0)
    assert (spy["bullish"], spy["bearish"]) == (10, 10) and spy["bullish_pct"] == pytest.approx(50.0)
    assert spy["velocity"] is None and reading["collecting"]  # nothing to compare with yet


def test_stocktwits_filters_new_accounts_promotion_and_repeat_voters(tmp_path):
    messages = stream(10, span_minutes=60)
    messages[0]["user"]["join_date"] = (NOW - timedelta(days=2)).date().isoformat()
    messages[1]["body"] = "Join our group on telegram for free signals every day"
    messages[2]["user"]["id"] = messages[3]["user"]["id"]
    reading = pulse(tmp_path, Web(streams={"SPY": messages}), reddit_id="").read(NOW)
    # 9 an hour raw; 7 of 10 messages kept (whichever of the two repeat-voter messages comes second is dropped).
    assert reading["funds"][0]["per_hour"] == pytest.approx(9 * 7 / 10)


def test_a_quiet_stream_is_not_recounted_every_refresh(tmp_path):
    web = Web(streams={"SPY": stream(30)})
    reader = pulse(tmp_path, web, reddit_id="")
    reader.read(NOW)
    later = reader.read(NOW + timedelta(minutes=16))["funds"][0]
    assert (later["bullish"], later["bearish"]) == (10, 10)  # same thirty messages, same twenty votes
    stale = Web(streams={"SPY": stream(30, span_minutes=60 * 24 * 20)})  # thirty messages over twenty days
    quiet = pulse(tmp_path / "quiet", stale, reddit_id="").read(NOW)["funds"][0]
    assert quiet["per_hour"] == pytest.approx(29 / 480) and quiet["bullish"] + quiet["bearish"] == 1  # only the last day votes


# --- history and spikes ------------------------------------------------------

def logged_day(day, *, nvda=2, spy_rate=10.0, polls=96):
    return json.dumps({"date": day, "reddit_polls": polls, "stocktwits_polls": polls,
                       "reddit": {"NVDA": [nvda, nvda, 1, 0, 0]}, "reddit_totals": {},
                       "stocktwits": {"SPY": [spy_rate, 5, 5]}})


def with_history(tmp_path, days=10, **kwargs):
    folder = tmp_path / "social"
    folder.mkdir(parents=True, exist_ok=True)
    rows = [logged_day((NOW - timedelta(days=offset)).date().isoformat(), **kwargs) for offset in range(days, 0, -1)]
    (folder / "daily.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    state = {**social._fresh_state(), "since": (NOW - timedelta(days=3)).timestamp(),
             "last_poll": (NOW - timedelta(minutes=15)).timestamp(),
             "logged": (NOW - timedelta(days=1)).date().isoformat()}
    (folder / "state.json").write_text(json.dumps(state), encoding="utf-8")


def crowd(symbol, count):
    posts = [submission(f"s{i}", f"fan{i}", f"{symbol} is the trade of the week, idea number {i}") for i in range(count)]
    return posts, {f"fan{i}": account() for i in range(count)}


def test_a_spike_is_attention_far_above_the_logged_baseline(tmp_path):
    with_history(tmp_path, nvda=2, spy_rate=10.0)
    posts, users = crowd("NVDA", 8)
    posts += [submission("x1", "solo", "AMD looks fine to me this quarter, nothing more")]
    web = Web(posts={"wallstreetbets": posts}, users={**users, "solo": account()}, streams={"SPY": stream(span_minutes=30)})
    reading = pulse(tmp_path, web).read(NOW)
    nvda, amd = reading["tickers"][0], reading["tickers"][1]
    assert nvda["symbol"] == "NVDA" and nvda["velocity"] == pytest.approx(4.0) and nvda["flags"] == "spike"
    assert amd["velocity"] == pytest.approx(1.0) and amd["flags"] == ""  # never seen before, but one person is no spike
    assert reading["funds"][0]["velocity"] == pytest.approx(5.8)
    assert reading["alerts"] == ["NVDA: Reddit mentions 4.0x normal", "SPY: StockTwits activity 5.8x normal"]
    assert not reading["collecting"] and reading["baseline_days"] == 10


def test_thin_history_or_a_recent_gap_gives_no_velocity(tmp_path):
    with_history(tmp_path, days=3)
    posts, users = crowd("NVDA", 8)
    reading = pulse(tmp_path, Web(posts={"wallstreetbets": posts}, users=users)).read(NOW)
    assert reading["tickers"][0]["velocity"] is None and reading["alerts"] == []
    with_history(tmp_path / "gap", polls=10)  # logged days the bot was mostly down do not count
    assert pulse(tmp_path / "gap", Web(posts={"wallstreetbets": posts}, users=users)).read(NOW)["baseline_days"] == 0
    with_history(tmp_path / "late")
    late = pulse(tmp_path / "late", Web(posts={"wallstreetbets": posts}, users=users)).read(NOW + timedelta(hours=5))
    assert late["collecting"] and late["tickers"][0]["velocity"] is None  # five hours offline: today is incomplete


def test_promotion_of_an_unknown_ticker_is_flagged(tmp_path):
    posts = [submission(f"p{i}", f"shill{i}", f"$PUMP will 10x this week, do not miss it, wave {i}") for i in range(4)]
    posts.append(submission("r1", "real", "$PUMP looks interesting after the filing today"))
    web = Web(posts={"wallstreetbets": posts},
              users={**{f"shill{i}": account(created=YOUNG) for i in range(4)}, "real": account()})
    reading = pulse(tmp_path, web).read(NOW)
    assert reading["tickers"][0]["symbol"] == "PUMP" and reading["tickers"][0]["flags"] == "mostly filtered, outside universe"
    assert reading["alerts"] == ["PUMP: possible promotion on Reddit (mostly filtered)"]


def test_each_completed_day_is_logged_once_for_later_research(tmp_path):
    posts, users = crowd("NVDA", 3)
    web = Web(posts={"wallstreetbets": posts}, users=users, streams={"SPY": stream()})
    reader = pulse(tmp_path, web)
    reader.read(NOW)
    log = tmp_path / "social" / "daily.jsonl"
    assert not log.exists()  # today is not over
    reader.read(NOW + timedelta(days=1))
    reader.read(NOW + timedelta(days=1, minutes=20))
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["date"] == "2026-12-02" and rows[0]["reddit"]["NVDA"] == [3, 3, 0, 0, 0]
    assert rows[0]["reddit_polls"] == 1 and rows[0]["stocktwits"]["SPY"][0] == pytest.approx(29.0)
    reader.read(NOW + timedelta(days=5))
    state = json.loads((tmp_path / "social" / "state.json").read_text(encoding="utf-8"))
    assert state["posts"] == {} and len(log.read_text(encoding="utf-8").splitlines()) == 2  # old posts dropped, log kept


def test_a_damaged_state_file_starts_clean_instead_of_failing_forever(tmp_path):
    folder = tmp_path / "social"
    folder.mkdir()
    (folder / "state.json").write_text('{"salt": "x", "posts": {"r:1": "broken"}, "authors": [], "polls": {}}', encoding="utf-8")
    (folder / "daily.jsonl").write_text('not json\n{"date": 5}\n', encoding="utf-8")
    assert pulse(tmp_path, Web(streams={"SPY": stream()}), reddit_id="").read(NOW)["funds"][0]["symbol"] == "SPY"


# --- monitor and dashboard ---------------------------------------------------

def test_monitor_carries_the_social_reading_and_survives_its_failure(tmp_path):
    class Broken:
        def read(self, now):
            raise RuntimeError("boom")

    def no_prices(today):
        raise RuntimeError("offline")

    good = MarketMonitor(price_reader=no_prices, cpi_reader=lambda: None,
                         social=pulse(tmp_path, Web(streams={"SPY": stream()}), reddit_id="")).read(NOW)
    assert good["social"]["funds"][0]["symbol"] == "SPY"
    bad = MarketMonitor(price_reader=no_prices, cpi_reader=lambda: None, social=Broken()).read(NOW)
    assert bad["social"] == {"available": False, "error": "Social pulse unavailable (RuntimeError)"}
    assert "social" not in MarketMonitor(price_reader=no_prices, cpi_reader=lambda: None).read(NOW)


def test_social_reading_never_changes_what_the_sleeve_trades(parts, tmp_path):
    path, broker, _, monitor, clock = parts
    posts, users = crowd("QLD", 8)
    reader = pulse(tmp_path, Web(posts={"wallstreetbets": posts}, users=users, streams={"QLD": stream()}), funds=("QLD",))
    monitor.reading["social"] = reader.read(NOW)
    result = settle(tactical_runtime(parts), clock)
    assert [(order["side"], order["symbol"], order["qty"]) for order in broker.posts] == [("buy", "QLD", "99")]
    app = FastAPI()
    app.include_router(make_rotation_api(RotationDashboard(path, None)), prefix="/api")
    shown = TestClient(app).get("/api/status").json()["market"]["social"]
    assert shown["tickers"][0]["symbol"] == "QLD" and shown["tickers"][0]["authors"] == 8 and shown["tickers"][0]["in_sleeve"] is True
    assert shown["funds"][0]["per_hour"] == pytest.approx(29.0) and shown["sources"][0]["source"] == "Reddit"
    assert result["runtime"]["market"]["social"]["note"].endswith("do not place trades.")
