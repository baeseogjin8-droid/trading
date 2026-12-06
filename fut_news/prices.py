"""종목별 일봉(Yahoo Finance) → 종가 기준 20일선/55일선 교차 판단 (표준 라이브러리만).

- 해외선물 기준이라 가능한 종목은 연속 선물(NQ=F 등)을 쓰고, 지수만 있는 것은 지수(^STOXX50E, ^N225, ^HSI, DXY, ^VIX).
  연속 선물은 월물 교체일에 가격이 튈 수 있다.
- 엔화는 6J=F(엔 선물, 엔 가치)라 USD/JPY와 방향이 반대다.
- 미완성 봉 제외: 거래소의 오늘 정규장이 끝나기 전이면 마지막 봉을 버린다 (비트코인은 UTC 하루 단위).
- 교차: 직전 봉 MA20 ≤ MA55 이고 이번 봉 MA20 > MA55 → 상향 돌파(golden), 반대 → 하향 돌파(dead).
  최근 RECENT_BARS 봉 안의 마지막 교차를 함께 돌려준다.
- 결과는 data/prices.json 에 1시간 캐시.
"""
from __future__ import annotations

import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

SYMBOLS = {
    "NASDAQ": "NQ=F", "SPX": "ES=F", "STOXX": "^STOXX50E", "NIKKEI": "^N225", "HSI": "^HSI",
    "UST2": "ZT=F", "UST5": "ZF=F", "UST10": "ZN=F",
    "DXY": "DX-Y.NYB", "EUR": "6E=F",
    "JPY": "6J=F", "BTC": "BTC-USD", "SOY": "ZS=F", "SILVER": "SI=F", "NATGAS": "NG=F", "GOLD": "GC=F",
    "OIL": "CL=F", "VIX": "^VIX", "CORN": "ZC=F", "WHEAT": "ZW=F",
}
SHORT, LONG, RECENT_BARS = 20, 55, 5
CACHE_MIN = 60
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1y&interval=1d"


def fetch_chart(sym: str, timeout: float = 15) -> dict:
    req = urllib.request.Request(URL.format(sym=urllib.request.quote(sym)), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000))


def closes(chart: dict, now_ts: float) -> list[tuple[str, float]]:
    """[(거래소 현지 날짜 YYYY-MM-DD, 종가)] — 미완성 마지막 봉 제외."""
    res = (chart.get("chart") or {}).get("result") or []
    if not res or not res[0].get("timestamp"):
        return []
    r = res[0]
    meta = r.get("meta", {})
    off = timedelta(seconds=meta.get("gmtoffset") or 0)
    out = [(datetime.fromtimestamp(t, timezone.utc) + off, c)
           for t, c in zip(r["timestamp"], r["indicators"]["quote"][0].get("close") or []) if c is not None]
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    if out and reg.get("start") and reg.get("end"):
        last_ts = (out[-1][0] - off).timestamp()
        if last_ts >= reg["start"] - 1 and now_ts < reg["end"]:
            out = out[:-1]                               # 오늘 정규장이 아직 안 끝남
    return [(d.strftime("%Y-%m-%d"), float(c)) for d, c in out]


def ma_cross(series: list[tuple[str, float]], short: int = SHORT, long: int = LONG) -> dict | None:
    if len(series) < long + 1:
        return None
    c = [x[1] for x in series]

    def ma(n, i):
        return sum(c[i - n + 1:i + 1]) / n
    i = len(c) - 1
    s, l = ma(short, i), ma(long, i)
    recent = None
    for k in range(i, max(long, i - RECENT_BARS + 1) - 1, -1):
        a_now, a_prev = ma(short, k) > ma(long, k), ma(short, k - 1) > ma(long, k - 1)
        if a_now != a_prev:
            recent = {"type": "golden" if a_now else "dead", "date": series[k][0], "bars_ago": i - k}
            break
    return {"date": series[i][0], "close": c[i], "ma20": s, "ma55": l, "state": "above" if s > l else "below",
            "gap_pct": (s / l - 1) * 100, "cross_today": bool(recent and recent["bars_ago"] == 0),
            "recent": recent}


def label(m: dict | None) -> str:
    """표에 쓰는 짧은 문구."""
    if not m:
        return "–"
    r = m["recent"]
    if r:
        kind = "▲ 20/55 상향돌파" if r["type"] == "golden" else "▼ 20/55 하향돌파"
        when = r["date"][5:] if r["bars_ago"] == 0 else f"{r['date'][5:]}, {r['bars_ago']}봉 전"
        return f"{kind} ({when})"
    return f"20{'>' if m['state'] == 'above' else '<'}55 ({m['gap_pct']:+.2f}%)"


def load(cache: Path, now: datetime | None = None, fetcher=fetch_chart) -> tuple[dict, list[str]]:
    """{코드: ma_cross 결과 + symbol}, 실패 메시지. 1시간 캐시."""
    now = now or datetime.now(timezone.utc)
    cache = Path(cache)
    try:
        d = json.loads(cache.read_text(encoding="utf-8"))
        fresh = now.timestamp() - d["fetched_ts"] < CACHE_MIN * 60
        if fresh and set(SYMBOLS) <= set(d["data"]):          # 종목이 추가됐으면 새로 받는다
            return d["data"], []
    except (OSError, ValueError, KeyError):
        pass

    def one(item):
        code, sym = item
        try:
            m = ma_cross(closes(fetcher(sym), now.timestamp()))
            return code, (dict(m, symbol=sym) if m else None), None if m else f"{sym}: 일봉 부족"
        except Exception as e:
            return code, None, f"{sym}: {type(e).__name__}"
    data, errs = {}, []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for code, m, err in ex.map(one, SYMBOLS.items()):
            data[code] = m
            if err:
                errs.append(err)
    if any(data.values()):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"fetched_ts": now.timestamp(), "data": data}), encoding="utf-8")
    return data, errs


def attach(rows: list[dict], data: dict) -> list[dict]:
    for r in rows:
        m = data.get(r["code"])
        r["ma"] = m
        r["ma_label"] = label(m)
    return rows
