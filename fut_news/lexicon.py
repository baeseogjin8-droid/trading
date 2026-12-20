"""종목·감성 사전 (네트워크 없음).

- INSTRUMENTS: 표의 행 순서 (주가지수 → 외환 → 채권 → 상품). 종목을 추가하면 GROUPS에도 넣는다.
- 점수 방향: +면 그 종목 '가격'이 오를 쪽, −면 내릴 쪽 (빅스도 VIX 지수 자체의 방향).
"""
from __future__ import annotations

import re

# '대두'는 '문제가 떠오르다'(안전성 문제 대두, 우려 대두)로도 쓰여, 곡물 문맥일 때만 인정한다
_SOY_KO = (
    r"대두(?:유|박)(?![가-힣]{2})"
    r"|(?<!우려 )(?<!문제 )(?<!이슈 )(?<!가능성 )(?<!론 )(?<!설 )"
    r"대두(?:는|가|도)?,? ?(?:가격|선물|값|시세|수출|수입|생산|재배|작황|수확|재고|수요|공급|농가|구매|매입|관세|급등|급락|상승|하락|강세|약세|반등)"
    r"|(?:옥수수|소맥|밀|원당|커피|면화)(?:[·,/]| 및 |와 |과 | ) ?대두|대두(?:[·,/]| 및 |와 ) ?(?:옥수수|소맥|밀|원당|커피|면화)"
    r"|(?:미국산|브라질산|아르헨티나산|국제|시카고|CBOT) ?대두"
)

# (코드, 표시 이름, 관련 기사 판별 정규식 — 대소문자 무시)
INSTRUMENTS: list[tuple[str, str, str]] = [
    # ---- 주가지수
    ("NASDAQ", "나스닥", r"나스닥|nasdaq|\bNQ\b|기술주|tech stocks?"),
    ("SPX", "S&P", r"S&P|에스앤피|뉴욕증시|미국 증시|월가|wall street|\bdow\b|다우"),
    ("STOXX", "유로스톡스50", r"유로스톡스|유로 스톡스|euro ?stoxx|\bstoxx(?: ?50| ?600)?\b|유럽 ?증시|european (?:stocks|shares|equities|markets?)|\bDAX\b|닥스|CAC ?40|FTSE ?100"),
    ("NIKKEI", "니케이", r"니케이|닛케이|nikkei|일본 증시|도쿄증시|topix"),
    ("CHINA", "중국(상하이종합)", r"상하이종합|상해종합|상하이 ?증시|상하이지수|shanghai composite|\bSSE\b|CSI ?300|선전 ?(?:성분|증시)|shenzhen|중국 ?증시|china(?:'s)? stocks?|chinese (?:stocks|shares|equities)|A주|a-shares|중국 ?경제|china'?s economy|chinese economy|중국 (?:GDP|PMI|경기|부양책)|china (?:gdp|pmi|stimulus)"),
    ("VIX", "빅스", r"\bVIX\b(?!.*tokenized)|빅스(?!텝|비)|변동성 ?지수|volatility index|공포 ?지수"),
    # ---- 외환
    ("DXY", "달러인덱스", r"달러인덱스|달러 인덱스|dollar index|\bDXY\b|달러화|달러 강세|달러 약세|greenback|\bdollar\b|강달러|약달러"),
    ("EUR", "유로화", r"유로화|유로존|\beuro\b|EUR/USD|\bECB\b|유럽중앙은행|eurozone"),
    ("JPY", "엔화", r"엔화|엔저|엔고|\byen\b|USD/JPY|\bBOJ\b|일본은행|bank of japan"),
    # ---- 채권
    ("UST2", "미국채 2년", r"(?:미|美|미국) ?(?:국채 )?2년물|2년 ?만기 (?:미|美|미국) ?국채|\b2-year (?:treasury|note|yield)|two-year (?:treasury|note|yield)|\bZT\b|short-term treasur"),
    ("UST5", "미국채 5년", r"(?:미|美|미국) ?(?:국채 )?5년물|5년 ?만기 (?:미|美|미국) ?국채|\b5-year (?:treasury|note|yield)|five-year (?:treasury|note|yield)|\bZF\b"),
    ("UST10", "미국채 10년", r"(?:미|美|미국) ?(?:국채 )?10년물|10년 ?만기 (?:미|美|미국) ?국채|\b10-year (?:treasury|note|yield)|ten-year (?:treasury|note|yield)|\bZN\b|(?:미|美|미국) ?국채|treasury yields?|treasuries|treasury (?:notes?|bonds?|prices?)|\bT-?notes?\b|bond yields?|long-term treasur"),
    # ---- 상품
    ("GOLD", "골드", r"금값|금 가격|금 선물|국제 금|금 시세|\bgold\b|bullion|귀금속"),
    ("SILVER", "실버", r"(?:^|\s)은(?:값| 가격| 선물| 시세)|국제 은|\bsilver\b"),
    ("OIL", "오일", r"유가|원유|\boil\b|crude|\bWTI\b|brent|브렌트|\bOPEC\b|석유"),
    ("NATGAS", "천연가스", r"천연가스(?! ?(?:복합|열병합|발전소|버스|충전소))|natural gas|\bnat ?gas\b|\bLNG\b(?! ?(?:복합|열병합|발전소|버스|충전소|운반선|선박))|henry hub|헨리허브"),
    ("CORN", "옥수수", r"옥수수|\bcorn\b"),
    ("WHEAT", "밀", r"소맥|밀가루|밀 (?:가격|선물|값|수출|수입|생산)|국제 밀|\bwheat\b"),
    ("SOY", "대두", _SOY_KO + r"|콩 (?:가격|선물|값|수출|수입)|soybeans?|\bsoy(?:meal|oil|bean)?\b"),
]
CODES = [c for c, _, _ in INSTRUMENTS]
# 표의 분류 (주가지수 → 외환 → 채권 → 상품). 빅스는 주가지수 변동성이라 주가지수에 둔다.
GROUPS: list[tuple[str, list[str]]] = [
    ('주가지수', ['NASDAQ', 'SPX', 'STOXX', 'NIKKEI', 'CHINA', 'VIX']),
    ('외환', ['DXY', 'EUR', 'JPY']),
    ('채권', ['UST2', 'UST5', 'UST10']),
    ('상품', ['GOLD', 'SILVER', 'OIL', 'NATGAS', 'CORN', 'WHEAT', 'SOY']),
]
GROUP = {c: g for g, cs in GROUPS for c in cs}
assert CODES == [c for _, cs in GROUPS for c in cs], "INSTRUMENTS 순서와 GROUPS가 다릅니다"
# 금리(수익률)로 말하는 종목: '금리 상승' = 선물 가격 하락 → 키워드 점수의 부호를 뒤집는다
YIELD_QUOTED = {"UST2", "UST5", "UST10"}
_YIELD = re.compile(r"금리|수익률|\byields?\b", re.I)
_BOND_PRICE = re.compile(r"(?:국채|채권) ?(?:가격|값)|bond prices?|treasury prices?|note prices?", re.I)


