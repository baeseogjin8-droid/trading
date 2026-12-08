"""종목별 일봉(Yahoo Finance) → 종가 기준 20일선/55일선 교차 판단 (표준 라이브러리만).

- 해외선물 기준이라 가능한 종목은 연속 선물(NQ=F 등)을 쓰고, 지수만 있는 것은 지수(^STOXX50E, ^N225, 000001.SS, DXY, ^VIX).
- 중국은 상하이종합(000001.SS). CSI 300(000300.SS)은 Yahoo에서 일봉 이력이 1개만 나와 쓸 수 없다 (2026-12-06 확인).
  연속 선물은 월물 교체일에 가격이 튈 수 있다.
- 엔화는 6J=F(엔 선물, 엔 가치)라 USD/JPY와 방향이 반대다.
- 미완성 봉 제외: 거래소의 오늘 정규장이 끝나기 전이면 마지막 봉을 버린다 (비트코인은 UTC 하루 단위).
- 두 쌍을 같은 일봉 종가로 계산한다 (PAIRS):
  long  = 20일선/55일선 (중기), 최근 5봉 안의 교차 표시
  short = 3일선/5일선 (단기 기술적), 교차가 잦아 최근 3봉 안의 교차만 표시
- 10일 추세선 (trend): 최근 10봉의 고가들·저가들에 각각 최소제곱 직선을 긋고
  두 선이 모두 오르면(고점↑·저점↑) 상승, 모두 내리면(고점↓·저점↓) 하락, 엇갈리면 횡보.
- 교차: 직전 봉 단기선 ≤ 장기선 이고 이번 봉 단기선 > 장기선 → 상향 돌파(golden), 반대 → 하향 돌파(dead).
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
    "NASDAQ": "NQ=F", "SPX": "ES=F", "STOXX": "^STOXX50E", "NIKKEI": "^N225", "CHINA": "000001.SS",
    "UST2": "ZT=F", "UST5": "ZF=F", "UST10": "ZN=F",
    "DXY": "DX-Y.NYB", "EUR": "6E=F",
    "JPY": "6J=F", "BTC": "BTC-USD", "SOY": "ZS=F", "SILVER": "SI=F", "NATGAS": "NG=F", "GOLD": "GC=F",
    "OIL": "CL=F", "VIX": "^VIX", "CORN": "ZC=F", "WHEAT": "ZW=F",
}
SHORT, LONG, RECENT_BARS = 20, 55, 5
# 이름 → (단기선, 장기선, 교차를 표시할 최근 봉 수)
PAIRS = {"long": (20, 55, 5), "short": (3, 5, 3)}
CACHE_VERSION = 3
TREND_BARS = 10
CACHE_MIN = 60
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1y&interval=1d"


def fetch_chart(sym: str, timeout: float = 15) -> dict:
    req = urllib.request.Request(URL.format(sym=urllib.request.quote(sym)), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000))


def closes(chart: dict, now_ts: float) -> list[tuple[str, float]]:
    """[(거래소 현지 날짜 YYYY-MM-DD, 종가)] — 미완성 마지막 봉 제외."""
    return [(d, c) for d, _h, _l, c in bars(chart, now_ts)]


def bars(chart: dict, now_ts: float) -> list[tuple[str, float, float, float]]:
    """[(날짜, 고가, 저가, 종가)] — 미완성 마지막 봉 제외. 고가·저가가 없으면 종가로 채운다."""
    res = (chart.get("chart") or {}).get("result") or []
    if not res or not res[0].get("timestamp"):
        return []
    r = res[0]
    meta = r.get("meta", {})
    off = timedelta(seconds=meta.get("gmtoffset") or 0)
    q = r["indicators"]["quote"][0]
    n = len(r["timestamp"])
    hs, ls = q.get("high") or [None] * n, q.get("low") or [None] * n
    out = [(datetime.fromtimestamp(t, timezone.utc) + off, h, lo, c)
           for t, h, lo, c in zip(r["timestamp"], hs, ls, q.get("close") or []) if c is not None]
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    if out and reg.get("start") and reg.get("end"):
        last_ts = (out[-1][0] - off).timestamp()
        if last_ts >= reg["start"] - 1 and now_ts < reg["end"]:
            out = out[:-1]                               # 오늘 정규장이 아직 안 끝남
    return [(d.strftime("%Y-%m-%d"), float(h if h is not None else c), float(lo if lo is not None else c), float(c))
            for d, h, lo, c in out]


def ma_cross(series: list[tuple[str, float]], short: int = SHORT, long: int = LONG,
             recent_bars: int = RECENT_BARS) -> dict | None:
    if len(series) < long + 1:
        return None
    c = [x[1] for x in series]

    def ma(n, i):
        return sum(c[i - n + 1:i + 1]) / n
    i = len(c) - 1
    s, l = ma(short, i), ma(long, i)
    recent = None
    for k in range(i, max(long, i - recent_bars + 1) - 1, -1):
        a_now, a_prev = ma(short, k) > ma(long, k), ma(short, k - 1) > ma(long, k - 1)
        if a_now != a_prev:
            recent = {"type": "golden" if a_now else "dead", "date": series[k][0], "bars_ago": i - k}
            break
    return {"date": series[i][0], "close": c[i], "short": short, "long": long, "ma_s": s, "ma_l": l,
            "state": "above" if s > l else "below",
            "gap_pct": (s / l - 1) * 100, "cross_today": bool(recent and recent["bars_ago"] == 0),
            "recent": recent}


def _slope_pct(v: list[float]) -> float:
    """최소제곱 직선이 구간 전체(첫 봉→마지막 봉)에서 움직인 폭, 평균 대비 %."""
    n = len(v)
    xm, ym = (n - 1) / 2, sum(v) / n
    b = sum((i - xm) * (y - ym) for i, y in enumerate(v)) / sum((i - xm) ** 2 for i in range(n))
    return b * (n - 1) / ym * 100 if ym else 0.0


def trend(b: list[tuple[str, float, float, float]], n: int = TREND_BARS) -> dict | None:
    """최근 n봉 고가·저가 추세선. up=고점↑·저점↑, down=고점↓·저점↓, side=엇갈림."""
    if len(b) < n:
        return None
    last = b[-n:]
    hi, lo = _slope_pct([x[1] for x in last]), _slope_pct([x[2] for x in last])
    state = "up" if hi > 0 and lo > 0 else "down" if hi < 0 and lo < 0 else "side"
    return {"date": last[-1][0], "from": last[0][0], "bars": n, "state": state, "hi_pct": hi, "lo_pct": lo}


def trend_label(t: dict | None) -> str:
    if not t:
        return "–"
    return {"up": "▲ 상승", "down": "▼ 하락", "side": "– 횡보"}[t["state"]]


def label(m: dict | None) -> str:
    """표에 쓰는 짧은 문구."""
    if not m:
        return "–"
    r = m["recent"]
    if r:
        pair = f"{m['short']}/{m['long']}"
        kind = f"▲ {pair} 상향돌파" if r["type"] == "golden" else f"▼ {pair} 하향돌파"
        when = r["date"][5:] if r["bars_ago"] == 0 else f"{r['date'][5:]}, {r['bars_ago']}봉 전"
        return f"{kind} ({when})"
    return f"{m['short']}{'>' if m['state'] == 'above' else '<'}{m['long']} ({m['gap_pct']:+.2f}%)"


def load(cache: Path, now: datetime | None = None, fetcher=fetch_chart) -> tuple[dict, list[str]]:
    """{코드: {"long": 20/55 결과, "short": 3/5 결과, "trend": 10일 추세선} (각각 symbol 포함) 또는 None}, 실패 메시지. 1시간 캐시."""
    now = now or datetime.now(timezone.utc)
    cache = Path(cache)
    try:
        d = json.loads(cache.read_text(encoding="utf-8"))
        fresh = now.timestamp() - d["fetched_ts"] < CACHE_MIN * 60
        if fresh and d.get("v") == CACHE_VERSION and set(SYMBOLS) <= set(d["data"]):   # 종목·형식이 바뀌면 새로
            return d["data"], []
    except (OSError, ValueError, KeyError):
        pass

    def one(item):
        code, sym = item
        try:
            bs = bars(fetcher(sym), now.timestamp())
            series = [(d, c) for d, _h, _l, c in bs]
            res = {name: ma_cross(series, a, b, n) for name, (a, b, n) in PAIRS.items()}
            res["trend"] = trend(bs)
            if not res["long"]:
                return code, None, f"{sym}: 일봉 부족"
            return code, {k: dict(v, symbol=sym) for k, v in res.items() if v}, None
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
        cache.write_text(json.dumps({"v": CACHE_VERSION, "fetched_ts": now.timestamp(), "data": data}),
                         encoding="utf-8")
    return data, errs


def attach(rows: list[dict], data: dict) -> list[dict]:
    for r in rows:
        m = data.get(r["code"]) or {}
        r["ma"], r["ma_s"] = m.get("long"), m.get("short")          # 20/55, 3/5
        r["trend"] = m.get("trend")
        r["ma_label"], r["ma_s_label"] = label(r["ma"]), label(r["ma_s"])
        r["trend_label"] = trend_label(r["trend"])
    return rows
