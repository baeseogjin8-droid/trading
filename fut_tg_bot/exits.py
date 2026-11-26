"""손절·익절 자동 청산 (사용자 요청 2026-11-26).

- 규칙: 종목별 손절 %, 익절 %. 기준가 = LS 보유 평균가(PchsPrc). data/exits.json 에 저장 → 재시작해도 유지.
- 매수 보유: 현재가 ≤ 평균가×(1−손절%) → 손절, 현재가 ≥ 평균가×(1+익절%) → 익절.
  매도 보유는 반대 (현재가 ≥ 평균가×(1+손절%) → 손절, ≤ 평균가×(1−익절%) → 익절).
- 닿으면 /yes 확인 없이 보유 전량 청산 지정가 (매도 청산 = 현재가 −n틱, 매수 청산 = +n틱). DRY_RUN이면 기록만.
- 중복 방지: 봇이 추적 중인 미체결 / 청산 방향 미체결이 있으면 다시 보내지 않는다 (OrderDesk.close_now).
- 거부되면 retry_seconds 뒤 다시 시도. 거부 알림은 연속 거부의 첫 번째만 보낸다 (장 마감 중 알림 폭주 방지).
- 보유가 zero_limit회 연속 0이면 규칙을 지운다 (장 시간 외 조회 공백 대비). 보유를 한 번이라도 본 규칙만 지운다
  → 매수 전에 미리 걸어둔 규칙은 남는다.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from botlog import event
from ls_api import BUY, LsApi, Position
from orders import OrderDesk
from status import num, side_kr


@dataclass
class ExitRule:
    symbol: str
    stop_pct: float           # 0.05 = 5%
    take_pct: float           # 0.10 = 10%
    seen_position: bool = False


def levels(r: ExitRule, p: Position) -> tuple[float, float]:
    """(손절가, 익절가)"""
    if p.side == BUY:
        return p.avg_price * (1 - r.stop_pct), p.avg_price * (1 + r.take_pct)
    return p.avg_price * (1 + r.stop_pct), p.avg_price * (1 - r.take_pct)


def hit(r: ExitRule, p: Position, last: float) -> str | None:
    stop, take = levels(r, p)
    if p.side == BUY:
        return "손절" if last <= stop else "익절" if last >= take else None
    return "손절" if last >= stop else "익절" if last <= take else None


def pct_text(v: float) -> str:
    return f"{v * 100:g}%"


class ExitWatcher:
    def __init__(self, api: LsApi, desk: OrderDesk, path: Path, retry_seconds: int = 60, zero_limit: int = 3):
        self.api, self.desk, self.path = api, desk, Path(path)
        self.retry_seconds, self.zero_limit = retry_seconds, zero_limit
        self.rules: dict[str, ExitRule] = self._load()
        self.zero_n: dict[str, int] = {}
        self.retry_at: dict[str, datetime] = {}
        self.reject_notified: set[str] = set()
        self.dry_fired: set[str] = set()

    # ------------------------------------------------------------ 저장
    def _load(self) -> dict[str, ExitRule]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {k: ExitRule(**v) for k, v in raw.items()}
        except (OSError, ValueError, TypeError):
            return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({k: asdict(v) for k, v in self.rules.items()}, ensure_ascii=False),
                             encoding="utf-8")

    def _reset(self, symbol: str) -> None:
        for d in (self.zero_n, self.retry_at):
            d.pop(symbol, None)
        self.reject_notified.discard(symbol)
        self.dry_fired.discard(symbol)

    # ------------------------------------------------------------ 명령
    def set(self, symbol: str, stop_pct: float, take_pct: float) -> str:
        """규칙 저장. 보유가 있으면 손절가·익절가를 같이 보여준다 (LS 조회 실패는 ApiError로 올림)."""
        self.rules[symbol] = ExitRule(symbol, stop_pct, take_pct)
        self._reset(symbol)
        self._save()
        event("EXIT", f"set {symbol} stop={pct_text(stop_pct)} take={pct_text(take_pct)}")
        head = f"🛡 손절·익절 설정 [모의] {symbol}  손절 −{pct_text(stop_pct)} · 익절 +{pct_text(take_pct)}"
        pos = next((p for p in self.api.positions() if p.symbol == symbol and p.qty > 0), None)
        if pos is None:
            return head + "\n지금은 보유가 없습니다. 보유가 생기면 평균가 기준으로 감시합니다."
        return head + "\n" + self.line(self.rules[symbol], pos)

    def remove(self, symbol: str) -> str:
        if self.rules.pop(symbol, None) is None:
            return f"{symbol} 에 걸린 손절·익절이 없습니다."
        self._reset(symbol)
        self._save()
        event("EXIT", f"off {symbol}")
        return f"🛡 {symbol} 손절·익절 해제. 자동 청산하지 않습니다."

    def line(self, r: ExitRule, p: Position | None) -> str:
        if p is None:
            return f" {r.symbol} 손절 −{pct_text(r.stop_pct)} · 익절 +{pct_text(r.take_pct)} (보유 없음, 대기)"
        stop, take = levels(r, p)
        return (f" {r.symbol} {side_kr(p.side)} {p.qty:g}계약 @{num(p.avg_price)}\n"
                f"   손절 {num(round(stop, 6))} (−{pct_text(r.stop_pct)}) · 익절 {num(round(take, 6))} "
                f"(+{pct_text(r.take_pct)})")

    def summary(self, positions: list[Position]) -> str:
        if not self.rules:
            return "🛡 손절·익절 없음 (/exit 종목 손절% 익절%)"
        pos = {p.symbol: p for p in positions if p.qty > 0}
        return "🛡 손절·익절\n" + "\n".join(self.line(r, pos.get(s)) for s, r in sorted(self.rules.items()))

    # ------------------------------------------------------------ 감시
    def check(self, now: datetime) -> list[str]:
        """규칙마다 현재가 확인 → 닿으면 청산 주문. 텔레그램으로 보낼 문장 목록. LS 조회 실패는 ApiError."""
        if not self.rules:
            return []
        msgs: list[str] = []
        pos = {p.symbol: p for p in self.api.positions() if p.qty > 0}
        for sym, r in list(self.rules.items()):
            p = pos.get(sym)
            if p is None:
                if r.seen_position:
                    self.zero_n[sym] = self.zero_n.get(sym, 0) + 1
                    if self.zero_n[sym] >= self.zero_limit:
                        del self.rules[sym]
                        self._reset(sym)
                        self._save()
                        event("EXIT", f"done {sym} (보유 0)")
                        msgs.append(f"✅ {sym} 보유 0 확인 — 손절·익절 해제")
                continue
            self.zero_n.pop(sym, None)
            if not r.seen_position:
                r.seen_position = True
                self._save()
            if sym in self.dry_fired or now < self.retry_at.get(sym, now):
                continue
            q = self.api.quote(sym)
            if q.last <= 0:
                continue
            why = hit(r, p, q.last)
            if why is None:
                continue
            res = self.desk.close_now(sym, now, why)
            if res is None:
                continue
            kind, text = res
            pct = r.stop_pct if why == "손절" else r.take_pct
            head = (f"🔔 {why} 도달 [모의] {sym} 현재가 {num(q.last)} "
                    f"(평균가 {num(p.avg_price)}, {'−' if why == '손절' else '+'}{pct_text(pct)})")
            event("EXIT", f"{why} {sym} last={q.last:g} avg={p.avg_price:g} -> {kind}")
            if kind in ("rejected", "blocked", "no_response"):
                self.retry_at[sym] = now + timedelta(seconds=self.retry_seconds)
                if sym not in self.reject_notified:
                    self.reject_notified.add(sym)
                    msgs.append(f"{head}\n{text}\n{self.retry_seconds}초마다 다시 시도합니다 (거부 알림은 한 번만).")
                continue
            self.reject_notified.discard(sym)
            if kind == "dry":
                self.dry_fired.add(sym)
            msgs.append(f"{head}\n{text}")
        return msgs