def speaks_in_yield(text: str) -> bool:
    """기사가 가격이 아니라 금리 기준으로 쓰였는지."""
    return bool(_YIELD.search(text)) and not _BOND_PRICE.search(text)
NAMES = {c: n for c, n, _ in INSTRUMENTS}
_INST_RE = {c: re.compile(p, re.I) for c, _, p in INSTRUMENTS}

POS = r"상승|급등|강세|반등|최고치|사상 최고|호조|랠리|오름세|올라|뛰었|뛰며|치솟|솟구|폭등|[\d,만천]+ ?달러(?:선)? ?(?:돌파|탈환|회복)|\brises?\b|\brose\b|\brisen\b|\brising\b(?! (?:treasury |bond |interest )?(?:yields?|rates?))|\badvanc(?:e|es|ed)\b|\bgains?\b|\bgained\b|surg|jump|rall|record high|climb|\bhigher\b|soar|rebound"
NEG = r"하락|급락|약세|폭락|우려|최저(?!가|임금|시급| ?수수료)|부진|내림세|내리막|떨어|밀렸|추락|곤두박질|(?:평가|미실현) ?손실|\bfalls?\b|\bfell\b|\bfallen\b|\bfalling\b(?! (?:treasury |bond |interest )?(?:yields?|rates?))|\bslips?\b|\bslipped\b|\bcrash(?:es|ed)?\b|drop|slump|plung|declin|slid|tumbl|\blower\b|fears?\b|recession|sell-?off|sink|\bsank\b"
_POS, _NEG = re.compile(POS, re.I), re.compile(NEG, re.I)
# 가격 변동을 설명하는 기사: 퍼센트/포인트 수치 또는 '…% 상승' 류
_MOVE = re.compile(r"\d+(?:\.\d+)?\s?(?:%|퍼센트|포인트|bp\b|달러|센트)|\bpercent\b|\bpts?\b", re.I)


