"""종목·감성 사전 (네트워크 없음).

- INSTRUMENTS: 대시보드 표의 행 순서. 빈 행을 더 쓰려면 여기에 (코드, 이름, 정규식)을 추가한다.
- 점수 방향: +면 그 종목 '가격'이 오를 쪽, −면 내릴 쪽 (빅스도 VIX 지수 자체의 방향).
"""
from __future__ import annotations

import re

# (코드, 표시 이름, 관련 기사 판별 정규식 — 대소문자 무시)
INSTRUMENTS: list[tuple[str, str, str]] = [
    ("NASDAQ", "나스닥", r"나스닥|nasdaq|\bNQ\b|기술주|tech stocks?"),
    ("SPX", "S&P", r"S&P|에스앤피|뉴욕증시|미국 증시|월가|wall street|\bdow\b|다우"),
    ("NIKKEI", "니케이", r"니케이|닛케이|nikkei|일본 증시|도쿄증시|topix"),
    ("HSI", "홍콩지수", r"항셍|hang seng|홍콩 증시|홍콩증시|hong kong stocks?|\bHSI\b|중국 증시|H주"),
    ("DXY", "달러인덱스", r"달러인덱스|달러 인덱스|dollar index|\bDXY\b|달러화|달러 강세|달러 약세|greenback|\bdollar\b|강달러|약달러"),
    ("EUR", "유로화", r"유로화|유로존|\beuro\b|EUR/USD|\bECB\b|유럽중앙은행|eurozone"),
    ("JPY", "엔화", r"엔화|엔저|엔고|\byen\b|USD/JPY|\bBOJ\b|일본은행|bank of japan"),
    ("BTC", "비트코인", r"비트코인|bitcoin|\bBTC\b|암호화폐|가상자산|가상화폐|crypto(?:currenc(?:y|ies))?\b"),
    ("SOY", "대두", r"대두|콩 (?:가격|선물|값|수출|수입)|soybeans?|\bsoy(?:meal|oil|bean)?\b"),
    ("SILVER", "실버", r"(?:^|\s)은(?:값| 가격| 선물| 시세)|국제 은|\bsilver\b"),
    ("NATGAS", "천연가스", r"천연가스|natural gas|\bnat ?gas\b|\bLNG\b|henry hub|헨리허브"),
    ("GOLD", "골드", r"금값|금 가격|금 선물|국제 금|금 시세|\bgold\b|bullion|귀금속"),
    ("OIL", "오일", r"유가|원유|\boil\b|crude|\bWTI\b|brent|브렌트|\bOPEC\b|석유"),
    ("VIX", "빅스", r"\bVIX\b|빅스|변동성 ?지수|volatility index|공포 ?지수"),
    ("CORN", "옥수수", r"옥수수|\bcorn\b"),
    ("WHEAT", "밀", r"소맥|밀가루|밀 (?:가격|선물|값|수출|수입|생산)|국제 밀|\bwheat\b"),
]
CODES = [c for c, _, _ in INSTRUMENTS]
NAMES = {c: n for c, n, _ in INSTRUMENTS}
_INST_RE = {c: re.compile(p, re.I) for c, _, p in INSTRUMENTS}

POS = r"상승|급등|강세|반등|최고치|사상 최고|호조|랠리|오름세|올라|뛰었|\brises?\b|\brose\b|\bgains?\b|\bgained\b|surg|jump|rall|record high|climb|\bhigher\b|soar|rebound"
NEG = r"하락|급락|약세|폭락|우려|최저치|부진|내림세|떨어|밀렸|\bfalls?\b|\bfell\b|drop|slump|plung|declin|slid|tumbl|\blower\b|fears?\b|recession|sell-?off|sink|\bsank\b"
_POS, _NEG = re.compile(POS, re.I), re.compile(NEG, re.I)
# 가격 변동을 설명하는 기사: 퍼센트/포인트 수치 또는 '…% 상승' 류
_MOVE = re.compile(r"\d+(?:\.\d+)?\s?(?:%|퍼센트|포인트|bp\b|달러|센트)|\bpercent\b|\bpts?\b", re.I)


def instruments_in(text: str) -> list[str]:
    return [c for c in CODES if _INST_RE[c].search(text)]


def polarity(text: str) -> tuple[int, int]:
    return len(_POS.findall(text)), len(_NEG.findall(text))


def is_price_move(text: str) -> bool:
    p, n = polarity(text)
    return bool(_MOVE.search(text)) and (p + n) > 0
