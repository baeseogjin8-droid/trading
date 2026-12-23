import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector as c  # noqa: E402
import dashboard  # noqa: E402
import lexicon as lx  # noqa: E402
import scorer  # noqa: E402
from store import Store, iso, to_kst  # noqa: E402

NOW = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)

GOOGLE = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대 - 연합뉴스</title>
<link>https://news.google.com/rss/articles/ABC?oc=5</link><pubDate>Fri, 04 Dec 2026 17:11:50 GMT</pubDate>
<description>&lt;a href="x"&gt;국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대&lt;/a&gt;&amp;nbsp;&lt;font&gt;연합뉴스&lt;/font&gt;</description>
<source url="https://www.yna.co.kr">연합뉴스</source></item>
<item><title>국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대 - 다른매체</title>
<link>https://news.google.com/rss/articles/DEF?oc=5</link><pubDate>Fri, 04 Dec 2026 17:12:00 GMT</pubDate>
<source url="https://x.com">다른매체</source></item>
</channel></rss>""".encode()

INVESTING = b"""<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>
<item><title>Gold Falls 2.7% as Dollar Hits 21-Month High</title><pubDate>2026-12-05 00:12:22</pubDate>
<author>Reuters</author><link>https://www.investing.com/news/a-1?utm_source=rss</link></item></channel></rss>"""

YNA = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><item>
<title><![CDATA[뉴욕증시, 나스닥 2.4% 급락]]></title><link>https://www.yna.co.kr/view/AKR1</link>
<pubDate>Sun, 6 Dec 2026 09:04:56 +0900</pubDate><dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/">홍길동</dc:creator>
<description><![CDATA[(뉴욕=연합뉴스) 홍길동 특파원 = 뉴욕증시가 엔비디아 충격에 하락했다.]]></description></item></channel></rss>""".encode()

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Oil jumps</title>
<link rel="alternate" href="https://ex.com/a"/><updated>2026-12-05T10:00:00Z</updated><summary>Crude rose 3%.</summary>
<author><name>Ex</name></author></entry></feed>"""


# ------------------------------------------------------------ 수집·정규화
def test_google_item_fields_and_publisher_strip():
    it = c.parse_feed(GOOGLE, "Google News", NOW)[0]
    assert it["title"] == "국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대"
    assert it["source"] == "연합뉴스" and it["feed"] == "Google News"
    assert it["published_utc"] == "2026-12-04T17:11:50Z" and it["time_guessed"] == 0
    assert it["summary"] == ""                                       # 설명 = 제목이면 비움
    assert it["link_key"] == "https://news.google.com/rss/articles/ABC"   # oc 파라미터 제거
    assert len(it["id"]) == 16


def test_investing_naive_time_is_utc_and_tracking_removed():
    it = c.parse_feed(INVESTING, "Investing.com", NOW)[0]
    assert it["published_utc"] == "2026-12-05T00:12:22Z"
    assert it["source"] == "Investing.com · Reuters"
    assert "utm_source" not in it["link_key"]


def test_yonhap_kst_to_utc_and_byline_removed():
    it = c.parse_feed(YNA, "연합뉴스", NOW)[0]
    assert it["published_utc"] == "2026-12-06T00:04:56Z"               # +0900 → UTC
    assert it["summary"] == "뉴욕증시가 엔비디아 충격에 하락했다."
    assert to_kst(it["published_utc"]) == "2026-12-06 09:04 KST"


def test_atom_feed():
    it = c.parse_feed(ATOM, "Ex", NOW)[0]
    assert (it["title"], it["link"], it["published_utc"], it["summary"]) == \
        ("Oil jumps", "https://ex.com/a", "2026-12-05T10:00:00Z", "Crude rose 3%.")


def test_missing_time_uses_fetch_time_and_flags_it():
    x = b'<rss><channel><item><title>No time here at all</title><link>https://a.com/x</link></item></channel></rss>'
    it = c.parse_feed(x, "X", NOW)[0]
    assert it["published_utc"] == iso(NOW) and it["time_guessed"] == 1


