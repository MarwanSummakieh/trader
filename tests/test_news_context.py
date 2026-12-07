from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
import requests

from src.news_context import ALPACA_NEWS_URL, BBC_WORLD_URL, NewsContextProvider, risk_tags

NOW = datetime(2026,10,12,14,0,tzinfo=timezone.utc)


class Response:
    def __init__(self,payload=None,content=b"",status=200):
        self.payload,self.content,self.status_code = payload,content,status

    def json(self):
        if isinstance(self.payload,Exception):
            raise self.payload
        return self.payload


class Session:
    def __init__(self,*responses):
        self.responses,self.calls = list(responses),[]

    def get(self,url,**kwargs):
        self.calls.append((url,kwargs))
        if not self.responses:
            raise RuntimeError("Unexpected request")
        response = self.responses.pop(0)
        if isinstance(response,Exception):
            raise response
        return response


def article(title="SPY ETF volume rises",age=timedelta(minutes=10),**changes):
    value = {"id":1,"headline":title,"url":"https://example.com/story","symbols":["SPY"],
             "created_at":(NOW-age).isoformat(),"content":"NEVER STORE THIS ARTICLE CONTENT"}
    value.update(changes)
    return value


def alpaca(*articles,token=None):
    return Response({"news":list(articles) or [article()],"next_page_token":token})


def bbc(title="World leaders meet",age=timedelta(minutes=20),pub=None):
    pub = pub if pub is not None else format_datetime(NOW-age)
    return Response(content=("<rss><channel><item><guid>bbc1</guid><title>"+escape(title)+
                            "</title><link>https://www.bbc.com/news/example</link><pubDate>"+escape(pub)+
                            "</pubDate></item></channel></rss>").encode())


def provider(tmp_path,a=None,b=None):
    return NewsContextProvider("secret-key","secret-value",cache_dir=tmp_path,
                               session=a or Session(alpaca()),public_session=b or Session(bbc()))


def test_clear_context_is_auditable_and_public_requests_do_not_leak_credentials(tmp_path):
    a,b=Session(alpaca()),Session(bbc())
    context=provider(tmp_path,a,b).get_context(["QQQ","SPY","SPY"],NOW)
    assert context["available"] and context["allow_buys"] and context["state"]=="clear"
    assert context["symbols"]==["QQQ","SPY"]
    assert a.calls[0][0]==ALPACA_NEWS_URL and b.calls[0][0]==BBC_WORLD_URL
    assert a.calls[0][1]["params"]["start"]==(NOW-timedelta(hours=72)).isoformat().replace("+00:00","Z")
    assert a.calls[0][1]["params"]["include_content"]=="false"
    assert not a.calls[0][1]["allow_redirects"] and not b.calls[0][1]["allow_redirects"]
    assert b.calls[0][1]["headers"]["APCA-API-KEY-ID"] is None
    assert b.calls[0][1]["headers"]["APCA-API-SECRET-KEY"] is None
    prepared=requests.Session()
    prepared.headers.update({"APCA-API-KEY-ID":"secret-key","APCA-API-SECRET-KEY":"secret-value"})
    request=prepared.prepare_request(requests.Request("GET",BBC_WORLD_URL,headers=b.calls[0][1]["headers"]))
    assert "APCA-API-KEY-ID" not in request.headers and "APCA-API-SECRET-KEY" not in request.headers
    disk=json.loads((tmp_path/"context.json").read_text())
    assert disk==context
    journal=(tmp_path/"news-2026-10.jsonl").read_text()
    assert json.loads(journal)==context
    assert "NEVER STORE" not in journal and "secret-value" not in journal and "secret-key" not in journal


@pytest.mark.parametrize("headline,tag",[
    ("NYSE halts all trading after systems failure","us_market_emergency_closure"),
    ("Nasdaq announces emergency closure","us_market_emergency_closure"),
    ("Wall Street market-wide circuit breaker triggered","us_market_circuit_breaker"),
    ("Federal Reserve announces emergency rate cut","emergency_central_bank_action"),
    ("ECB emergency liquidity intervention announced","emergency_central_bank_action"),
    ("Government imposes capital controls","capital_controls"),
    ("Cyberattack on SWIFT disrupts global payments","critical_financial_infrastructure_attack"),
])
def test_precise_systemic_headlines_pause_new_buys(tmp_path,headline,tag):
    context=provider(tmp_path,Session(alpaca(article(headline)))).get_context(["SPY"],NOW)
    assert context["available"] and not context["allow_buys"] and context["state"]=="risk_pause"
    assert tag in context["risk_events"][0]["risk_tags"]


@pytest.mark.parametrize("headline",[
    "War continues as global stocks rise", "Stock market crash fears grow", "Oil prices plunge",
    "Fed could announce emergency rate cut", "Opinion: NYSE emergency closure possible",
    "Federal Reserve denies emergency rate cut", "No emergency rate cut planned by Fed",
    "NYSE closed for scheduled holiday", "SWIFT prepares for possible cyberattack",
    "Market may trigger a circuit breaker", "US markets halt trading in one small company",
    "No SWIFT outage after cyberattack", "Cyberattack on SWIFT failed to disrupt payments",
])
def test_generic_geopolitics_speculation_negations_do_not_trigger_risk_gate(headline):
    assert risk_tags(headline)==[]


