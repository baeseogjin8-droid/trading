"""돈치안 돌파 백테스트 엔진 (순수 함수, 네트워크 없음).

규칙 (사용자 지정 2026-11-24)
- 매수 진입: 종가 > 직전 20일 최고가 → 다음날 시가 매수
- 매수 청산: 종가 < 직전 10일 최저가 → 다음날 시가 청산
- 매도 진입: 종가 < 직전 20일 최저가 → 다음날 시가 매도
- 매도 청산: 종가 > 직전 10일 최고가 → 다음날 시가 청산
- 손절: 매수 = 진입가 - 1 ATR, 매도 = 진입가 + 1 ATR. 장중 터치 즉시 손절가 체결,
        시가가 이미 손절가를 넘어 시작하면 시가 체결. ATR은 신호가 난 날의 값으로 고정.
- ATR(20) = 최근 20일 True Range 단순평균.
- 비용: 체결마다 slip(가격 단위)만큼 불리하게. 월물 교체(롤) 중 보유 시 2회 추가.
- '직전 N일'은 오늘을 뺀 N일 (오늘 종가가 과거 N일 범위를 돌파했는지).
- 1계약 고정. 반대 신호가 나면 같은 시가에 청산 후 반대 진입(스위칭).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Bar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    offset: float = 0.0      # 연결선물 보정값 (원래 가격 = 보정가격 - offset)
    roll: bool = False       # 이 날 월물 교체


@dataclass
class Trade:
    side: int                # +1 매수, -1 매도
    entry_date: str
    entry_price: float       # 보정 가격 기준 체결가 (슬리피지 포함)
    entry_raw: float         # 실제 월물 가격
    atr: float
    stop: float
    exit_date: str = ""
    exit_price: float = 0.0
    reason: str = ""         # stop / exit10 / reverse / open(미청산)
    rolls: int = 0
    cost: float = 0.0        # 롤 비용 (가격 단위)

    @property
    def points(self) -> float:
        return (self.exit_price - self.entry_price) * self.side - self.cost

    @property
    def r(self) -> float:
        """손익 ÷ 진입 ATR. 손절(1 ATR)에 걸리면 약 -1R."""
        return self.points / self.atr if self.atr else 0.0

    @property
    def pct(self) -> float:
        return self.points / self.entry_raw * 100 if self.entry_raw else 0.0


@dataclass
class Params:
    entry_n: int = 20
    exit_n: int = 10
    atr_n: int = 20
    stop_atr: float = 1.0
    slip: float = 0.0


@dataclass
class Result:
    trades: list[Trade] = field(default_factory=list)
    next_action: str = ""    # 마지막 종가 기준 다음 거래일 할 일
    position: int = 0
    last_atr: float = 0.0


def true_ranges(bars: list[Bar]) -> list[float]:
    out = []
    for i, b in enumerate(bars):
        if i == 0:
            out.append(b.high - b.low)
        else:
            pc = bars[i - 1].close
            out.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    return out


def run(bars: list[Bar], p: Params = Params()) -> Result:
    res = Result()
    tr = true_ranges(bars)
    pos = 0
    cur: Trade | None = None
    pending = None           # (exit: bool, entry_side: int, atr: float)
    warm = max(p.entry_n, p.exit_n, p.atr_n)

    def close(t: Trade, date: str, price: float, reason: str):
        nonlocal pos, cur
        t.exit_date, t.exit_price, t.reason = date, price, reason
        res.trades.append(t)
        pos, cur = 0, None

    for i, b in enumerate(bars):
        # 1) 전날 신호 → 오늘 시가 체결
        if pending:
            do_exit, side, atr = pending
            pending = None
            if do_exit and cur:
                close(cur, b.date, b.open - p.slip * cur.side, "reverse" if side else "exit10")
            if side and pos == 0:
                px = b.open + p.slip * side
                cur = Trade(side=side, entry_date=b.date, entry_price=px,
                            entry_raw=b.open - b.offset, atr=atr,
                            stop=px - side * p.stop_atr * atr)
                pos = side
        # 2) 롤 비용 (보유 중 월물 교체)
        if cur and b.roll and b.date != cur.entry_date:
            cur.rolls += 1
            cur.cost += 2 * p.slip
        # 3) 장중 손절
        if cur:
            if cur.side == 1 and b.low <= cur.stop:
                close(cur, b.date, min(b.open, cur.stop) - p.slip, "stop")
            elif cur.side == -1 and b.high >= cur.stop:
                close(cur, b.date, max(b.open, cur.stop) + p.slip, "stop")
        # 4) 종가 신호
        if i < warm:
            continue
        hh_e = max(x.high for x in bars[i - p.entry_n:i])
        ll_e = min(x.low for x in bars[i - p.entry_n:i])
        hh_x = max(x.high for x in bars[i - p.exit_n:i])
        ll_x = min(x.low for x in bars[i - p.exit_n:i])
        atr = sum(tr[i - p.atr_n + 1:i + 1]) / p.atr_n
        c = b.close
        do_exit = (pos == 1 and c < ll_x) or (pos == -1 and c > hh_x)
        side = 0
        if c > hh_e and pos != 1:
            side = 1
        elif c < ll_e and pos != -1:
            side = -1
        if do_exit or side:
            pending = (do_exit, side, atr)
        if i == len(bars) - 1:
            res.last_atr = atr
            res.next_action = describe(pos, do_exit, side, cur)

    if cur:   # 미청산: 마지막 종가로 평가
        cur.exit_date, cur.exit_price, cur.reason = bars[-1].date, bars[-1].close, "open"
        res.trades.append(cur)
    res.position = pos
    return res


def describe(pos: int, do_exit: bool, side: int, cur: Trade | None) -> str:
    name = {1: "매수", -1: "매도"}
    parts = []
    if do_exit:
        parts.append(f"{name[pos]} 청산")
    if side:
        parts.append(f"{name[side]} 진입")
    if parts:
        return " + ".join(parts) + " (다음 시가)"
    if cur:
        return f"{name[cur.side]} 보유 (손절 {cur.stop:,.6g})"
    return "대기"


@dataclass
class Summary:
    trades: int
    wins: int
    win_rate: float
    total_points: float
    total_r: float
    avg_r: float
    pf: float
    max_dd_r: float
    total_pct: float
    stops: int
    longs: int
    shorts: int
    open_r: float


def summarize(trades: list[Trade]) -> Summary:
    closed = [t for t in trades if t.reason != "open"]
    op = [t for t in trades if t.reason == "open"]
    gain = sum(t.points for t in closed if t.points > 0)
    loss = -sum(t.points for t in closed if t.points < 0)
    eq = peak = dd = 0.0
    for t in closed:
        eq += t.r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    n = len(closed)
    wins = sum(1 for t in closed if t.points > 0)
    return Summary(
        trades=n, wins=wins, win_rate=wins / n * 100 if n else 0.0,
        total_points=sum(t.points for t in closed),
        total_r=sum(t.r for t in closed), avg_r=sum(t.r for t in closed) / n if n else 0.0,
        pf=gain / loss if loss else (float("inf") if gain else 0.0),
        max_dd_r=dd, total_pct=sum(t.pct for t in closed),
        stops=sum(1 for t in closed if t.reason == "stop"),
        longs=sum(1 for t in closed if t.side == 1), shorts=sum(1 for t in closed if t.side == -1),
        open_r=sum(t.r for t in op))
