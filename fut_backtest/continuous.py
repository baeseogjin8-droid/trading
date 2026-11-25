"""LS 월물 일봉 → 연결선물(continuous) 시리즈 (순수 함수).

- 시작: 거래량이 0보다 큰 월물 중 만기가 가장 가까운 월물, 그 거래량이 처음 0보다 큰 날부터.
- 교체(롤): 만기가 더 먼 월물의 거래량이 현재 월물보다 `confirm`거래일 연속 많을 때만 바꾼다.
  조건을 채운 월물이 여럿이면 만기가 가장 가까운 월물로 간다. 뒤(만기가 앞선 월물)로는 돌아가지 않는다.
- 거래량 교체는 현재 월물 만기가 `window`개월 이내(만기월 포함)일 때만 한다. LS는 만기 지난 월물을
  주지 않아 초반엔 먼 월물끼리 얇게 거래되는데, 그때 거래량 비교로 교체하면 더 먼 월물로 계속 밀려난다.
  → 먼 월물이 하루 반짝 거래돼도 그쪽으로 넘어가 고정되지 않는다 (2026-11-26 수정: 예전에는 하루만
    많아도 바로 바꿔서 CUS가 거래 거의 없는 U27에, HSI가 M27에 붙어 있었다).
- 현재 월물 봉이 없는 날(만기·상장폐지 등)은 거래량 있는 가장 가까운 다음 월물로 바로 바꾼다.
- 교체일 가격 차이(새 월물 종가 - 옛 월물 종가)를 그 이전 모든 봉에 더한다 (백어드저스트).
  → 교체로 생기는 가짜 돌파를 없앤다. 손익(포인트)은 그대로, 원래 가격 = 보정가격 - offset.
"""
from __future__ import annotations

from backtest import Bar

ROLL_CONFIRM_DAYS = 3
ROLL_WINDOW_MONTHS = 1


def months_left(expiry: int, d: str) -> int:
    """만기 연월(202612)까지 남은 개월 수. 만기월이면 0."""
    return (expiry // 100 - int(d[:4])) * 12 + (expiry % 100 - int(d[4:6]))


def stitch(contracts: dict[str, dict], before: str, confirm: int = ROLL_CONFIRM_DAYS,
           window: int = ROLL_WINDOW_MONTHS) -> tuple[list[Bar], list[dict]]:
    """contracts: {symbol: {"expiry": 202612, "bars": [{date,open,high,low,close,volume}, ...]}}
    before: 이 날짜(YYYYMMDD) 이전 봉만 사용 (오늘 미완성 봉 제외).
    confirm: 더 먼 월물 거래량이 이만큼 연속으로 많아야 교체.
    window: 현재 월물 만기까지 이 개월 수 이하일 때만 거래량 교체."""
    by = {s: {b["date"]: b for b in c["bars"] if b["date"] < before} for s, c in contracts.items()}
    exp = {s: c["expiry"] for s, c in contracts.items()}
    dates = sorted({d for m in by.values() for d in m})
    cur = None
    streak: dict[str, int] = {}          # 더 먼 월물별 '현재 월물보다 거래량 많음' 연속 일수
    raw: list[dict] = []
    rolls: list[dict] = []

    def roll_to(new: str, d: str) -> None:
        nonlocal cur
        if d in by[cur]:
            diff = by[new][d]["close"] - by[cur][d]["close"]
        else:   # 옛 월물 오늘 봉 없음 → 직전 공통 날짜 종가 차이
            common = sorted(x for x in by[new] if x < d and x in by[cur])
            diff = (by[new][common[-1]]["close"] - by[cur][common[-1]]["close"]) if common else 0.0
        rolls.append({"date": d, "from": cur, "to": new, "diff": diff})
        cur = new
        streak.clear()

    for d in dates:
        if cur is None:
            live = [s for s in by if d in by[s] and by[s][d]["volume"] > 0]
            if not live:
                continue
            cur = min(live, key=lambda s: (exp[s], s))
        else:
            later = [s for s in by if exp[s] > exp[cur] and d in by[s]]
            if d not in by[cur]:
                live = [s for s in later if by[s][d]["volume"] > 0]
                if live:
                    roll_to(min(live, key=lambda s: (exp[s], s)), d)
            elif months_left(exp[cur], d) > window:
                streak.clear()
            else:
                v = by[cur][d]["volume"]
                for s in list(streak):
                    if s not in later:
                        streak.pop(s)
                for s in later:
                    streak[s] = streak.get(s, 0) + 1 if by[s][d]["volume"] > v else 0
                ready = [s for s, n in streak.items() if n >= confirm]
                if ready:
                    roll_to(min(ready, key=lambda s: (exp[s], s)), d)
        if d in by[cur]:
            raw.append(by[cur][d])
    roll_diff = {r["date"]: r["diff"] for r in rolls}
    out: list[Bar] = []
    offset = 0.0
    for b in reversed(raw):
        out.append(Bar(date=b["date"], open=b["open"] + offset, high=b["high"] + offset,
                       low=b["low"] + offset, close=b["close"] + offset, volume=b["volume"],
                       offset=offset, roll=b["date"] in roll_diff))
        if b["date"] in roll_diff:
            offset += roll_diff[b["date"]]
    out.reverse()
    return out, rolls