def test_world_news_alone_can_pause_new_buys(tmp_path):
    context=provider(tmp_path,b=Session(bbc("Government imposes capital controls"))).get_context(["SPY"],NOW)
    assert context["state"]=="risk_pause" and context["risk_events"][0]["source"]=="BBC World"


def test_old_article_updated_today_does_not_extend_six_hour_pause(tmp_path):
    old=article("Fed announces emergency rate cut",age=timedelta(hours=7),updated_at=NOW.isoformat())
    context=provider(tmp_path,Session(alpaca(old))).get_context(["SPY"],NOW)
    assert context["state"]=="clear" and context["allow_buys"]
    assert any(item["risk_tags"] for item in context["headlines"]) and not context["risk_events"]


def test_pause_cache_expires_at_original_publication_window(tmp_path):
    old=article("Fed announces emergency rate cut",age=timedelta(hours=5,minutes=59))
    a,b=Session(alpaca(old),alpaca(old)),Session(bbc(),bbc())
    p=provider(tmp_path,a,b)
    first=p.get_context(["SPY"],NOW)
    assert first["expires_at"]==(NOW+timedelta(minutes=1)).isoformat().replace("+00:00","Z")
    after=p.get_context(["SPY"],NOW+timedelta(minutes=1))
    assert after["state"]=="clear" and after["allow_buys"]
    assert len(a.calls)==2


@pytest.mark.parametrize("bad",[
    article(created_at=None),article(created_at="not a timestamp"),article(created_at="2026-10-12T14:00:00"),
    article(created_at=(NOW+timedelta(seconds=1)).isoformat()),article(headline=None),
])
def test_malformed_or_future_article_fails_source_closed(tmp_path,bad):
    context=provider(tmp_path,Session(alpaca(bad))).get_context(["SPY"],NOW)
    assert context["state"]=="unavailable" and not context["allow_buys"]
    assert not context["sources"][0]["available"]


def test_stale_world_feed_fails_closed_and_does_not_use_stale_clear_cache(tmp_path):
    p=provider(tmp_path,Session(alpaca(),alpaca()),Session(bbc(age=timedelta(hours=47,minutes=59)),bbc(age=timedelta(hours=49))))
    first=p.get_context(["SPY"],NOW)
    assert first["allow_buys"]
    after=p.get_context(["SPY"],NOW+timedelta(minutes=2))
    assert not after["allow_buys"] and after["state"]=="unavailable"
    assert after["sources"][1]["error"]=="News source stale"


def test_quiet_weekend_for_the_etfs_is_not_a_news_outage(tmp_path):
    """December 2026: no ETF-tagged Benzinga story in 24 hours paused every buy."""
    a=Session(alpaca(article(age=timedelta(hours=40))))
    context=provider(tmp_path,a).get_context(["SPY"],NOW)
    # The request itself must reach back far enough for Alpaca to return it.
    start=datetime.fromisoformat(a.calls[0][1]["params"]["start"].replace("Z","+00:00"))
    assert start<=NOW-timedelta(hours=40)
    assert context["available"] and context["allow_buys"] and context["state"]=="clear"
    assert context["sources"][0]["available"] and context["sources"][0]["error"] is None


def test_untagged_etfs_count_as_no_stories_when_the_feed_is_live(tmp_path):
    """December 2026: Benzinga tagged no story with SPY in 30 days, so every
    symbol query came back empty, the feed read as down and all buys paused."""
    probe=article("NYSE halts all trading after systems failure",id=9,symbols=["ABNB"],age=timedelta(minutes=3))
    a=Session(Response({"news":[],"next_page_token":None}),alpaca(probe))
    context=provider(tmp_path,a).get_context(["SPY","QQQ"],NOW)
    assert context["available"] and context["allow_buys"] and context["state"]=="clear"
    status=context["sources"][0]
    assert status["available"] and status["note"] and status["latest_article_at"]==(NOW-timedelta(minutes=3)).isoformat().replace("+00:00","Z")
    assert "symbols" not in a.calls[1][1]["params"] and a.calls[1][1]["params"]["limit"]==1
    # The probe proves the feed is live; its story is not evidence about the funds.
    assert all(item["source"]!="Alpaca/Benzinga" for item in context["headlines"]) and not context["risk_events"]


@pytest.mark.parametrize("probe,error",[(Response({"news":[]}),"No publication evidence in requested window"),
                                        (alpaca(article(age=timedelta(hours=73))),"News source stale")])
