"""Headline monitor: what the financial news is talking about right now.

Reads a few fixed public RSS feeds, sorts the last day's headlines into macro
topics and counts them. It informs the dashboard only. Headlines are untrusted
text: they are matched against fixed patterns, never followed or executed, and
they place no orders. No feed is required; a failed feed is reported and skipped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import threading
import xml.etree.ElementTree as ET

import requests

from .news_context import _FeedError, _headline, _iso, _published, _safe_link

FEEDS = {
    "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
    "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "CNBC Economy": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
}
WINDOW = timedelta(hours=24)
CACHE_TTL = timedelta(minutes=10)
TOPICS = {
    "inflation": r"\b(?:inflation|consumer prices?|CPI|PCE|price pressures?|cost of living|stagflation|deflation)\b",
    "interest rates": r"\b(?:rate (?:cut|hike|rise|increase|decision)s?|interest rates?|Federal Reserve|the Fed|FOMC|central bank|"
                      r"bond yields?|Treasury yields?|monetary policy)\b",
    "recession and jobs": r"\b(?:recession|layoffs?|job cuts?|jobless|unemployment|payrolls|slowdown|contraction|GDP)\b",
    "market selloff": r"\b(?:sell-?off|plunge[sd]?|tumble[sd]?|slump[sd]?|crash(?:es|ed)?|rout|bear market|correction|"
                      r"stocks? (?:fall|falls|fell|drop|drops|sink|sinks|slide|slides)|volatility)\b",
    "banking stress": r"\b(?:bank (?:run|failure|collapse)|bailout|default(?:s|ed)?|credit crunch|liquidity crisis|bankrupt(?:cy)?|downgrade[sd]?)\b",
    "geopolitics and trade": r"\b(?:war|invasion|missile|sanctions?|tariffs?|trade war|embargo|oil prices?|OPEC)\b",
}
_PATTERNS = {topic: re.compile(pattern, re.I) for topic, pattern in TOPICS.items()}


def classify(headline: str) -> list[str]:
    """Topics a headline mentions. Mention only: this is not sentiment or a forecast."""
    return [topic for topic, pattern in _PATTERNS.items() if pattern.search(headline)]


class NewsPulse:
    def __init__(self, *, session=None, feeds=None):
        self.session = session if session is not None else requests.Session()
        self.feeds = dict(FEEDS if feeds is None else feeds)
        self._cached, self._lock = None, threading.RLock()

    def _feed(self, source, url, now):
        response = self.session.get(url, headers={"User-Agent": "TraderNewsPulse/1.0"}, timeout=12, allow_redirects=False)
        if response.status_code != 200:
            raise _FeedError(f"Feed HTTP {int(response.status_code)}")
        content = response.content
        if not isinstance(content, bytes) or len(content) > 2_000_000:
            raise _FeedError("Invalid feed size")
        if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
            raise _FeedError("XML declarations rejected")
        items = ET.fromstring(content).findall("./channel/item")
        if not items:
            raise _FeedError("Feed has no items")
        rows = []
        for raw in items[:250]:
            try:
                stamp = _published(raw.findtext("pubDate"), now)
                title = _headline(raw.findtext("title"))
            except _FeedError:
                continue  # one malformed item must not discard a feed
            rows.append({"headline": title, "url": _safe_link(raw.findtext("link")), "source": source,
                         "published_at": _iso(stamp), "topics": classify(title)})
        return rows

    def read(self, now: datetime, extra=()) -> dict:
        """Topic counts for the last 24 hours. ``extra`` adds already-fetched headlines."""
        now = now.astimezone(timezone.utc)
        with self._lock:
            if self._cached and now - datetime.fromisoformat(self._cached["fetched_at"].replace("Z", "+00:00")) < CACHE_TTL:
                return self._cached
            rows, sources = [], []
            for source, url in self.feeds.items():
                status = {"source": source, "available": False, "error": None}
                try:
                    rows.extend(self._feed(source, url, now))
                    status["available"] = True
                except Exception as exc:
                    status["error"] = str(exc) if isinstance(exc, _FeedError) else f"Feed unavailable ({type(exc).__name__})"
                sources.append(status)
            for item in extra or ():
                if isinstance(item, dict) and isinstance(item.get("headline"), str) and isinstance(item.get("published_at"), str):
                    rows.append({"headline": item["headline"][:300], "url": _safe_link(item.get("url")),
                                 "source": str(item.get("source", "Alpaca/Benzinga"))[:60],
                                 "published_at": item["published_at"], "topics": classify(item["headline"])})
            recent, seen = [], set()
            for row in rows:
                try:
                    age = now - _published(row["published_at"], now)
                except _FeedError:
                    continue
                if age <= WINDOW and row["headline"].lower() not in seen:
                    seen.add(row["headline"].lower())
                    recent.append(row)
            recent.sort(key=lambda row: row["published_at"], reverse=True)
            counts = {topic: sum(topic in row["topics"] for row in recent) for topic in TOPICS}
            self._cached = {"fetched_at": _iso(now), "window_hours": 24, "headline_count": len(recent),
                            "topics": counts, "sources": sources,
                            "headlines": [row for row in recent if row["topics"]][:12],
                            "note": "Topic mentions in the last 24 hours. Informational: headlines do not place trades."}
            return self._cached