def test_entity_declarations_rejected():
    bomb = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel></channel></rss>'
    with pytest.raises(c.FeedError):
        c.parse_feed(bomb, "X", NOW)


def test_collect_dedups_same_title_across_publishers_and_survives_failures():
    feeds = {"g": GOOGLE, "i": INVESTING}

    def fake(url):
        if url == "bad":
            raise TimeoutError("timeout")
        return feeds[url]
    items, errors = c.collect([{"name": "Google News", "url": "g"}, {"name": "Investing.com", "url": "i"},
                               {"name": "Bad", "url": "bad"}], fetcher=fake)
    titles = [i["title"] for i in items]
    assert titles.count("국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대") == 1   # 같은 제목 한 번만
    assert len(errors) == 1 and "TimeoutError" in errors[0]
    assert [i["published_utc"] for i in items] == sorted([i["published_utc"] for i in items], reverse=True)


# ------------------------------------------------------------ 저장소
def test_store_dedup_by_link_and_title_and_latest_order(tmp_path):
    st = Store(tmp_path / "n.db")
    items = c.parse_feed(INVESTING, "Investing.com", NOW) + c.parse_feed(YNA, "연합뉴스", NOW)
    assert st.add(items) == 2
    assert st.add(items) == 0                                         # 같은 링크
    same_title = dict(items[0], id="zz", link="https://other.com/x", link_key="https://other.com/x")
    assert st.add([same_title]) == 0                                  # 같은 제목
    assert [r["feed"] for r in st.latest(10)] == ["연합뉴스", "Investing.com"]   # 최신순
    st.close()


# ------------------------------------------------------------ 점수
def item(title, summary="", hours_ago=1, id_=None):
    t = iso(NOW - timedelta(hours=hours_ago))
    return {"id": id_ or title[:16], "title": title, "summary": summary, "link": "https://x/" + title[:8],
            "source": "S", "published_utc": t}


def test_keyword_score_direction_and_price_move():
    s = scorer.keyword_score(item("국제유가, 美 고용 감소에 이틀째 하락…브렌트유 91달러대"))
    assert s["instruments"]["OIL"] < 0 and s["price_move"] == 1
    up = scorer.keyword_score(item("Nasdaq jumps 2% to record high"))
    assert up["instruments"]["NASDAQ"] > 0


@pytest.mark.parametrize("text,code", [
    ("Soybean futures climb on China demand", "SOY"), ("미국산 대두 수출 증가", "SOY"),
    ("Silver crashes 6%", "SILVER"), ("국제 은값 급등", "SILVER"),
    ("Natural gas prices jump on cold weather", "NATGAS"), ("유럽 천연가스 가격 하락", "NATGAS"), ("LNG 수입 늘어", "NATGAS")])
def test_new_instruments_matched(text, code):
    assert code in lx.instruments_in(text)


def test_silver_not_matched_by_korean_particle():
    assert "SILVER" not in lx.instruments_in("금은 가격이 올랐다")          # '금은'의 '은'은 조사
    assert "SILVER" not in lx.instruments_in("시장은 시세 변동")


@pytest.mark.parametrize("text,codes", [
    ("미 국채 2년물 금리 4.1%로 상승", {"UST2"}),
    ("美 국채 10년물 금리 급등", {"UST10"}),
    ("10-year Treasury yield climbs to 4.6%", {"UST10"}),
    ("Two-year yield falls after weak jobs data", {"UST2"}),
    ("Treasury yields rise as Fed signals patience", {"UST10"}),
])
def test_treasury_matching(text, codes):
    assert codes <= set(lx.instruments_in(text))


def test_treasury_secretary_is_not_bond_news():
    assert not {"UST2", "UST10"} & set(lx.instruments_in("Treasury Secretary meets Chinese officials"))
    assert "UST2" not in lx.instruments_in("국고채 2년물 발행")                   # 한국 국채