def test_empty_etf_answer_from_a_dead_or_stale_feed_still_pauses_buys(tmp_path,probe,error):
    a=Session(Response({"news":[]}),probe)
    context=provider(tmp_path,a).get_context(["SPY"],NOW)
    assert not context["allow_buys"] and context["state"]=="unavailable"
    assert context["sources"][0]["error"]==error


def test_paging_stops_once_the_six_hour_risk_window_is_covered(tmp_path):
    good=Session(alpaca(token="next"),alpaca(article(id=2)))
    assert provider(tmp_path/"good",good).get_context(["SPY"],NOW)["allow_buys"]
    assert good.calls[1][1]["params"]["page_token"]=="next"
    # A busy day has more pages, but nothing older than six hours can pause buys.
    busy=Session(alpaca(token="next"),alpaca(article(id=2,age=timedelta(hours=7)),token="third"))
    assert provider(tmp_path/"busy",busy).get_context(["SPY"],NOW)["allow_buys"]
    assert len(busy.calls)==2
    flood=Session(*[alpaca(article(id=number),token="more") for number in range(6)])
    context=provider(tmp_path/"flood",flood).get_context(["SPY"],NOW)
    assert not context["allow_buys"] and "six pages" in context["sources"][0]["error"]
    assert len(flood.calls)==6


def test_cache_is_keyed_by_symbol_set_and_return_values_are_detached(tmp_path):
    a,b=Session(alpaca(),alpaca()),Session(bbc(),bbc())
    p=provider(tmp_path,a,b)
    first=p.get_context(["SPY","QQQ"],NOW)
    first["allow_buys"]=False
    cached=p.get_context(["QQQ","SPY"],NOW+timedelta(minutes=1))
    assert cached["allow_buys"] and len(a.calls)==1
    p.get_context(["SPY"],NOW+timedelta(minutes=2))
    assert len(a.calls)==2


def test_new_provider_reads_unexpired_disk_cache(tmp_path):
    first=provider(tmp_path).get_context(["SPY"],NOW)
    a,b=Session(),Session()
    cached=provider(tmp_path,a,b).get_context(["SPY"],NOW+timedelta(minutes=1))
    assert cached==first and not a.calls and not b.calls


def test_expired_good_cache_is_replaced_by_failure_and_never_silently_reused(tmp_path):
    a,b=Session(alpaca(),RuntimeError("secret-value in exception")),Session(bbc(),bbc())
    p=provider(tmp_path,a,b)
    assert p.get_context(["SPY"],NOW)["allow_buys"]
    failed=p.get_context(["SPY"],NOW+timedelta(minutes=5))
    assert not failed["allow_buys"] and failed["state"]=="unavailable"
    assert "secret-value" not in json.dumps(failed)
    assert json.loads((tmp_path/"context.json").read_text())["state"]=="unavailable"


@pytest.mark.parametrize("response",[Response(status=302),Response(status=401),Response(payload=ValueError("bad json")),
                                       Response({"news":"wrong"}),Response({"news":[]})])
def test_failed_alpaca_responses_return_unavailable_without_raising(tmp_path,response):
    assert not provider(tmp_path,Session(response)).get_context(["SPY"],NOW)["allow_buys"]


@pytest.mark.parametrize("response",[Response(status=302),Response(content=b"invalid XML"),
                                       Response(content=b'<!DOCTYPE x><rss/>'),Response(content=b'<rss><channel/></rss>')])
def test_failed_public_feed_returns_unavailable_without_redirecting(tmp_path,response):
    assert not provider(tmp_path,b=Session(response)).get_context(["SPY"],NOW)["allow_buys"]


def test_unsafe_links_html_and_controls_are_sanitized(tmp_path):
    value=article("&lt;b&gt;Headline&lt;/b&gt;\x00 "+"a"*400,url="javascript:alert(1)")
    context=provider(tmp_path,Session(alpaca(value))).get_context(["SPY"],NOW)
    item=next(x for x in context["headlines"] if x["source"]=="Alpaca/Benzinga")
    assert len(item["headline"])==300 and "<" not in item["headline"] and "\x00" not in item["headline"]
    assert item["url"]==""


@pytest.mark.parametrize("symbols",[[],["SPY,QQQ"],["https://evil.example"],[None],"SPY"])
def test_bad_symbol_sets_fail_closed_without_requests(tmp_path,symbols):
    a,b=Session(),Session()
    context=provider(tmp_path,a,b).get_context(symbols,NOW)
    assert not context["allow_buys"] and not a.calls and not b.calls


def test_persistence_failure_does_not_throw_or_allow_buys(tmp_path,monkeypatch):
    a,b=Session(alpaca()),Session(bbc())
    p=provider(tmp_path,a,b)
    monkeypatch.setattr(p,"_persist",lambda *args:(_ for _ in ()).throw(OSError("disk full")))
    context=p.get_context(["SPY"],NOW)
    assert not context["available"] and not context["allow_buys"] and context["state"]=="unavailable"
    assert p.get_context(["SPY"],NOW+timedelta(minutes=1))==context
    assert len(a.calls)==len(b.calls)==1
