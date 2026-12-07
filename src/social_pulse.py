"""Social pulse: what retail investors are posting about right now.

Reads new posts from a few investing subreddits (official Reddit API, needs
credentials) and the public StockTwits stream of each fund the sleeve can
hold. It filters likely bots and promotion, counts distinct people instead of
posts, and compares today's attention with the days it has logged before.

It informs the dashboard only and places no orders. Posts are untrusted text:
they are matched against fixed patterns, never followed or executed. No user
name or post text is stored; authors are kept as salted hashes so one person
counts once. Every completed day is appended to ``daily.jsonl`` so a trading
rule can be tested on real history before it is ever allowed to trade.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import statistics
import tempfile
import time

import requests

from .news_context import _FeedError, _iso
from .strategies import SLEEVE_SYMBOLS
from .universe import STOCKS

REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_API = "https://oauth.reddit.com"
STOCKTWITS_URL = "https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json"
SUBREDDITS = ("wallstreetbets", "stocks", "investing", "options")
USER_AGENT = "python:trader-social-pulse:1.0 (personal research)"

POLL = timedelta(minutes=15)
WINDOW = timedelta(hours=24)
KEEP = timedelta(hours=72)
BUDGET_SECONDS = 30          # one refresh may not delay the trading cycle longer
AUTHOR_LOOKUPS = 60          # Reddit account checks per refresh
AUTHOR_RECHECK = timedelta(days=30)
MIN_ACCOUNT_AGE = timedelta(days=30)
MIN_KARMA = 50
BASELINE_DAYS = 30
MIN_BASELINE_DAYS = 7
MIN_DAY_POLLS = 48           # half of a day's 96 refreshes, or the day is not a baseline
SPIKE = 3.0
MIN_SPIKE_AUTHORS = 5
MAX_TICKERS_PER_POST = 8     # longer lists are watchlists or spam, not a view on a stock

# Symbols written as plain words are only trusted for this liquid universe;
# anything else needs an explicit $CASHTAG.
UNIVERSE = frozenset(STOCKS) | frozenset(SLEEVE_SYMBOLS)
CASHTAG_ONLY = frozenset({"C", "MS", "ARM", "COIN", "HOOD", "SNAP", "DIS", "HAL", "PINS"})
_NOT_TICKERS = frozenset({"USD", "EUR", "GBP", "CAD", "AUD", "JPY", "CHF", "CNY", "INR", "K", "M", "B", "MM", "BN"})
_CASHTAG = re.compile(r"(?<![A-Za-z0-9$])\$([A-Z]{1,5})(?![A-Za-z])")
_WORD = re.compile(r"(?<![A-Za-z0-9$])[A-Z]{2,5}(?![A-Za-z0-9])")
_BULL = re.compile(r"\b(?:calls?|buy(?:ing)?|bought|bull(?:s|ish)?|moon(?:ing)?|squeez\w+|breakout|undervalued|rally|"
                   r"rip(?:ping)?|going long|all[- ]in|tendies|diamond hands)\b|\U0001F680", re.I)
_BEAR = re.compile(r"\b(?:puts?|short(?:s|ing|ed)?|sell(?:ing)?|sold|bear(?:s|ish)?|crash\w*|dump\w*|drill(?:ing)?|"
                   r"overvalued|bubble|collaps\w+|rug ?pull|bag ?holders?|tank(?:s|ing|ed)?)\b", re.I)
_RISK = re.compile(r"\b(?:calls?|puts?|0 ?dte|yolo|leaps|options?|leverag\w+|margin|all[- ]in|strikes?|expir\w+)\b|\b\d+(?:\.\d+)?[cp]\b", re.I)
_PROMO = re.compile(r"discord\.gg|discord\.com/invite|t\.me/|telegram|whatsapp|join (?:my|our|the) (?:group|server|channel|chat)|"
                    r"free (?:signals|alerts)|signals? group|dm me|link in (?:my )?(?:bio|profile)|guaranteed (?:returns?|profits?)", re.I)
_REDDIT_NAME = re.compile(r"[A-Za-z0-9_-]{1,30}")
OK, NEW_ACCOUNT, PROMOTION, REPEAT = 0, 1, 2, 3


def mentioned(text: str, universe=UNIVERSE) -> list[str]:
    """Tickers a post names. Mention only: this is not a recommendation."""
    found = set(_CASHTAG.findall(text)) - _NOT_TICKERS
    letters = [char for char in text if char.isalpha()]
    shouting = len(letters) >= 20 and sum(char.isupper() for char in letters) > .6 * len(letters)
    if not shouting:  # in an ALL-CAPS post every word looks like a ticker
        found |= {word for word in _WORD.findall(text) if word in universe and word not in CASHTAG_ONLY}
    return sorted(found) if len(found) <= MAX_TICKERS_PER_POST else []


def tone(text: str) -> int:
    """+1 bullish, -1 bearish, 0 unclear. A crude keyword count, not a forecast."""
    balance = len(_BULL.findall(text)) - len(_BEAR.findall(text))
    return (balance > 0) - (balance < 0)


def fingerprint(text: str) -> str:
    """Same value for the same text after removing links, case and punctuation."""
    clean = " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"https?://\S+", " ", text.lower())).split())[:200]
    return hashlib.sha256(clean.encode()).hexdigest()[:16] if len(clean) >= 20 else ""


def _fresh_state() -> dict:
    return {"salt": secrets.token_hex(16), "posts": {}, "authors": {}, "stocktwits": {},
            "polls": {}, "logged": None, "since": None, "last_poll": None}


class SocialPulse:
    def __init__(self, state_dir, *, reddit_id="", reddit_secret="", user_agent=USER_AGENT,
                 subreddits=SUBREDDITS, funds=SLEEVE_SYMBOLS, session=None, clock=time.monotonic):
        self.state_dir = Path(state_dir)
        self.reddit_id, self.reddit_secret = reddit_id, reddit_secret
        self.user_agent = user_agent or USER_AGENT
        self.subreddits = tuple(name for name in subreddits if re.fullmatch(r"[A-Za-z0-9_]{2,21}", name))
        self.funds = tuple(funds)
        self.session = session if session is not None else requests.Session()
        self.clock = clock
        self._token, self._token_until = None, None
        self._reading, self._read_at = None, None

    # --- storage -----------------------------------------------------------

    def _load(self) -> dict:
        try:
            path = self.state_dir / "state.json"
            if path.stat().st_size > 20_000_000:
                return _fresh_state()
            state = json.loads(path.read_text(encoding="utf-8"))
            fresh = _fresh_state()
            if (not isinstance(state, dict) or not isinstance(state.get("salt"), str)
                    or any(not isinstance(state.get(key), dict) for key in ("posts", "authors", "stocktwits", "polls"))):
                return fresh
            state = {**fresh, **{key: state[key] for key in fresh if key in state}}
            # The file is only ever written here, but a damaged row must not stop every later refresh.
            number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
            state["posts"] = {key: row for key, row in state["posts"].items()
                              if isinstance(row, list) and len(row) == 7 and number(row[0]) and isinstance(row[1], str)
                              and isinstance(row[2], list) and all(isinstance(symbol, str) for symbol in row[2])
                              and row[3] in (-1, 0, 1) and row[4] in (0, 1) and isinstance(row[5], str)
                              and row[6] in (OK, NEW_ACCOUNT, PROMOTION, REPEAT)}
            state["authors"] = {who: row for who, row in state["authors"].items()
                                if isinstance(row, list) and len(row) == 2 and number(row[1])}
            state["stocktwits"] = {
                symbol: {"last": book["last"], "samples": [row for row in book["samples"] if isinstance(row, list)
                                                           and len(row) == 4 and all(number(item) for item in row)]}
                for symbol, book in state["stocktwits"].items()
                if isinstance(book, dict) and number(book.get("last")) and isinstance(book.get("samples"), list)}
            state["polls"] = {stamp: row for stamp, row in state["polls"].items()
                              if re.fullmatch(r"\d{4}-\d\d-\d\d", stamp) and isinstance(row, list) and len(row) == 2
                              and all(number(item) for item in row)}
            for key in ("since", "last_poll"):
                state[key] = state[key] if number(state[key]) else None
            state["logged"] = state["logged"] if isinstance(state["logged"], str) else None
            return state
        except (OSError, ValueError, AttributeError, TypeError):
            return _fresh_state()

    def _save(self, state: dict):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix="state.", suffix=".tmp", dir=self.state_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, allow_nan=False)
            os.replace(temporary, self.state_dir / "state.json")
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _history(self) -> list[dict]:
        """Completed days already logged, oldest first."""
        try:
            lines = (self.state_dir / "daily.jsonl").read_text(encoding="utf-8").splitlines()[-(BASELINE_DAYS + 15):]
        except OSError:
            return []
        rows = {}
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("date"), str):
                rows[row["date"]] = row  # a day logged twice after a failed save counts once
        return [rows[stamp] for stamp in sorted(rows)]

    @staticmethod
    def _logged(day: dict, source: str, symbol: str):
        """First number logged for a symbol on a day, or None when the day has none."""
        row = (day.get(source) if isinstance(day.get(source), dict) else {}).get(symbol)
        if isinstance(row, list) and row and isinstance(row[0], (int, float)) and not isinstance(row[0], bool):
            return float(row[0])
        return None

    # --- network -----------------------------------------------------------

    def _json(self, url, **kwargs) -> dict:
        response = self.session.get(url, timeout=10, allow_redirects=False, **kwargs)
        if response.status_code != 200:
            raise _FeedError(f"HTTP {int(response.status_code)}")
        if len(response.content) > 5_000_000:
            raise _FeedError("Response exceeds size limit")
        try:
            payload = response.json()
        except ValueError:
            raise _FeedError("Response is not JSON") from None
        if not isinstance(payload, dict):
            raise _FeedError("Unexpected response")
        return payload

    def _reddit_headers(self, now: datetime) -> dict:
        if not self.reddit_id or not self.reddit_secret:
            raise _FeedError("Reddit API credentials are not configured")
        if self._token is None or now >= self._token_until:
            response = self.session.post(REDDIT_TOKEN_URL, auth=(self.reddit_id, self.reddit_secret),
                                         data={"grant_type": "client_credentials"},
                                         headers={"User-Agent": self.user_agent}, timeout=10, allow_redirects=False)
            if response.status_code != 200:
                raise _FeedError(f"Reddit sign-in failed (HTTP {int(response.status_code)})")
            try:
                payload = response.json()
                token, lifetime = payload["access_token"], float(payload.get("expires_in", 3600))
            except (ValueError, KeyError, TypeError):
                raise _FeedError("Reddit sign-in returned no token") from None
            if not isinstance(token, str) or not token:
                raise _FeedError("Reddit sign-in returned no token")
            self._token, self._token_until = token, now + timedelta(seconds=max(60.0, lifetime - 60))
        return {"Authorization": "bearer " + self._token, "User-Agent": self.user_agent}

    def _established(self, author: str, headers: dict, now_ts: float):
        """True for an account old and active enough to count; None when it could not be checked."""
        if not _REDDIT_NAME.fullmatch(author):
            return False
        try:
            about = self._json(f"{REDDIT_API}/user/{author}/about", headers=headers, params={"raw_json": 1}).get("data")
        except _FeedError as exc:
            # Deleted, suspended and shadow-banned accounts answer 404 or 403.
            return False if str(exc) in ("HTTP 404", "HTTP 403") else None
        try:
            karma = about.get("total_karma")
            if not isinstance(karma, (int, float)):
                karma = float(about.get("link_karma", 0)) + float(about.get("comment_karma", 0))
            return (now_ts - float(about["created_utc"]) >= MIN_ACCOUNT_AGE.total_seconds() and karma >= MIN_KARMA)
        except (AttributeError, KeyError, TypeError, ValueError):
            return False

    # --- sources -----------------------------------------------------------

    def _poll_reddit(self, state: dict, now: datetime, deadline: float):
        headers = self._reddit_headers(now)
        now_ts = now.timestamp()
        prints = {row[5] for row in state["posts"].values() if row[5]}
        lookups, failed, read = 0, [], 0
        for subreddit in self.subreddits:
            if self.clock() > deadline:
                failed.append(subreddit)
                continue
            try:
                listing = self._json(f"{REDDIT_API}/r/{subreddit}/new", headers=headers,
                                     params={"limit": 100, "raw_json": 1})
                children = listing["data"]["children"]
                if not isinstance(children, list):
                    raise _FeedError("Unexpected listing")
            except (KeyError, TypeError):
                failed.append(subreddit)
                continue
            except _FeedError as exc:
                if str(exc) == "HTTP 401":
                    self._token = None  # expired early; sign in again next refresh
                failed.append(subreddit)
                continue
            read += 1
            for child in children[:100]:
                post = child.get("data") if isinstance(child, dict) else None
                if not isinstance(post, dict) or not isinstance(post.get("id"), str):
                    continue
                key = "r:" + post["id"][:20]
                author, created = post.get("author"), post.get("created_utc")
                if (key in state["posts"] or not isinstance(author, str) or author in ("", "[deleted]", "AutoModerator")
                        or not isinstance(created, (int, float)) or isinstance(created, bool)
                        or not 0 <= now_ts - created <= KEEP.total_seconds()
                        or post.get("stickied") or post.get("promoted") or post.get("removed_by_category")):
                    continue
                who = hashlib.sha256((state["salt"] + "r:" + author).encode()).hexdigest()[:16]
                known = state["authors"].get(who)
                if known is None:
                    if lookups >= AUTHOR_LOOKUPS or self.clock() > deadline:
                        continue  # still in the listing next refresh
                    lookups += 1
                    verdict = self._established(author, headers, now_ts)
                    if verdict is None:
                        lookups = AUTHOR_LOOKUPS  # rate limited or down: stop checking for now
                        continue
                    known = state["authors"][who] = [bool(verdict), now_ts]
                text = " ".join(str(post.get(field) or "") for field in ("title", "selftext"))[:6000]
                mark = fingerprint(text)
                status = (PROMOTION if _PROMO.search(text) else NEW_ACCOUNT if not known[0]
                          else REPEAT if mark and mark in prints else OK)
                if mark:
                    prints.add(mark)
                state["posts"][key] = [float(created), who, mentioned(text), tone(text),
                                       int(bool(_RISK.search(text))), mark, status]
        if not read:
            raise _FeedError("No subreddit could be read")
        return failed

    def _poll_stocktwits(self, state: dict, now: datetime, deadline: float):
        now_ts = now.timestamp()
        headers = {"User-Agent": self.user_agent}
        failed, read = [], 0
        for symbol in self.funds:
            if self.clock() > deadline:
                failed.append(symbol)
                continue
            try:
                messages = self._json(STOCKTWITS_URL.format(symbol=symbol), headers=headers).get("messages")
                if not isinstance(messages, list):
                    raise _FeedError("Unexpected stream")
            except _FeedError as exc:
                if str(exc) == "HTTP 429":
                    raise _FeedError("StockTwits rate limit reached") from None
                failed.append(symbol)
                continue
            read += 1
            book = state["stocktwits"].setdefault(symbol, {"last": 0, "samples": []})
            stamps, voters, prints, kept, bullish, bearish, newest = [], set(), set(), 0, 0, 0, book["last"]
            for message in messages[:60]:
                try:
                    identity, user = int(message["id"]), message["user"]
                    stamp = datetime.fromisoformat(str(message["created_at"]).replace("Z", "+00:00")).timestamp()
                    joined = datetime.fromisoformat(str(user["join_date"])).replace(tzinfo=timezone.utc).timestamp()
                    person, body = int(user["id"]), str(message.get("body") or "")[:2000]
                except (KeyError, TypeError, ValueError):
                    continue
                if not 0 <= now_ts - stamp <= 30 * 86400:
                    continue
                stamps.append(stamp)
                newest = max(newest, identity)
                mark = fingerprint(body)
                if (now_ts - joined < MIN_ACCOUNT_AGE.total_seconds() or _PROMO.search(body)
                        or person in voters or (mark and mark in prints)):
                    continue
                voters.add(person)
                prints.add(mark)
                kept += 1
                # A quiet stream repeats the same, possibly week-old, messages every refresh.
                if identity > book["last"] and now_ts - stamp <= WINDOW.total_seconds():
                    label = ((message.get("entities") or {}).get("sentiment") or {}).get("basic")
                    bullish, bearish = bullish + (label == "Bullish"), bearish + (label == "Bearish")
            if len(stamps) < 5:
                continue  # too few messages to measure a rate
            # The stream returns the newest messages; how little time they span is the activity.
            hours = max((max(stamps) - min(stamps)) / 3600, 1 / 60)
            book["samples"].append([now_ts, (len(stamps) - 1) / hours * kept / len(stamps), bullish, bearish])
            book["last"] = newest
        if not read:
            raise _FeedError("No fund stream could be read")
        return failed

    # --- counting ----------------------------------------------------------

    @staticmethod
    def _reddit_counts(state: dict, start: float, end: float):
        """Per ticker: distinct established authors, their posts and tone, and posts filtered out."""
        totals = {"posts": 0, "kept": 0, "new_accounts": 0, "promotion": 0, "repeats": 0, "risk_language": 0}
        votes, posts, filtered = {}, {}, {}
        for created, who, symbols, lean, risky, _, status in state["posts"].values():
            if not start <= created < end:
                continue
            totals["posts"] += 1
            totals[("kept", "new_accounts", "promotion", "repeats")[status]] += 1
            if status != OK:
                for symbol in symbols:
                    filtered[symbol] = filtered.get(symbol, 0) + 1
                continue
            totals["risk_language"] += risky
            for symbol in symbols:
                posts[symbol] = posts.get(symbol, 0) + 1
                people = votes.setdefault(symbol, {})
                people[who] = people.get(who, 0) + lean
        tickers = {symbol: {"authors": len(votes.get(symbol, {})), "posts": posts.get(symbol, 0),
                            "bullish": sum(lean > 0 for lean in votes.get(symbol, {}).values()),
                            "bearish": sum(lean < 0 for lean in votes.get(symbol, {}).values()),
                            "filtered": filtered.get(symbol, 0)}
                   for symbol in set(posts) | set(filtered)}
        return tickers, totals

    @staticmethod
    def _stocktwits_counts(state: dict, start: float, end: float) -> dict:
        result = {}
        for symbol, book in state["stocktwits"].items():
            rows = [row for row in book["samples"] if start <= row[0] < end]
            if rows:
                result[symbol] = {"per_hour": sum(row[1] for row in rows) / len(rows), "latest": rows[-1][1],
                                  "bullish": sum(row[2] for row in rows), "bearish": sum(row[3] for row in rows)}
        return result

    def _roll(self, state: dict, now: datetime, reddit_ok: bool, stocktwits_ok: bool):
        """Count this refresh, log every completed UTC day once, and drop what is too old to matter."""
        now_ts, today = now.timestamp(), now.date()
        if state["last_poll"] is None or now_ts - state["last_poll"] > 2 * 3600:
            state["since"] = now_ts  # a gap means the last 24 hours are not fully covered yet
        state["last_poll"] = now_ts
        polls = state["polls"].setdefault(today.isoformat(), [0, 0])
        polls[0], polls[1] = polls[0] + reddit_ok, polls[1] + stocktwits_ok
        lines = []
        for stamp in sorted(state["polls"]):
            day = datetime.fromisoformat(stamp).date()
            if day >= today or (state["logged"] and stamp <= state["logged"]):
                continue
            start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc).timestamp()
            tickers, totals = self._reddit_counts(state, start, start + 86400)
            funds = self._stocktwits_counts(state, start, start + 86400)
            lines.append(json.dumps({
                "date": stamp, "reddit_polls": state["polls"][stamp][0], "stocktwits_polls": state["polls"][stamp][1],
                "reddit": {symbol: [row["authors"], row["posts"], row["bullish"], row["bearish"], row["filtered"]]
                           for symbol, row in sorted(tickers.items())},
                "reddit_totals": totals,
                "stocktwits": {symbol: [round(row["per_hour"], 3), row["bullish"], row["bearish"]]
                               for symbol, row in sorted(funds.items())}}, allow_nan=False))
            state["logged"] = stamp
        if lines:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "daily.jsonl").open("a", encoding="utf-8") as handle:
                handle.write("".join(line + "\n" for line in lines))
                handle.flush()
                os.fsync(handle.fileno())
        horizon = now_ts - KEEP.total_seconds()
        state["posts"] = {key: row for key, row in state["posts"].items() if row[0] >= horizon}
        state["authors"] = {who: row for who, row in state["authors"].items()
                            if now_ts - row[1] < AUTHOR_RECHECK.total_seconds()}
        for book in state["stocktwits"].values():
            book["samples"] = [row for row in book["samples"] if row[0] >= horizon]
        state["polls"] = {stamp: count for stamp, count in state["polls"].items()
                          if (today - datetime.fromisoformat(stamp).date()).days <= 4}

    def _summarise(self, state: dict, now: datetime, sources: list) -> dict:
        now_ts = now.timestamp()
        start = now_ts - WINDOW.total_seconds()
        history = self._history()[-BASELINE_DAYS:]
        reddit_days = [row for row in history if row.get("reddit_polls", 0) >= MIN_DAY_POLLS]
        fund_days = [row for row in history if row.get("stocktwits_polls", 0) >= MIN_DAY_POLLS]
        covered = state["since"] is not None and now_ts - state["since"] >= WINDOW.total_seconds()
        tickers, totals = self._reddit_counts(state, start, now_ts + 1)
        rows, alerts = [], []
        for symbol, row in tickers.items():
            velocity = None
            if covered and len(reddit_days) >= MIN_BASELINE_DAYS:
                usual = statistics.median(self._logged(day, "reddit", symbol) or 0.0 for day in reddit_days)
                velocity = row["authors"] / max(usual, 1.0)
            flags = []
            if velocity is not None and velocity >= SPIKE and row["authors"] >= MIN_SPIKE_AUTHORS:
                flags.append("spike")
            if row["posts"] >= 6 and row["authors"] * 2 <= row["posts"]:
                flags.append("few accounts")
            if row["filtered"] >= 3 and row["filtered"] > row["posts"]:
                flags.append("mostly filtered")
            if symbol not in UNIVERSE:
                flags.append("outside universe")
                if len(flags) > 1:
                    alerts.append(f"{symbol}: possible promotion on Reddit ({', '.join(flags[:-1])})")
            elif "spike" in flags:
                alerts.append(f"{symbol}: Reddit mentions {velocity:.1f}x normal")
            rows.append({"symbol": symbol, **row, "velocity": velocity, "in_sleeve": symbol in self.funds,
                         "flags": ", ".join(flags)})
        # Warnings first, then the most widely discussed.
        rows.sort(key=lambda row: (row["flags"] in ("", "outside universe"), -row["authors"], -row["filtered"], row["symbol"]))
        funds = []
        for symbol, row in sorted(self._stocktwits_counts(state, start, now_ts + 1).items()):
            usual = [rate for rate in (self._logged(day, "stocktwits", symbol) for day in fund_days) if rate is not None]
            baseline = statistics.median(usual) if len(usual) >= MIN_BASELINE_DAYS else 0
            velocity = row["per_hour"] / baseline if covered and baseline > 0 else None
            tagged = row["bullish"] + row["bearish"]
            if velocity is not None and velocity >= SPIKE and row["per_hour"] >= 1:
                alerts.append(f"{symbol}: StockTwits activity {velocity:.1f}x normal")
            funds.append({"symbol": symbol, "per_hour": row["per_hour"], "latest_per_hour": row["latest"],
                          "velocity": velocity, "bullish": row["bullish"], "bearish": row["bearish"],
                          "bullish_pct": row["bullish"] / tagged * 100 if tagged >= 10 else None})
        funds.sort(key=lambda row: -row["per_hour"])
        leaning = sum(row["bullish"] for row in tickers.values()) + sum(row["bearish"] for row in tickers.values())
        return {
            "available": any(source["available"] for source in sources),
            "fetched_at": _iso(now), "window_hours": 24, "sources": sources,
            "collecting": not covered, "baseline_days": len(reddit_days), "fund_baseline_days": len(fund_days),
            "baseline_days_needed": MIN_BASELINE_DAYS,
            "reddit": {**totals,
                       "risk_language_pct": totals["risk_language"] / totals["kept"] * 100 if totals["kept"] else None,
                       "bullish_pct": (sum(row["bullish"] for row in tickers.values()) / leaning * 100
                                       if leaning >= 10 else None)},
            "tickers": rows[:12], "funds": funds[:20], "alerts": alerts[:10],
            "note": "People posting in the last 24 hours, after filtering new accounts, promotion and repeats. "
                    "Informational: social posts do not place trades."}

    def read(self, now: datetime) -> dict:
        """The latest reading, refreshed at most every fifteen minutes. Never raises for a feed."""
        now = now.astimezone(timezone.utc)
        if self._reading is not None and timedelta(0) <= now - self._read_at < POLL:
            return self._reading
        state = self._load()
        deadline = self.clock() + BUDGET_SECONDS
        sources = []
        for name, poll in (("Reddit", self._poll_reddit), ("StockTwits", self._poll_stocktwits)):
            status = {"source": name, "available": False, "error": None}
            try:
                skipped = poll(state, now, deadline)
                status["available"] = True
                if skipped:
                    status["error"] = "Skipped this refresh: " + ", ".join(skipped[:20])
            except Exception as exc:
                status["error"] = str(exc) if isinstance(exc, _FeedError) else f"Unavailable ({type(exc).__name__})"
            sources.append(status)
        storage_error = None
        try:
            self._roll(state, now, sources[0]["available"], sources[1]["available"])
            self._save(state)
        except OSError as exc:
            storage_error = f"Social history could not be saved ({type(exc).__name__})"
        self._reading = {**self._summarise(state, now, sources), "storage_error": storage_error}
        self._read_at = now
        return self._reading