def test_yield_up_means_bond_futures_down():
    s = scorer.keyword_score(item("美 국채 10년물 금리 4.6%로 급등"))
    assert s["instruments"]["UST10"] < 0                                         # 금리↑ = 가격↓
    s = scorer.keyword_score(item("Two-year yield falls 10 bps after weak jobs data"))
    assert s["instruments"]["UST2"] > 0                                          # 금리↓ = 가격↑
    s = scorer.keyword_score(item("Treasury prices rise as investors seek safety"))
    assert s["instruments"]["UST10"] > 0                                         # 가격으로 말하면 그대로
    s = scorer.keyword_score(item("Nasdaq falls as 10-year Treasury yield jumps"))   # 주식 쪽은 뒤집지 않음
    assert s["instruments"]["NASDAQ"] == -s["instruments"]["UST10"]


def test_claude_prompt_mentions_yield_inversion():
    assert "opposite" in scorer.SYSTEM and "UST10" in scorer.SYSTEM


def test_treasury_rows_before_dollar_and_have_symbols():
    assert lx.GROUP["UST2"] == lx.GROUP["UST5"] == lx.GROUP["UST10"] == "채권"
    import prices
    assert (prices.SYMBOLS["UST2"], prices.SYMBOLS["UST5"], prices.SYMBOLS["UST10"]) == ("ZT=F", "ZF=F", "ZN=F")
    assert set(prices.SYMBOLS) == set(lx.CODES)


def test_five_year_and_europe():
    assert "UST5" in lx.instruments_in("미 국채 5년물 금리 하락")
    assert "UST5" in lx.instruments_in("Five-year yield slips")
    assert scorer.keyword_score(item("5-year Treasury yield jumps 8 bps"))["instruments"]["UST5"] < 0
    for t in ("유럽증시, ECB 회의 앞두고 상승", "Euro Stoxx 50 hits record", "European stocks slide", "DAX falls 1%",
              "STOXX 600 edges higher"):
        assert "STOXX" in lx.instruments_in(t), t
    assert "STOXX" not in lx.instruments_in("유로화 약세")
    assert lx.CODES[:4] == ["NASDAQ", "SPX", "STOXX", "NIKKEI"]


def test_new_rows_order():
    assert [lx.GROUP[c] for c in ("JPY", "SOY", "SILVER", "NATGAS")] == ["외환", "상품", "상품", "상품"]


@pytest.mark.parametrize("text", ["상하이종합지수 1% 상승", "중국증시, 부양책 기대에 반등", "Shanghai Composite closes higher",
                                  "China stocks rally on stimulus", "CSI 300 slips", "중국 경제 둔화 우려",
                                  "China's economy grew 4.8%", "A주 외국인 매수"])
def test_china_index_matches_mainland_news(text):
    assert "CHINA" in lx.instruments_in(text)


def test_hong_kong_index_replaced_by_china():
    assert "HSI" not in lx.CODES and lx.CODES[4] == "CHINA" and lx.GROUP["CHINA"] == "주가지수"
    assert "CHINA" not in lx.instruments_in("항셍지수 2% 하락")                 # 홍콩 지수 기사는 더 이상 묶지 않음
    import prices
    assert prices.SYMBOLS["CHINA"] == "000001.SS"


def test_wheat_does_not_match_random_korean_mil():
    assert "WHEAT" not in lx.instruments_in("비밀 협상 밀집 지역")
    assert "WHEAT" in lx.instruments_in("국제 밀 가격 급등")


def scored(title, inst, sentiment=0, move=0, hours_ago=1, id_=None):
    d = item(title, hours_ago=hours_ago, id_=id_)
    d.update(instruments=inst, sentiment=sentiment, price_move=move, reason="근거:" + title, method="keyword")
    return d


