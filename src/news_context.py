"""Experimental, deterministic news context for paper trading entry decisions.

Headlines are untrusted evidence, never instructions. Only fixed Alpaca and BBC
feed URLs are fetched; linked articles and article contents are never fetched.
This policy has no historical return qualification and makes no profit forecast.
Unavailable or incomplete evidence blocks new buys; exits must remain independent.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import requests

# v2: an empty answer for the sleeve's ETFs counts when the feed proves live.
POLICY_VERSION = "paper-news-context-v2-20261207"
ALPACA_NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
BBC_WORLD_URL = "https://feeds.bbci.co.uk/news/world/rss.xml"
CACHE_TTL = timedelta(minutes=5)
RISK_PAUSE = timedelta(hours=6)
SOURCE_MAX_AGE = {"Alpaca/Benzinga": timedelta(hours=72), "BBC World": timedelta(hours=48)}
_UNCERTAIN = re.compile(r"\b(?:could|may|might|would|opinion|analysis|possible|potential|rumou?rs?|denies|denied|not|never|false|no|without|fails?|failed)\b", re.I)
_MARKET = r"(?:NYSE|NASDAQ|New York Stock Exchange|U\.?S\.? (?:stock )?markets?|Wall Street)"
_CENTRAL_BANK = r"(?:Federal Reserve|Fed|ECB|European Central Bank|Bank of England|Bank of Japan|People['’]s Bank of China)"
_CRITICAL_FINANCE = re.compile(r"\b(?:NYSE|NASDAQ|SWIFT|Fedwire|CHIPS|New York Stock Exchange|global payment(?:s)? network)\b", re.I)


class _FeedError(Exception):
    """Only locally generated, credential-free error messages enter context."""


def _utc(value: datetime | None = None) -> datetime:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("News times must include a timezone")
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _published(value, now: datetime) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise _FeedError("Missing publication timestamp")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            raise _FeedError("Invalid publication timestamp") from None
    if stamp.tzinfo is None:
        raise _FeedError("Publication timestamp lacks timezone")
    stamp = stamp.astimezone(timezone.utc)
    if stamp > now:
        raise _FeedError("Future publication timestamp")
    return stamp


def _headline(value) -> str:
    if not isinstance(value, str):
        raise _FeedError("Missing headline")
    text = re.sub(r"<[^>]*>", " ", html.unescape(value))
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    text = " ".join(text.split())[:300]
    if not text:
        raise _FeedError("Empty headline")
    return text


def _safe_link(value) -> str:
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return value


def risk_tags(headline: str) -> list[str]:
    """Narrow headline-only systemic risk rule, not sentiment or price prediction."""
    if _UNCERTAIN.search(headline):
        return []
    tags = []
    if (re.search(_MARKET + r".{0,70}\b(?:halts?|suspends?) (?:all|market-wide) trading\b", headline, re.I)
            or re.search(_MARKET + r".{0,70}\b(?:emergency|unscheduled) (?:closure|shutdown)\b", headline, re.I)
            or re.search(r"\b(?:emergency|unscheduled) (?:closure|shutdown)\b.{0,70}" + _MARKET, headline, re.I)):
        tags.append("us_market_emergency_closure")
    if re.search(_MARKET + r".{0,70}\b(?:market-wide circuit breaker|circuit breaker (?:halts?|triggers?))\b", headline, re.I):
        tags.append("us_market_circuit_breaker")
    if (re.search(_CENTRAL_BANK + r".{0,70}\bemergency (?:rate (?:cut|hike)|interest.rate|meeting|liquidity|intervention)\b", headline, re.I)
            or re.search(r"\bemergency (?:rate (?:cut|hike)|interest.rate|liquidity|intervention)\b.{0,70}" + _CENTRAL_BANK, headline, re.I)):
        tags.append("emergency_central_bank_action")
    if re.search(r"\b(?:imposes?|introduces?|enacts?|orders?|announces?) (?:strict |new |emergency )?capital controls\b", headline, re.I):
        tags.append("capital_controls")
    if (_CRITICAL_FINANCE.search(headline) and re.search(r"\b(?:cyberattack|attack)\b", headline, re.I)
            and re.search(r"\b(?:halts?|disrupts?|disruption|outage|shuts?|disabled|shutting)\b", headline, re.I)):
        tags.append("critical_financial_infrastructure_attack")
    return tags


class NewsContextProvider:
    def __init__(self, api_key, secret, *, cache_dir: Path, session=None, public_session=None):
        self.api_key, self.secret = api_key, secret
        self.cache_dir = Path(cache_dir)
        self.session = session if session is not None else requests.Session()
        self.public_session = public_session if public_session is not None else requests.Session()
        self._cache = {}
        self._lock = threading.RLock()

    def _article(self, raw, source, now):
        stamp = _published(raw.get("published_at"), now)
        title = _headline(raw.get("headline"))
        symbols = raw.get("symbols") or []
        if not isinstance(symbols, list):
            raise _FeedError("Invalid headline symbols")
        normalized = [s for s in symbols if isinstance(s,str) and re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{0,15}",s)]
        identifier = raw.get("id")
        if not isinstance(identifier,(int,str)):
            identifier = hashlib.sha256((title+_iso(stamp)+source).encode()).hexdigest()[:24]
        return {"id":str(identifier)[:100],"headline":title,"url":_safe_link(raw.get("url")),
                "source":source,"published_at":_iso(stamp),"symbols":normalized,"risk_tags":risk_tags(title)}

    @staticmethod
    def _response(response):
        if response.status_code != 200:
            raise _FeedError(f"Feed HTTP {int(response.status_code)}")
        content = getattr(response,"content",b"")
        if isinstance(content,(bytes,str)) and len(content) > 2_000_000:
            raise _FeedError("Feed response exceeds size limit")

    def _alpaca_page(self,params,headers):
        response = self.session.get(ALPACA_NEWS_URL,params=dict(params),headers=headers,
                                    timeout=12,allow_redirects=False)
        self._response(response)
        payload = response.json()
        if not isinstance(payload,dict) or not isinstance(payload.get("news"),list):
            raise _FeedError("Invalid Alpaca news response")
        return payload

    def _alpaca(self,symbols,now):
        """Return ``(articles, newest publication evidence, note)`` for these symbols."""
        if not self.api_key or not self.secret:
            raise _FeedError("Alpaca news credentials unavailable")
        # Ask for the whole span the staleness rule accepts.
        window = {"start":_iso(now-SOURCE_MAX_AGE["Alpaca/Benzinga"]),"end":_iso(now),"sort":"desc"}
        params = {"symbols":",".join(symbols),**window,"limit":50,"include_content":"false"}
        headers = {"APCA-API-KEY-ID":self.api_key,"APCA-API-SECRET-KEY":self.secret}
        articles,seen = [],set()
        # Newest first. Only the six-hour risk window has to be complete; a
        # busy day with more headlines than the page budget is not an outage.
        for _ in range(6):
            payload = self._alpaca_page(params,headers)
            for raw in payload["news"]:
                if not isinstance(raw,dict):
                    raise _FeedError("Invalid Alpaca article")
                item = self._article({"id":raw.get("id"),"headline":raw.get("headline"),"url":raw.get("url"),
                                      "published_at":raw.get("created_at"),"symbols":raw.get("symbols")},
                                     "Alpaca/Benzinga",now)
                if item["id"] not in seen:
                    articles.append(item)
                    seen.add(item["id"])
            token = payload.get("next_page_token")
            covered = articles and now-_published(articles[-1]["published_at"],now) >= RISK_PAUSE
            if not token or covered:
                break
            if not isinstance(token,str) or len(token)>2000:
                raise _FeedError("Invalid Alpaca pagination")
            params["page_token"] = token
        else:
            raise _FeedError("Alpaca news risk window exceeds six pages")
        if articles:
            return articles,max(_published(item["published_at"],now) for item in articles),None
        # Benzinga rarely tags ETFs (no SPY story in the 30 days to 2026-12-07),
        # so an empty answer for these symbols proves nothing about the feed.
        # One unfiltered story shows the feed itself is live; it only counts as
        # evidence and is never added to the headlines.
        probe = self._alpaca_page({**window,"limit":1,"include_content":"false"},headers)
        stamps = [_published(raw.get("created_at") if isinstance(raw,dict) else None,now) for raw in probe["news"]]
        if not stamps:
            return [],None,None
        return [],max(stamps),"live, no stories on these funds"

    def _bbc(self,now):
        # None values explicitly remove these defaults even from an injected
        # requests.Session. Public feed requests never carry Alpaca credentials.
        headers = {"User-Agent":"TraderPaperNewsContext/1.0", "APCA-API-KEY-ID":None,
                   "APCA-API-SECRET-KEY":None}
        response = self.public_session.get(BBC_WORLD_URL,headers=headers,timeout=12,allow_redirects=False)
        self._response(response)
        content = response.content
        if not isinstance(content,bytes) or len(content)>1_000_000:
            raise _FeedError("Invalid BBC feed size")
        if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
            raise _FeedError("BBC XML declarations rejected")
        root = ET.fromstring(content)
        articles = []
        items = root.findall("./channel/item")
        if not items or len(items)>250:
            raise _FeedError("Invalid BBC item coverage")
        for raw in items:
            articles.append(self._article({"id":raw.findtext("guid"),"headline":raw.findtext("title"),
                                           "url":raw.findtext("link"),"published_at":raw.findtext("pubDate"),
                                           "symbols":[]},"BBC World",now))
        return articles

    def _fresh_cached(self,key,now):
        context = self._cache.get(key)
        if context is None:
            try:
                path = self.cache_dir / "context.json"
                if path.stat().st_size>2_000_000:
                    return None
                context = json.loads(path.read_text(encoding="utf-8"))
            except (OSError,ValueError,TypeError):
                return None
        try:
            if (context["policy_version"] != POLICY_VERSION or tuple(context["symbols"]) != key
                    or not (_published(context["fetched_at"],now) <= now
                            < datetime.fromisoformat(context["expires_at"].replace("Z","+00:00")))):
                return None
            # Expiry cannot exceed the fixed TTL even if disk metadata changes.
            fetched = _published(context["fetched_at"],now)
            expiry = datetime.fromisoformat(context["expires_at"].replace("Z","+00:00"))
            if expiry>fetched+CACHE_TTL or expiry.tzinfo is None:
                return None
            if context["state"] not in ("clear","risk_pause","unavailable"):
                return None
            if context["allow_buys"] != (context["available"] and context["state"]=="clear"):
                return None
            if context["available"]:
                statuses = context["sources"]
                if {item["source"] for item in statuses} != set(SOURCE_MAX_AGE):
                    return None
                for source in statuses:
                    if (not source["available"] or now-_published(source["latest_article_at"],now)
                            > SOURCE_MAX_AGE[source["source"]]):
                        return None
        except (KeyError,TypeError,ValueError,_FeedError):
            return None
        return deepcopy(context)

    def _persist(self,context,now):
        self.cache_dir.mkdir(parents=True,exist_ok=True)
        encoded = json.dumps(context,allow_nan=False,ensure_ascii=True)
        with (self.cache_dir / f"news-{now:%Y-%m}.jsonl").open("a",encoding="utf-8") as stream:
            stream.write(encoded+"\n")
            stream.flush()
            os.fsync(stream.fileno())
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.cache_dir,
                                             prefix=".news-context-",delete=False) as stream:
                path = Path(stream.name)
                stream.write(encoded+"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(path,self.cache_dir/"context.json")
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def get_context(self,symbols:list[str],now:datetime|None=None)->dict:
        """Return fresh context or an explicit fail-closed result; never raise."""
        try:
            stamp = _utc(now)
        except (ValueError,TypeError,AttributeError):
            stamp = datetime.now(timezone.utc)
            symbols = []
        context = {"available":False,"allow_buys":False,"state":"unavailable",
                   "fetched_at":_iso(stamp),"expires_at":_iso(stamp+CACHE_TTL),"sources":[],
                   "headlines":[],"risk_events":[],"reason":"News context unavailable",
                   "policy_version":POLICY_VERSION,"symbols":[],
                   "policy":"Experimental headline context; deterministic systemic-risk entry pause, not a profit forecast."}
        key = None
        try:
            if not isinstance(symbols,list) or not symbols or len(symbols)>100:
                raise _FeedError("Invalid news symbol set")
            if not all(isinstance(s,str) and re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{0,15}",s) for s in symbols):
                raise _FeedError("Invalid news symbol")
            key = tuple(sorted(set(symbols)))
            context["symbols"] = list(key)
            with self._lock:
                cached = self._fresh_cached(key,stamp)
                if cached is not None:
                    return cached
                def bbc():
                    articles = self._bbc(stamp)
                    return articles,max((_published(item["published_at"],stamp) for item in articles),default=None),None
                for source,fetch in (("Alpaca/Benzinga",lambda:self._alpaca(list(key),stamp)),
                                     ("BBC World",bbc)):
                    status = {"source":source,"available":False,"latest_article_at":None,"error":None}
                    try:
                        articles,latest,note = fetch()
                        if latest is None:
                            raise _FeedError("No publication evidence in requested window")
                        status["latest_article_at"] = _iso(latest)
                        if stamp-latest>SOURCE_MAX_AGE[source]:
                            raise _FeedError("News source stale")
                        status["available"] = True
                        if note:
                            status["note"] = note
                        context["headlines"].extend(articles)
                    except Exception as exc:
                        status["error"] = str(exc) if isinstance(exc,_FeedError) else f"Feed unavailable ({type(exc).__name__})"
                    context["sources"].append(status)
                context["headlines"].sort(key=lambda item:(item["published_at"],item["id"]),reverse=True)
                context["risk_events"] = [item for item in context["headlines"] if item["risk_tags"]
                                          and stamp-_published(item["published_at"],stamp)<RISK_PAUSE]
                context["available"] = all(item["available"] for item in context["sources"])
                if not context["available"]:
                    context["reason"] = "Required news source unavailable, stale or incomplete; new buys paused"
                elif context["risk_events"]:
                    context["state"] = "risk_pause"
                    context["reason"] = "Fresh systemic-risk headline; new buys paused until six hours after publication"
                else:
                    context["state"],context["allow_buys"] = "clear",True
                    context["reason"] = "Required sources fresh; no qualifying systemic-risk headline in the six-hour window"
                # A cached pause expires when the original publication window
                # does, even when that is sooner than the normal five-minute TTL.
                if context["risk_events"]:
                    last_pause = max(_published(item["published_at"],stamp)+RISK_PAUSE for item in context["risk_events"])
                    context["expires_at"] = _iso(min(stamp+CACHE_TTL,last_pause))
                self._persist(context,stamp)
                self._cache[key] = deepcopy(context)
                return deepcopy(context)
        except Exception as exc:
            context["available"],context["allow_buys"],context["state"] = False,False,"unavailable"
            context["reason"] = (str(exc) if isinstance(exc,_FeedError)
                                 else f"News context unavailable ({type(exc).__name__})")
            # Also throttle persistence failures. Repeated news requests must
            # not consume every monitor cycle when local storage is unhealthy.
            if key is not None:
                with self._lock:
                    self._cache[key] = deepcopy(context)
            return context