# DAX는 사람 이름(Dax Shepard)·프랑스 도시로도 쓰여, 시장을 뜻하는 말이 함께 있을 때만 지수로 본다
_DAX = re.compile(r"\bdax\b|닥스", re.I)
_DAX_MARKET = re.compile(
    r"\bdax\b[\s\-]*(?:30|40|index|futures?|flash|falls?|rises?|drops?|gains?|climbs?|slips?|closes?|opens?|edges?|extends?|starts?)\b"
    r"|\b(?:stocks?|shares|markets?|index|futures?|frankfurt|german[y]?|european?|euro|ftse|cac|ecb|etf|percent|prozent|punkten|points|"
    r"higher|lower|little changed|forecasts?|outlook|resistance|rally|bourses?)\b"
    r"|\d\s?%|증시|지수|주가|선물|유럽|독일|상승|하락|급등|급락|강세|약세|마감", re.I)

# 뉴스가 아니라 시세·차트·종목 정보 페이지인 제목 (Google News 검색에 섞여 들어옴)
_QUOTE_PAGE = re.compile(
    r"\btrade ideas\s+—|\bchart & price\s+—|\bseasonal returns chart\b|\bcharts, data and news\b|\binteractive stock chart\b"
    r"|\bstock price, news\b|\bprice, chart & news\b|\blatest stock news (?:&|and) headlines\b"
    r"|\bprice(?: \([^)]*\))? today \||\blive price, market cap\b|\boverview \([a-z0-9]+\)$|\bprice and holdings$"
    r"|\banalyst insights, price targets\b|\bindicators \| rsi\b|\bforum and discussion$|\bfutures chart$|^index price$"
    r"|\btokenized etf\) converts to\b|^news by .+ on tradingview,|^technical analysis of .+\([a-z]+:[a-z0-9]+\)$", re.I)
# 끝이 거래소 티커로 끝나고 방향 표현이 없는 제목: 'Corn TAS Futures,Mar-2027 (ZCTH27.CBT)'
_TICKER_END = re.compile(r"\([A-Z0-9^=\-]+\.[A-Z]{1,3}\)(?: - Yahoo Finance)?$")


# 비트코인·암호화폐 기사는 종목에서 제외했으므로 뉴스에서도 뺀다 (다른 종목이 함께 언급돼도 코인 기사로 본다)
_CRYPTO = re.compile(
    r"코인|bitcoin|\bBTC\b|암호화폐|가상 ?자산|가상 ?화폐|crypto|이더리움|ethereum|\bXRP\b|테더|\btether\b|stablecoin|altcoin|dogecoin"
    r"|coinbase|binance|바이낸스|업비트|블록체인|blockchain", re.I)


def instruments_in(text: str) -> list[str]:
    if _DAX.search(text) and not _DAX_MARKET.search(text):
        text = _DAX.sub(" ", text)
    return [c for c in CODES if _INST_RE[c].search(text)]


def is_noise(title: str) -> bool:
    """집계·화면에서 뺄 제목: 암호화폐 기사, 시세/차트 페이지, 시장과 무관한 Dax(인명·지명)."""
    title = title.strip()
    if _CRYPTO.search(title):
        return True
    if _QUOTE_PAGE.search(title) or (_TICKER_END.search(title) and polarity(title) == (0, 0)):
        return True
    return bool(_DAX.search(title)) and not instruments_in(title)


# '공급 우려/차질 우려'는 원자재에는 오히려 상승 재료라 하락 표현으로 세지 않는다 ('공급 과잉 우려'는 그대로 하락)
_SUPPLY_FEAR = re.compile(r"(?:공급|수급) ?(?:차질|부족|중단|불안|감소|축소)? ?우려|\bsupply (?:disruption |shortage |risk )?fears?\b", re.I)
# 화살표·부호: 'WTI 0.32%↓', 'DAX 40 +1.21%'. 한 제목에 다른 종목 수치도 섞이므로 방향 단어가 없을 때만 쓴다.
# '확률 20%p↑'은 가격이 아니라서 제외
_UP = re.compile(r"(?<!%p)(?<!%P)[↑▲]|(?<![\w%])\+\d+(?:\.\d+)?\s?%")
_DOWN = re.compile(r"(?<!%p)(?<!%P)[↓▼]|(?<![\w%])[-−]\d+(?:\.\d+)?\s?%")


def polarity(text: str) -> tuple[int, int]:
    """(상승 표현 수, 하락 표현 수)."""
    text = _SUPPLY_FEAR.sub(" ", text)
    p, n = len(_POS.findall(text)), len(_NEG.findall(text))
    if p == n == 0:
        p, n = len(_UP.findall(text)), len(_DOWN.findall(text))
    return p, n


def is_price_move(text: str) -> bool:
    p, n = polarity(text)
    return bool(_MOVE.search(text)) and (p + n) > 0