def test_aggregate_buy_sell_hold_keyfactor_and_window():
    items = [scored(f"oil up {i}", {"OIL": 80}, move=1, id_=f"o{i}") for i in range(4)] + \
            [scored("gold slump big", {"GOLD": -90}, move=1, id_="g1"), scored("gold slump again", {"GOLD": -70}, id_="g2"),
             scored("gold fell more", {"GOLD": -80}, move=1, id_="g3"),
             scored("old nasdaq", {"NASDAQ": 90}, hours_ago=60, id_="n1")]
    rows = {r["code"]: r for r in scorer.aggregate(items, now=NOW)}
    assert rows["OIL"]["action"] == "buy" and rows["OIL"]["score"] >= 30
    assert rows["GOLD"]["action"] == "sell" and rows["GOLD"]["key_factor"] == "gold slump big"
    assert rows["GOLD"]["reason"] == "근거:gold slump big"
    assert rows["NASDAQ"]["action"] == "hold" and rows["NASDAQ"]["reason"] == "관련 뉴스 없음"   # 48시간 밖
    assert [r["code"] for r in scorer.aggregate(items, now=NOW)] == lx.CODES


def test_single_weak_item_stays_hold_low_confidence():
    rows = {r["code"]: r for r in scorer.aggregate([scored("corn edges up", {"CORN": 40}, hours_ago=20)], now=NOW)}
    assert rows["CORN"]["action"] == "hold" and rows["CORN"]["confidence"] < 30


def test_conflicting_news_lower_confidence():
    agree = [scored(f"a{i}", {"OIL": 70}, id_=f"a{i}") for i in range(4)]
    mixed = [scored(f"m{i}", {"OIL": 70 if i % 2 else -70}, id_=f"m{i}") for i in range(4)]
    ca = scorer.aggregate(agree, now=NOW)[lx.CODES.index("OIL")]["confidence"]
    cm = scorer.aggregate(mixed, now=NOW)[lx.CODES.index("OIL")]["confidence"]
    assert ca > cm


