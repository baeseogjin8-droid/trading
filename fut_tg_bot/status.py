"""계좌 요약 · 오늘 수익률 · 텔레그램 문장 만들기 (네트워크 없음).

오늘 수익률 = 현재 평가자산 ÷ 그날(한국시간) 첫 조회 평가자산 − 1   (사용자 확정 2026-11-23)
수수료는 LS 평가자산에 반영된 만큼만 포함된다 ('LS 평가 기준').
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ls_api import BUY, Balance, Position


@dataclass
class BotInfo:
    started_at: datetime
    dry_run: bool
    last_ok: datetime | None = None
    errors_today: int = 0
    open_orders: int = 0      # 봇이 낸 주문 중 미체결 수


class DayStart:
    """그날 첫 평가자산을 data/day_start.json 에 저장 (재시작해도 같은 날이면 유지)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def base(self, asset: float, now: datetime) -> tuple[float, str]:
        today = now.strftime("%Y-%m-%d")
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if d.get("date") == today and float(d.get("asset", 0)) > 0:
                return float(d["asset"]), d.get("time", "")
        except (OSError, ValueError):
            pass
        rec = {"date": today, "asset": asset, "time": now.strftime("%H:%M")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(rec), encoding="utf-8")
        return asset, rec["time"]


def day_return(asset: float, base: float) -> float:
    return asset / base - 1 if base > 0 else 0.0


def money(v: float) -> str:
    return f"${v:,.2f}"


def smoney(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.2f}"


def pct(r: float) -> str:
    return f"{r * 100:+.2f}%"


def num(v: float) -> str:
    """가격 표시: 천 단위 쉼표, 불필요한 0 제거 (25400 → 25,400 / 0.64935 → 0.64935)."""
    s = f"{v:,.6f}".rstrip("0").rstrip(".")
    return s or "0"


def side_kr(side: str) -> str:
    return "매수" if side == BUY else "매도"


def _uptime(info: BotInfo, now: datetime) -> str:
    mins = int((now - info.started_at).total_seconds() // 60)
    h, m = divmod(mins, 60)
    return f"{h}시간 {m}분" if h else f"{m}분"


def _mode(info: BotInfo) -> str:
    return "DRY_RUN" if info.dry_run else "모의주문 ON"


def format_status(bal: Balance, positions: list[Position], base: float, base_time: str,
                  info: BotInfo, now: datetime) -> str:
    line = "━━━━━━━━━━━━"
    r = day_return(bal.asset, base)
    out = [f"📊 계좌 상태 [모의] {now:%m-%d %H:%M}", line,
           f"평가자산   {money(bal.asset)}",
           f"예수금     {money(bal.deposit)}",
           f"주문가능   {money(bal.orderable)}",
           f"평가손익   {smoney(bal.eval_pnl)}",
           f"오늘 수익률 {pct(r)}  (기준 {money(base)} @{base_time}, LS 평가 기준)", line]
    if positions:
        out.append(f"보유 포지션 {len(positions)}개")
        for p in positions:
            out.append(f" {p.symbol} {side_kr(p.side)} {p.qty:g}계약 @{num(p.avg_price)} → "
                       f"{num(p.now_price)}  {smoney(p.pnl)}")
    else:
        out.append("보유 포지션 없음")
    out += [f"미체결 주문 {info.open_orders}건 (봇 주문 기준)", line,
            f"⚙ 자동화: 실행 중 {_uptime(info, now)} · {_mode(info)}",
            f"마지막 조회 {now:%H:%M:%S} · 오늘 에러 {info.errors_today}건"]
    return "\n".join(out)


def format_report(bal: Balance, positions: list[Position], base: float, info: BotInfo, now: datetime) -> str:
    return (f"⏰ 정기 보고 {now:%H:%M} [모의]\n"
            f"평가자산 {money(bal.asset)} · 오늘 {pct(day_return(bal.asset, base))} · "
            f"포지션 {len(positions)}개 · 에러 {info.errors_today}건")


def bal_log_line(bal: Balance, positions: list[Position], base: float) -> str:
    return (f"asset={bal.asset:.2f} dps={bal.deposit:.2f} pnl={bal.eval_pnl:.2f} "
            f"ret={pct(day_return(bal.asset, base))} pos={len(positions)}")
