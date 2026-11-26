"""텔레그램 수동 주문: 준비(prepare) → 확인(/yes, 60초) → 전송 → 체결 추적.

규칙 (계획서 3단계 '주문 규칙' 표, 사용자 확정)
- 지정가만: 매수 = 현재가 + n틱, 매도 = 현재가 − n틱 (호가단위에 맞춤). 현재가 없으면 거절.
- 최대 1계약: 주문 수량 ≤ max_qty, 주문 후 예상 보유(보유 + 미체결) 절댓값 ≤ max_qty.
- /sell: 매수 보유 중이면 '청산', 보유 없으면 '신규 매도(공매도 포지션)' — 둘 다 허용.
- 확인 대기 주문은 한 번에 1개. /yes 처리 즉시 지워 중복 전송을 막는다.
- 전송 직전에 보유·미체결을 다시 조회한다.
- 응답 없음 → 들어갔을 수 있으므로 그 종목은 lock_seconds 동안 새 주문을 막는다.
- DRY_RUN → 전송하지 않고 기록만.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from botlog import event
from ls_api import BUY, SELL, ApiError, LsApi
from status import num, side_kr


def limit_price(last: float, tick: float, ticks: int, buy: bool) -> float:
    """현재가에서 n틱 위(매수)/아래(매도). 호가단위 배수로 맞춘다. (hk_futures_paper/screener.py와 같은 규칙)"""
    if tick <= 0:
        return last
    base = round(last / tick) * tick
    p = base + ticks * tick if buy else base - ticks * tick
    decimals = max(0, len(f"{tick:.10f}".rstrip("0").split(".")[1]))
    return round(p, decimals)


def _no(order_no: str) -> str:
    """주문번호 비교용: 공백·앞자리 0 제거."""
    return str(order_no).strip().lstrip("0") or "0"


def plain(v: float) -> str:
    return num(v).replace(",", "")


def query_dates(now: datetime) -> list[str]:
    """주문내역 조회 날짜: 오늘 + 어제 (조회 날짜 기준이 한국/해외 거래일 중 무엇인지 미확인 — 계획서 4단계)."""
    return [now.strftime("%Y%m%d"), (now - timedelta(days=1)).strftime("%Y%m%d")]


@dataclass
class Pending:
    side: str
    symbol: str
    name: str
    qty: int
    price: float
    last: float
    kind: str
    expires: datetime


@dataclass
class Tracked:
    order_no: str
    symbol: str
    side: str
    qty: int
    price: float
    filled: int = 0


class OrderDesk:
    def __init__(self, api: LsApi, max_qty: int = 1, ticks: int = 2, confirm_seconds: int = 60,
                 dry_run: bool = True, lock_seconds: int = 30):
        self.api, self.max_qty, self.ticks = api, max_qty, ticks
        self.confirm_seconds, self.dry_run, self.lock_seconds = confirm_seconds, dry_run, lock_seconds
        self.pending: Pending | None = None
        self.tracked: dict[str, Tracked] = {}
        self.locked_until: dict[str, datetime] = {}

    # ------------------------------------------------------------ 보조
    @property
    def open_orders(self) -> int:
        return sum(1 for t in self.tracked.values() if t.filled < t.qty)

    def _exposure(self, symbol: str, now: datetime) -> tuple[float, int]:
        held = sum(p.signed_qty for p in self.api.positions() if p.symbol == symbol)
        open_q = sum(o.open_qty_signed for o in self.api.orders(symbol, query_dates(now)))
        return held, open_q

    @staticmethod
    def _kind(side: str, held: float) -> str:
        if side == SELL:
            return "보유 매수 청산" if held > 0 else "신규 (⚠ 하락에 거는 공매도 포지션)"
        return "보유 매도 청산" if held < 0 else "신규"

    def _limit_problem(self, side: str, qty: int, held: float, open_q: int) -> str | None:
        after = held + open_q + (qty if side == BUY else -qty)
        if abs(after) > self.max_qty:
            return (f"🚫 최대 {self.max_qty}계약 한도를 넘습니다.\n"
                    f"현재 보유 {held:+g} · 미체결 {open_q:+d} → 주문 후 {after:+g}계약")
        return None

    # ------------------------------------------------------------ 1) 준비
    def prepare(self, side: str, symbol: str, qty: int, now: datetime) -> str:
        if self.pending and now <= self.pending.expires:
            return "⏳ 확인 대기 중인 주문이 있습니다. /yes(전송) 또는 /no(취소)를 먼저 보내세요."
        self.pending = None
        if qty < 1 or qty > self.max_qty:
            return f"🚫 수량은 1~{self.max_qty}계약만 가능합니다."
        until = self.locked_until.get(symbol)
        if until and now < until:
            return (f"⚠️ {symbol} 직전 주문의 응답을 받지 못해 잠시 막아두었습니다. "
                    f"/status 로 미체결을 확인하고 {int((until - now).total_seconds())}초 뒤 다시 시도하세요.")
        q = self.api.quote(symbol)
        if q.last <= 0:
            return f"🚫 {symbol} 최근 체결가가 없습니다 (장 시작 전/거래 없음). 장중에 다시 시도하세요."
        held, open_q = self._exposure(symbol, now)
        problem = self._limit_problem(side, qty, held, open_q)
        if problem:
            return problem
        buy = side == BUY
        price = limit_price(q.last, q.tick, self.ticks, buy)
        kind = self._kind(side, held)
        self.pending = Pending(side, symbol, q.name, qty, price, q.last, kind,
                               now + timedelta(seconds=self.confirm_seconds))
        sign = "+" if buy else "−"
        return (f"📝 주문 확인 [모의]{' · DRY_RUN' if self.dry_run else ''}\n"
                f"종목  {symbol}{f' ({q.name})' if q.name else ''}\n"
                f"방향  {side_kr(side)} {kind} {qty}계약\n"
                f"가격  지정가 {num(price)} (현재가 {num(q.last)} {sign}{self.ticks}틱)\n"
                f"{self.confirm_seconds}초 안에 /yes 를 보내면 전송, /no 는 취소")

    # ------------------------------------------------------------ 2) 확인/취소
    def cancel(self) -> str:
        had, self.pending = self.pending, None
        return "취소했습니다. 주문을 보내지 않았습니다." if had else "확인 대기 중인 주문이 없습니다."

    def confirm(self, now: datetime) -> str:
        p, self.pending = self.pending, None          # 먼저 지운다 → /yes 두 번이어도 한 번만 전송
        if p is None:
            return "확인 대기 중인 주문이 없습니다. /buy 또는 /sell 로 먼저 주문하세요."
        if now > p.expires:
            return "⌛ 확인 시간이 지나 주문을 취소했습니다. 다시 /buy 또는 /sell 해주세요."
        return self._send(p, now)[1]

    def _send(self, p: Pending, now: datetime, tag: str = "") -> tuple[str, str]:
        """전송 직전 보유·미체결 재확인 → 전송. (결과, 문장). 결과: sent/dry/rejected/no_response/blocked"""
        held, open_q = self._exposure(p.symbol, now)
        problem = self._limit_problem(p.side, p.qty, held, open_q)
        if problem:
            return "blocked", problem + "\n주문을 보내지 않았습니다."
        desc = f"{p.side} {p.symbol} {p.qty} @{plain(p.price)} LIMIT{tag}"
        text = f"{p.symbol} {side_kr(p.side)} {p.qty}계약 @{num(p.price)}"
        if self.dry_run:
            event("ORDER", f"{desc} -> DRY_RUN")
            return "dry", f"🧪 [DRY_RUN] 실제로 전송하지 않았습니다. 주문 내용만 기록.\n{text}"
        r = self.api.send_order(p.symbol, p.side, p.qty, p.price, now.strftime("%Y%m%d"))
        if r.accepted:
            self.tracked[r.order_no] = Tracked(r.order_no, p.symbol, p.side, p.qty, p.price)
            event("ORDER", f"{desc} -> accepted no={r.order_no}")
            return "sent", f"✅ 주문 접수  주문번호 {r.order_no}\n{text}\n(체결되면 따로 알려드립니다)"
        if r.no_response:
            self.locked_until[p.symbol] = now + timedelta(seconds=self.lock_seconds)
            event("ERROR", f"ORDER {desc} -> no_response")
            return "no_response", "⚠️ 응답 없음 — 주문이 들어갔을 수 있습니다. /status 로 미체결을 먼저 확인하세요."
        event("ORDER", f"{desc} -> rejected [{r.rsp_cd}] {r.rsp_msg}")
        return "rejected", f"❌ 주문 거부 [rsp_cd {r.rsp_cd or '-'}] {r.rsp_msg or f'HTTP {r.http_status}'}"

    # ------------------------------------------------------------ 2-1) 자동 청산 (손절·익절)
    def close_now(self, symbol: str, now: datetime, why: str) -> tuple[str, str] | None:
        """/yes 확인 없이 보유 전량을 반대 방향 지정가로 청산. 보낼 상황이 아니면 None.
        - 보유가 없으면 보내지 않는다 (신규 포지션이 생기지 않게).
        - 이 종목에 봇이 추적 중인 미체결, 또는 청산 방향 미체결이 이미 있으면 보내지 않는다.
        - 응답 없음 잠금 중이면 보내지 않는다."""
        until = self.locked_until.get(symbol)
        if until and now < until:
            return None
        if any(t.symbol == symbol and t.filled < t.qty for t in self.tracked.values()):
            return None
        held, open_q = self._exposure(symbol, now)
        if held == 0 or (open_q != 0 and (open_q < 0) == (held > 0)):
            return None
        side, qty = (SELL if held > 0 else BUY), int(abs(held))
        q = self.api.quote(symbol)
        if q.last <= 0:
            return None
        price = limit_price(q.last, q.tick, self.ticks, side == BUY)
        kind = self._kind(side, held)
        p = Pending(side, symbol, q.name, qty, price, q.last, kind, now)
        return self._send(p, now, tag=f" AUTO {why}")

    # ------------------------------------------------------------ 3) 체결 추적
    def check_fills(self, now: datetime) -> list[str]:
        """봇이 낸 주문의 체결/취소를 확인해 알림 문장을 돌려준다. 조회 실패는 ApiError로 올린다."""
        msgs = []
        for symbol in sorted({t.symbol for t in self.tracked.values()}):
            # 주문 응답은 '1178', 주문내역은 '0000001178' 로 온다 (2026-11-26 모의 확인) → 앞 0을 떼고 맞춘다
            rows = {_no(o.order_no): o for o in self.api.orders(symbol, query_dates(now))}
            for no, t in list(self.tracked.items()):
                o = rows.get(_no(no)) if t.symbol == symbol else None
                if o is None:
                    continue
                if o.exec_qty > t.filled:
                    t.filled = o.exec_qty
                    price = o.exec_price or t.price
                    event("FILL", f"{t.side} {t.symbol} {o.exec_qty} @{plain(price)} no={no}")
                    msgs.append(f"🎯 체결  {t.symbol} {side_kr(t.side)} {o.exec_qty}계약 @{num(price)}")
                if o.unfilled <= 0 and (o.cancelled or o.rejected) and t.filled < t.qty:
                    event("ORDER", f"{t.side} {t.symbol} no={no} -> {o.status or '취소/거부'}")
                    msgs.append(f"🚫 {t.symbol} 주문 {no} {o.status or '취소/거부'} (체결 {t.filled}/{t.qty})")
                    del self.tracked[no]
                elif t.filled >= t.qty:
                    del self.tracked[no]
        return msgs
