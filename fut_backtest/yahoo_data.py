"""Yahoo Finance 기초지수 일봉 (장기 비교용, 선물 가격 아님 · 롤 비용 없음).

2026-11-24 확인: ^HSI, ^HSCE 2010~ 일봉 있음. 항셍테크 지수는 없음 → 추종 ETF 3033.HK(2020-08~)로 대신.
CNH(위안화)·MSCI A50은 쓸 만한 일봉이 없어 제외.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from backtest import Bar

# 선물 기초상품 코드 → (Yahoo 티커, 설명)
YAHOO_MAP = {
    "HSI": ("^HSI", "항셍지수 (HSI·미니항셍 HMH 공통)"),
    "HCEI": ("^HSCE", "H주 지수 (HCEI·미니H주 HMCE 공통)"),
    "HTI": ("3033.HK", "항셍테크 추종 ETF (HTI 대용)"),
}
HKT = timezone(timedelta(hours=8))


def fetch(ticker: str, start: date = date(2010, 1, 1)) -> list[dict]:
    r = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
        params={"period1": int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()),
                "period2": int(datetime.now(timezone.utc).timestamp()), "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result") or []
    if not res or not res[0].get("timestamp"):
        return []
    ts, q = res[0]["timestamp"], res[0]["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c):
            continue
        out.append({"date": datetime.fromtimestamp(t, HKT).strftime("%Y%m%d"),
                    "open": o, "high": h, "low": l, "close": c, "volume": v or 0})
    return out


def load_or_fetch(cache_dir: Path, today: date, refresh: bool = False) -> dict[str, list[dict]]:
    cache = cache_dir / f"yahoo_{today:%Y%m%d}.json"
    if cache.exists() and not refresh:
        return json.loads(cache.read_text(encoding="utf-8"))
    data = {base: fetch(t) for base, (t, _) in YAHOO_MAP.items()}
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data), encoding="utf-8")
    return data


def to_bars(rows: list[dict], before: str) -> list[Bar]:
    return [Bar(date=r["date"], open=r["open"], high=r["high"], low=r["low"], close=r["close"],
                volume=r["volume"]) for r in rows if r["date"] < before]