# ------------------------------------------------------------ Claude 점수 (가짜 클라이언트)
class FakeClient:
    def __init__(self, payload=None, refuse=False):
        self.payload, self.refuse, self.calls = payload, refuse, []
        self.beta = NS(messages=NS(create=self._create))
        self.messages = NS(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.refuse:
            return NS(stop_reason="refusal", content=[])
        return NS(stop_reason="end_turn", content=[NS(type="text", text=json.dumps(self.payload))])


def test_claude_scores_parse_clamp_and_missing_item_fallback():
    pytest.importorskip("anthropic")
    a, b = item("Iran tension lifts crude", id_="A"), item("Nasdaq jumps 2%", id_="B")
    payload = {"items": [
        {"id": "A", "sentiment": -30, "price_move": False, "instruments": [{"code": "OIL", "score": 150}],
         "reason": "공급 우려"}]}                                       # B는 응답에서 빠짐
    fc = FakeClient(payload)
    rows, warns = scorer.claude_scores([a, b], client=fc)
    ra, rb = rows
    assert ra["method"] == "claude" and ra["instruments"] == {"OIL": 100} and ra["reason"] == "공급 우려"
    assert rb["method"] == "keyword" and rb["instruments"]["NASDAQ"] > 0
    assert "place" not in fc.calls[0]["output_config"]["format"]["schema"]["properties"]["items"]["items"]["properties"]
    req = fc.calls[0]
    assert req["model"] == "claude-opus-5-5" and req["output_config"]["format"]["type"] == "json_schema"
    assert req["fallbacks"] == "default"


def test_claude_refusal_falls_back_to_keyword():
    pytest.importorskip("anthropic")
    rows, _ = scorer.claude_scores([item("Nasdaq jumps 2%", id_="A")], client=FakeClient(refuse=True))
    assert rows[0]["method"] == "keyword" and rows[0]["instruments"]["NASDAQ"] > 0


# ------------------------------------------------------------ 대시보드
def test_dashboard_no_globe_and_script_safe():
    items = [scored("</script><b>x", {"OIL": 50}, sentiment=40), scored("plain", {}, sentiment=-40)]
    data = dashboard.build_data(items, scorer.aggregate(items, now=NOW), "keyword")
    assert "pins" not in data and len(data["news"]) == 1                      # 종목과 무관한 기사는 목록에서 뺌
    assert data["total"] == 2 and data["unrelated"] == 1
    html = dashboard.render(data)
    assert "</script><b>" not in html and "<\\/script>" in html
    assert "globe" not in html.lower() and "unpkg" not in html                # 외부 라이브러리 없음


def test_clear_scores_only_method_and_window(tmp_path):
    st = Store(tmp_path / "n.db")
    st.add(c.parse_feed(INVESTING, "Investing.com", NOW) + c.parse_feed(YNA, "연합뉴스", NOW))
    a, b = st.latest(2)                                   # b = Investing (12-05), a = 연합 (12-06)
    st.save_scores([scorer.keyword_score(a), dict(scorer.keyword_score(b), method="claude")])
    assert st.clear_scores("keyword", "2026-12-01T00:00:00Z") == 1
    assert [r["method"] for r in st.latest(2)] == [None, "claude"]
    st.close()


def test_store_works_with_db_created_by_globe_version(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE scores (news_id TEXT PRIMARY KEY, method TEXT NOT NULL, scored_utc TEXT NOT NULL,"
                      " sentiment INTEGER NOT NULL, price_move INTEGER NOT NULL, instruments TEXT NOT NULL,"
                      " place TEXT NOT NULL DEFAULT '', lat REAL, lon REAL, reason TEXT NOT NULL DEFAULT '');")
    con.close()
    st = Store(db)
    st.add(c.parse_feed(INVESTING, "Investing.com", NOW))
    it = st.latest(1)[0]
    st.save_scores([scorer.keyword_score(it)])
    assert st.latest(1)[0]["method"] == "keyword"
    st.close()


def test_table_grouped_equity_fx_bonds_commodities():
    assert [g for g, _ in lx.GROUPS] == ["주가지수", "외환", "채권", "상품"]
    seen = []
    for c in lx.CODES:                                    # 분류가 섞이지 않고 이어서 나온다
        if not seen or seen[-1] != lx.GROUP[c]:
            seen.append(lx.GROUP[c])
    assert seen == ["주가지수", "외환", "채권", "상품"]
    rows = scorer.aggregate([], now=NOW)
    assert [r["group"] for r in rows][:1] == ["주가지수"] and rows[-1]["group"] == "상품"


def test_dashboard_and_newsletter_show_group_headers():
    import newsletter as nl
    rows = scorer.aggregate([], now=NOW)
    html = dashboard.render(dashboard.build_data([], rows, "keyword"))
    assert "tr.group" in html and "lastGroup" in html
    d = nl.build([], datetime(2026, 11, 30, tzinfo=timezone(timedelta(hours=9))),
                 datetime(2026, 12, 7, tzinfo=timezone(timedelta(hours=9))))
    h = nl.render_html(d)
    assert h.index(">주가지수<") < h.index(">외환<") < h.index(">채권<") < h.index(">상품<")
    assert "<채권>" in nl.render_text(d)


@pytest.mark.parametrize("text,code", [
    ("마운자로 일본내 처방 절차 '제각각'…안전성 문제 대두", "SOY"), ("경기침체 우려 대두 하락 마감", "SOY"),
    ("AI 거품론이 대두되며 증시 흔들", "SOY"), ("대두된 책임론", "SOY"),
    ("'빅스텝 언급' 美연준 월러", "VIX"),
    ("1 ProShares Ultra VIX Short-Term Futures ETF (bStocks Tokenized ETF) converts to 0.04 Binance Coin", "VIX"),
    ("서부발전, 구미천연가스발전소 토목건축기술대상 최우수상", "NATGAS"), ("천연가스 버스 도입 확대", "NATGAS"),
    ("조선사, LNG 운반선 2척 수주", "NATGAS")])
def test_lookalike_words_not_matched(text, code):
    assert code not in lx.instruments_in(text)


@pytest.mark.parametrize("text,code", [
    ("대두 가격 급등", "SOY"), ("대두, 상승 마감", "SOY"), ("옥수수·대두 동반 하락", "SOY"), ("중국, 미국산 대두 구매 재개", "SOY"),
    ("대두유 선물 강세", "SOY"), ("대두박 수입 증가", "SOY"), ("Soybean oil futures rebound", "SOY"),
    ("빅스 지수 급등", "VIX"), ("빅스, 20선 돌파", "VIX"), ("VIX jumps 18%", "VIX"),
    ("발전소 수요에 천연가스 가격 급등", "NATGAS"), ("액화천연가스 수출 증가", "NATGAS"), ("LNG 유입 확대", "NATGAS")])
def test_real_commodity_news_still_matched(text, code):
    assert code in lx.instruments_in(text)


def test_confidence_counts_only_directional_news():
    oil = lx.CODES.index("OIL")
    neutral = [scored(f"oil event {i}", {"OIL": 0}, hours_ago=1) for i in range(6)]
    row = scorer.aggregate(neutral, now=NOW)[oil]
    assert row["score"] == 0 and row["confidence"] == 0 and row["action"] == "hold"   # 방향 없는 기사만 = 근거 없음
    one = [scored("crude slips", {"OIL": -60}, hours_ago=1)]
    alone, mixed = scorer.aggregate(one, now=NOW)[oil], scorer.aggregate(one + neutral, now=NOW)[oil]
    assert mixed["confidence"] == alone["confidence"] > 0                              # 방향 없는 기사가 신뢰도를 올리지 않음
    assert abs(mixed["score"]) < 60                                                    # 점수는 전체 기사 평균 그대로


@pytest.mark.parametrize("title", [
    "Dax Martin", "Dax Shepard recalls he split his lip open at Christmas", "Dax Noles, Purdue Boilermakers",
    "Dax Hill ties Bengals franchise record, earns NFL honor", "FC Grenoble Rugby - Le FCG s'incline à Dax",
    "Index Price", "CSI 300 Index(000300) Stock Price Today | Quotes & News", "Pi Network Price Today | Live PI Price, Chart & Market Data",
    "LLS (Argus) vs. WTI Financial Futures (May 2032) Trade Ideas — NYMEX:AWJK2032",
    "RBOB Gasoline Bullet Futures (Jun 2029) Chart & Price — NYMEX:RTM2029",
    "Deka EURO STOXX 50 UCITS ETF (EL4BD.XC) Seasonal Returns Chart - Yahoo Finance",
    "US Dollar Index (DX-Y.NYB) charts, data and news", "Crude Oil Feb 27 (CL=F) stock price, news, quote and history",
    "DAX Index Jun 2029 Overview (DAXM29)", "Corn TAS Futures,Mar-2027 (ZCTH27.CBT)",
    "Henry Hub Natural Gas Indicators | RSI, Moving Averages & Strength vs BTC"])
def test_noise_titles(title):
    assert lx.is_noise(title)


@pytest.mark.parametrize("title", [
    "Dax edges cautiously higher", "DAX starts little changed on witching day", "DAX-FLASH: Barely changed, recovery stalls",
    "Dax-Future wenig verändert - Euro etwas fester", "MÄRKTE-Dax schließt 1,2 Prozent höher bei 25.464 Punkten",
    "Germany stocks higher at close of trade; DAX up 1.21%", "How Will the Euro and Dax Fare in 2027?", "독일 DAX 지수 하락",
    "dax daily outlook fri 11 dec right below resistance"])
def test_dax_index_news_kept(title):
    assert not lx.is_noise(title) and "STOXX" in lx.instruments_in(title)


@pytest.mark.parametrize("title", [
    "Gold price today: Will precious metal prices fall further as US dollar strengthens",
    "Nasdaq futures fall as Micron earnings disappoint investors (SPX)", "Expand Energy (EXE) Stock May Be A Bargain",
    "Chip maker shares jump 5% (688347.SH)", "Corn bids mostly flat to higher as futures mixed"])
def test_real_news_not_noise(title):
    assert not lx.is_noise(title)


def test_dashboard_marks_directed_news():
    items = [scored("up", {"OIL": 50}), scored("flat", {"OIL": 0, "GOLD": 0}), scored("none", {}), dict(scored("raw", {}), instruments=None)]
    data = dashboard.build_data(items, scorer.aggregate(items, now=NOW), "keyword")
    assert [(n["title"], n["directed"]) for n in data["news"]] == [("up", True), ("flat", False)]
    assert data["news"][0]["inst"] == [["오일", 50]] and data["unrelated"] == 2


@pytest.mark.parametrize("text,code,sign", [
    ("국제 유가 하루만에 4% 넘게 치솟아… 이란의 유조선 8척 공격에 공급 우려", "OIL", 1),
    ("국제유가, 공급 과잉 우려에 하락세", "OIL", -1), ("국제유가 공급과잉 우려", "OIL", -1),
    ("[속보] 국제유가 혼조⋯WTI 0.32%↓", "OIL", -1), ("원달러 환율 1344.8원 마감…WTI 4.05%↑, 국제 금 2.63%↑", "GOLD", 1),
    ("뉴욕증시, 미중 반도체 갈등 완화 기대…나스닥 1.9%↑", "NASDAQ", 1),
    ("European Closes: Euro Stoxx 50 +1.12% at 6,119, DAX 40 +1.21% at 25,479", "STOXX", 1),
    ("국제유가 4개월 만에 최저", "OIL", -1), ("Gold Slips For A Second Week As Rate Hike Bets Build", "GOLD", -1),
    ("Wheat Falling as Ceasefire News Weighs on Futures", "WHEAT", -1), ("브렌트유 90달러 돌파", "OIL", 1),
    ("The US treasury yields have risen further sharply", "UST10", -1),
    ("국제유가 100달러 도달 확률 93%…하루 새 20%p↑", "OIL", 0), ("S&P 500 futures ease as rising yields test risk appetite", "SPX", 0),
    ("원유 선물 최저 수수료 이벤트", "OIL", 0)])
def test_direction_words(text, code, sign):
    v = scorer.keyword_score(item(text))["instruments"][code]
    assert (v > 0) - (v < 0) == sign


def test_crypto_removed_from_instruments_and_news():
    import json
    import prices
    assert "BTC" not in lx.CODES and "BTC" not in prices.SYMBOLS and len(lx.CODES) == 19
    for t in ("비트코인(BTC) 3.24% 상승", "Bitcoin falls as Wall Street sinks", "일본은행 금리 1.5%…비트코인 진짜 위험은 '엔화 강세'",
              "Prediction: Could Stellar (XLM) Reach $10 Before XRP (Ripple)?", "테더, 금값 추락에 준비금 우려"):
        assert lx.is_noise(t), t
    for t in ("일본은행 금리 인상에 엔화 강세", "Gold falls 1.7% to $3,730 an ounce", "코스피 하락에 원화 약세, 달러 강세"):
        assert not lx.is_noise(t), t
    urls = " ".join(x["url"] for x in json.loads((Path(c.__file__).parent / "sources.json").read_text(encoding="utf-8")))
    assert "BTC" not in urls and "bitcoin" not in urls.lower() and "%EB%B9%84%ED%8A%B8" not in urls


def test_dashboard_this_week(tmp_path, monkeypatch):
    import news
    monkeypatch.setattr(news, "HERE", tmp_path)
    monkeypatch.setattr(news, "ma_data", lambda: {})
    monkeypatch.setattr(news, "utc_now", lambda: NOW)
    start = news.week_start(NOW)
    st = Store(tmp_path / "n.db")
    def add(title, when):
        st.add([{"id": title, "title": title, "link": "https://x/" + title, "link_key": title, "title_key": title, "published_utc": iso(when),
                 "source": "S", "feed": "F", "summary": "", "fetched_utc": iso(NOW), "time_guessed": 0}])
    add("Oil prices jump 5%", start + timedelta(minutes=1))
    add("Gold falls 2%", start - timedelta(minutes=1))                            # 지난주
    st.save_scores([scorer.keyword_score(x) for x in st.latest(10)])
    news.cmd_dashboard(st, NS(this_week=True))
    st.close()
    html = (tmp_path / "output" / "dashboard_week.html").read_text(encoding="utf-8")
    assert "Oil prices jump 5%" in html and "Gold falls" not in html and "이번 주(" in html
    assert not (tmp_path / "output" / "dashboard.html").exists()
