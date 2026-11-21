"""HKEX 선물 스크리닝 규칙 (순수 함수, 네트워크 없음).

규칙 (사용자 요청 '추세가 좋고 거래가 활발한 상품'을 기계적 조건으로 옮긴 것 — 투자 권유 아님)
1. 대상: o3101 마스터에서 ExchCd == "HKEX" (finance 예제 test_hkex_master.py와 동일)
2. 월물: 기초상품(BscGdsCd)마다 만기가 지나지 않은 가장 가까운 월물 2개를 후보로 보고,
         그중 20일 평균 거래량이 큰 월물 1개를 대표로 쓴다. (예제 85: 분기물이 유동성 풍부)
3. 활발: 20일 평균 거래량 >= min_avg_volume, 상위 top_n 상품만 남긴다.
4. 추세: MA20 > MA55, 종가 > MA20, 20일 수익률 > 0 (상승 추세만 — 예제 85의 breakout_up과 같은 방향)
5. 선택: 통과 상품 중 20일 수익률이 가장 큰 1개. 매수 1계약.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

SHORT_MA, LONG_MA, RET_DAYS, VOL_DAYS = 20, 55, 20, 20


@dataclass
class Contract:
    symbol: str
    name: str
    base_code: str
    year: int
    month: int
    tick: float = 0.0

    @property
    def ym(self) -> int:
        return self.year * 100 + self.month


@dataclass
class Metrics:
    symbol: str
    name: str
    base_code: str
    bars: int
    close: float | None = None
    ma_short: float | None = None
    ma_long: float | None = None
    ret: float | None = None
    avg_volume: float = 0.0
    liquid: bool = False
    trend_up: bool = False
    reasons: list[str] = field(default_factory=list)


MONTH_CODES = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}   # 선물 월물 코드 F=1 … Z=12


def parse_month(m: str | int) -> int:
    """o3101 LstngM은 월물 문자(F..Z)로 온다 (2026-11-20 실응답 확인). 숫자도 허용."""
    s = str(m).strip().upper()
    if s in MONTH_CODES:
        return MONTH_CODES[s]
    return int(s) if s.isdigit() else 0


def parse_year(y: str | int) -> int:
    y = int(str(y).strip() or 0)
    return y + 2000 if y < 100 else y


def hkex_contracts(master_rows: list[dict], today: date) -> list[Contract]:
    """o3101 행 → HKEX 월물 목록 (만기월이 이번 달 이전인 것 제외)."""
    out = []
    this_ym = today.year * 100 + today.month
    for r in master_rows:
        if str(r.get("ExchCd", "")).strip() != "HKEX":
            continue
        try:
            c = Contract(symbol=str(r["Symbol"]).strip(), name=str(r.get("SymbolNm", "")).strip(),
                         base_code=str(r.get("BscGdsCd", "")).strip(),
                         year=parse_year(r.get("LstngYr", 0)), month=parse_month(r.get("LstngM", 0)),
                         tick=float(str(r.get("UntPrc", 0) or 0)))
        except (KeyError, ValueError):
            continue
        if c.symbol and c.month and c.ym >= this_ym:
            out.append(c)
    return out


def nearest_per_product(contracts: list[Contract], per_product: int = 2) -> list[Contract]:
    by_base: dict[str, list[Contract]] = {}
    for c in contracts:
        by_base.setdefault(c.base_code or c.symbol, []).append(c)
    out = []
    for cs in by_base.values():
        out.extend(sorted(cs, key=lambda c: (c.ym, c.symbol))[:per_product])
    return out


def compute_metrics(c: Contract, bars: list[dict], today: date | None = None,
                    max_stale_days: int = 10) -> Metrics:
    """bars: [{'date','close','volume'}] 순서 무관. 확정 일봉만 넣는다.
    마지막 일봉이 max_stale_days보다 오래됐으면(만기 지난 월물 등) 지표를 계산하지 않는다."""
    rows = sorted((b for b in bars if b.get("close")), key=lambda b: str(b["date"]))
    m = Metrics(symbol=c.symbol, name=c.name, base_code=c.base_code, bars=len(rows))
    if not rows:
        m.reasons.append("일봉 없음")
        return m
    if today is not None:
        last = date(int(str(rows[-1]["date"])[:4]), int(str(rows[-1]["date"])[4:6]), int(str(rows[-1]["date"])[6:8]))
        if (today - last).days > max_stale_days:
            m.reasons.append(f"최근 일봉 없음(마지막 {last})")
            return m
    closes = [float(b["close"]) for b in rows]
    vols = [float(b.get("volume") or 0) for b in rows]
    m.close = closes[-1]
    m.avg_volume = sum(vols[-VOL_DAYS:]) / min(VOL_DAYS, len(vols))
    if len(closes) >= SHORT_MA:
        m.ma_short = sum(closes[-SHORT_MA:]) / SHORT_MA
    if len(closes) >= LONG_MA:
        m.ma_long = sum(closes[-LONG_MA:]) / LONG_MA
    if len(closes) > RET_DAYS and closes[-RET_DAYS - 1] > 0:
        m.ret = closes[-1] / closes[-RET_DAYS - 1] - 1
    if m.ma_long is None or m.ret is None:
        m.reasons.append(f"일봉 부족({len(closes)}개 < {LONG_MA})")
    return m


def pick_representative(metrics: list[Metrics]) -> list[Metrics]:
    """기초상품마다 20일 평균 거래량이 가장 큰 월물 1개."""
    best: dict[str, Metrics] = {}
    for m in metrics:
        k = m.base_code or m.symbol
        if k not in best or m.avg_volume > best[k].avg_volume:
            best[k] = m
    return list(best.values())


def screen(metrics: list[Metrics], min_avg_volume: float = 1000, top_n: int = 5) -> tuple[list[Metrics], Metrics | None]:
    """대표 월물 목록에 활발/추세 판정을 붙이고, 선택된 1개(없으면 None)를 반환."""
    reps = sorted(pick_representative(metrics), key=lambda m: m.avg_volume, reverse=True)
    for rank, m in enumerate(reps):
        m.liquid = m.avg_volume >= min_avg_volume and rank < top_n
        if not m.liquid:
            m.reasons.append(f"거래 부족(20일 평균 {m.avg_volume:,.0f}, 순위 {rank + 1})")
        if m.ma_short is not None and m.ma_long is not None and m.ret is not None:
            m.trend_up = m.ma_short > m.ma_long and m.close > m.ma_short and m.ret > 0
            if not m.trend_up:
                m.reasons.append("상승 추세 아님")
    passed = [m for m in reps if m.liquid and m.trend_up]
    chosen = max(passed, key=lambda m: m.ret) if passed else None
    return reps, chosen


def limit_price(last: float, tick: float, ticks: int, buy: bool = True) -> float:
    """현재가에서 tick 단위로 n틱 위(매수)/아래(매도) 지정가. tick 배수로 맞춘다."""
    if tick <= 0:
        return last
    base = round(last / tick) * tick
    p = base + ticks * tick if buy else base - ticks * tick
    decimals = max(0, len(f"{tick:.10f}".rstrip("0").split(".")[1]))
    return round(p, decimals)
