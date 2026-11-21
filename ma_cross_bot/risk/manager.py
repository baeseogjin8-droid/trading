"""신호를 주문 명세로 바꾸고 한도를 검사한다. (계획서 5-3)

흐름 (하루 한 번, T일 장 마감 후 확정 종가 기준):
  1. 보유 종목 매도: 손절(exit_rule이 stop_loss_only/both일 때), 데드크로스 매도 신호
  2. 일일 손실 한도 검사: 넘으면 그날 신규 매수 전부 거부
  3. 매수 후보 필터: 중복 보유, 같은 날 중복 신호, 거래정지/관리종목, 최소 거래대금
  4. 우선순위 정렬 후 수량 계산: floor(총자산 × 1회 투입 비중 ÷ 기준가), 0주면 거부
  5. 보유 종목 수 한도, 잔고 검사

주문은 모두 T+1일 시가 체결을 가정한다(order_type="market_open"). 기준가는 T일 종가.
보수적 가정: 같은 날 매도 예정 종목은 보유 슬롯에서 빼지만, 매도 대금은 현금으로 치지 않는다
(체결 전이므로).

실계좌 연동(AccountProvider 구현)은 5단계(실행)에서 한다. 여기서는 인터페이스만 정의한다.
"""
from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass, field
from typing import Iterable, Protocol

import pandas as pd

log = logging.getLogger(__name__)

PRIORITIES = ("trading_value_desc", "signal_strength_desc", "code_asc")
STOP_LOSS_RULES = ("stop_loss_only", "both")      # 손절을 적용하는 exit_rule
DEAD_CROSS_RULES = ("dead_cross", "both")         # 데드크로스 매도를 적용하는 exit_rule

# 거부 사유
R_HELD = "중복 보유"
R_DUP_SIGNAL = "같은 날 중복 신호"
R_SUSPENDED = "거래정지"
R_MANAGED = "관리종목"
R_NO_QUOTE = "시세 없음"
R_MIN_VALUE = "최소 거래대금 미달"
R_DAILY_LOSS = "일일 손실 한도 초과"
R_MAX_POS = "최대 보유 종목 수 초과"
R_ZERO_QTY = "수량 0주"
R_CASH = "잔고 부족"
R_NOT_HELD = "미보유 종목 매도 신호"


# ---------------------------------------------------------------- 입력 자료형
@dataclass(frozen=True)
class Quote:
    """T일 확정 시세. value는 LS 원본 단위(trading_value_unit을 곱해 원으로 환산)."""
    close: float
    volume: int = 0
    value: float = 0
    suspended: bool = False      # 거래정지 (volume==0 이어도 거래정지로 본다)
    managed: bool = False        # 관리종목


@dataclass
class Position:
    qty: int
    avg_price: float
    entry_date: pd.Timestamp | None = None


@dataclass
class AccountState:
    """계좌 상태. 백테스트에서는 가상 계좌, 실계좌는 AccountProvider가 채운다."""
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    day_start_equity: float | None = None   # 전일 종가 기준 총자산 (일일 손실 한도용)

    def equity(self, quotes: dict[str, Quote]) -> float:
        """총자산 = 현금 + 보유 평가액(T일 종가, 시세 없으면 평균단가)."""
        total = self.cash
        for code, p in self.positions.items():
            q = quotes.get(code)
            total += p.qty * (q.close if q else p.avg_price)
        return total


class AccountProvider(Protocol):
    """실계좌 조회 인터페이스 (예수금, 잔고 TR). 구현은 5단계."""

    def get_account(self) -> AccountState: ...


@dataclass(frozen=True)
class RiskParams:
    position_pct: float = 0.10
    max_positions: int = 5
    stop_loss_pct: float = 0.08
    daily_loss_limit_pct: float = 0.03
    min_trading_value: float = 1_000_000_000      # 원
    priority: str = "trading_value_desc"
    exit_rule: str = "dead_cross"
    # TODO(사양 미확인): t8451 value(거래대금) 단위. 문서 예시상 백만원 추정 → 1_000_000.
    #   `main.py ls-test` 출력의 종가×거래량과 비교해 확정할 것.
    trading_value_unit: float = 1_000_000
    buy_cost_rate: float = 0.0                    # 잔고 검사용 매수 비용률(수수료+슬리피지)

    def __post_init__(self):
        if not 0 < self.position_pct <= 1:
            raise ValueError("position_pct는 0~1 사이여야 합니다.")
        if self.max_positions < 1:
            raise ValueError("max_positions는 1 이상이어야 합니다.")
        if not 0 <= self.stop_loss_pct < 1:
            raise ValueError("stop_loss_pct는 0 이상 1 미만이어야 합니다.")
        if self.priority not in PRIORITIES:
            raise ValueError(f"지원하지 않는 priority: {self.priority} (가능: {', '.join(PRIORITIES)})")

    @classmethod
    def from_config(cls, cfg: dict) -> "RiskParams":
        """config 전체(dict)에서 risk/strategy/backtest 값을 모은다."""
        r, s, b = cfg.get("risk", {}), cfg.get("strategy", {}), cfg.get("backtest", {})
        kw = {k: r[k] for k in ("position_pct", "max_positions", "stop_loss_pct", "daily_loss_limit_pct",
                                "min_trading_value", "priority", "trading_value_unit") if k in r}
        kw["exit_rule"] = s.get("exit_rule", "dead_cross")
        kw["buy_cost_rate"] = float(b.get("commission_rate", 0)) + float(b.get("slippage_pct", 0))
        return cls(**kw)


# ---------------------------------------------------------------- 출력 자료형
@dataclass(frozen=True)
class Order:
    """주문 명세. 실제 전송은 하지 않는다(DRY_RUN, 5단계 범위)."""
    date: pd.Timestamp            # 신호일 T (체결은 T+1 시가 가정)
    code: str
    side: str                     # "buy" | "sell"
    qty: int
    order_type: str               # "market_open"
    ref_price: float              # 기준가 = T일 종가
    stop_price: float | None      # 매수 시 손절가 (손절 미적용이면 None)
    reason: str                   # 골든크로스 / 데드크로스 / 손절


@dataclass(frozen=True)
class Rejection:
    date: pd.Timestamp
    code: str
    side: str
    reason: str
    detail: str = ""


@dataclass
class RiskDecision:
    orders: list[Order] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)

    def orders_frame(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(o) for o in self.orders],
                            columns=list(Order.__dataclass_fields__))

    def rejections_frame(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(r) for r in self.rejections],
                            columns=list(Rejection.__dataclass_fields__))


# ---------------------------------------------------------------- 리스크 관리
class RiskManager:
    def __init__(self, params: RiskParams | dict):
        self.p = params if isinstance(params, RiskParams) else RiskParams(**params)

    @property
    def stop_loss_enabled(self) -> bool:
        return self.p.exit_rule in STOP_LOSS_RULES and self.p.stop_loss_pct > 0

    def stop_price(self, entry_price: float) -> float | None:
        return entry_price * (1 - self.p.stop_loss_pct) if self.stop_loss_enabled else None

    def evaluate(self, date, signals: Iterable, account: AccountState,
                 quotes: dict[str, Quote]) -> RiskDecision:
        """T일 신호(strategy.ma_cross.Signal 목록)와 계좌 상태로 주문 명세와 거부 기록을 만든다.

        account는 수정하지 않는다. 체결 반영은 백테스트 엔진(또는 5단계 실행부)이 한다.
        """
        date = pd.Timestamp(date)
        signals = list(signals)
        dec = RiskDecision()

        # 1) 매도: 손절 → 데드크로스 (한 종목당 매도 주문 하나)
        selling: set[str] = set()
        for code in sorted(account.positions):
            pos, q = account.positions[code], quotes.get(code)
            if q is None or pos.qty <= 0:
                continue
            sp = self.stop_price(pos.avg_price)
            if sp is not None and q.close <= sp:
                dec.orders.append(Order(date, code, "sell", pos.qty, "market_open", q.close, None, "손절"))
                selling.add(code)
        if self.p.exit_rule in DEAD_CROSS_RULES:
            for s in sorted((s for s in signals if s.side == "sell"), key=lambda s: s.code):
                if s.code in selling:
                    continue
                pos = account.positions.get(s.code)
                if pos is None or pos.qty <= 0:
                    self._reject(dec, date, s.code, "sell", R_NOT_HELD)
                    continue
                dec.orders.append(Order(date, s.code, "sell", pos.qty, "market_open", s.close, None, "데드크로스"))
                selling.add(s.code)

        # 2) 매수 후보
        buys = [s for s in signals if s.side == "buy"]
        if not buys:
            return dec
        equity = account.equity(quotes)
        if self.p.daily_loss_limit_pct > 0 and account.day_start_equity:
            ret = equity / account.day_start_equity - 1
            if ret <= -self.p.daily_loss_limit_pct:
                for s in sorted(buys, key=lambda s: s.code):
                    self._reject(dec, date, s.code, "buy", R_DAILY_LOSS, f"당일 {ret:.2%}")
                return dec

        # 3) 필터
        seen: set[str] = set()
        cands = []
        for s in sorted(buys, key=lambda s: s.code):
            q = quotes.get(s.code)
            reason, detail = None, ""
            if s.code in seen:
                reason = R_DUP_SIGNAL
            elif s.code in account.positions and account.positions[s.code].qty > 0:
                reason = R_HELD
            elif q is None:
                reason = R_NO_QUOTE
            elif q.suspended or q.volume <= 0:
                reason = R_SUSPENDED
            elif q.managed:
                reason = R_MANAGED
            elif self.trading_value_krw(q) < self.p.min_trading_value:
                reason = R_MIN_VALUE
                detail = f"{self.trading_value_krw(q):,.0f}원 < {self.p.min_trading_value:,.0f}원"
            seen.add(s.code)
            if reason:
                self._reject(dec, date, s.code, "buy", reason, detail)
            else:
                cands.append((s, q))

        # 4) 우선순위 → 5) 수량, 슬롯, 잔고
        cands.sort(key=self._priority_key)
        held_after_sells = sum(1 for c, p in account.positions.items() if p.qty > 0 and c not in selling)
        slots = self.p.max_positions - held_after_sells
        cash = account.cash
        budget = equity * self.p.position_pct
        for s, q in cands:
            ref = q.close
            if slots <= 0:
                self._reject(dec, date, s.code, "buy", R_MAX_POS, f"한도 {self.p.max_positions}종목")
                continue
            qty = math.floor(budget / ref)
            if qty <= 0:
                self._reject(dec, date, s.code, "buy", R_ZERO_QTY, f"배정 {budget:,.0f}원 < 기준가 {ref:,.0f}원")
                continue
            cost = qty * ref * (1 + self.p.buy_cost_rate)
            if cost > cash:
                self._reject(dec, date, s.code, "buy", R_CASH, f"필요 {cost:,.0f}원 > 현금 {cash:,.0f}원")
                continue
            dec.orders.append(Order(date, s.code, "buy", qty, "market_open", ref, self.stop_price(ref), "골든크로스"))
            cash -= cost
            slots -= 1
        return dec

    def trading_value_krw(self, q: Quote) -> float:
        return float(q.value) * self.p.trading_value_unit

    def _priority_key(self, item):
        s, q = item
        if self.p.priority == "trading_value_desc":
            return (-self.trading_value_krw(q), s.code)
        if self.p.priority == "signal_strength_desc":   # 장기 이평 대비 단기 이평 괴리율
            return (-((s.ma_short - s.ma_long) / s.ma_long if s.ma_long else 0.0), s.code)
        return (s.code,)

    @staticmethod
    def _reject(dec: RiskDecision, date, code, side, reason, detail=""):
        dec.rejections.append(Rejection(date, code, side, reason, detail))
        (log.debug if reason == R_NOT_HELD else log.info)("거부 %s %s %s: %s%s", date.strftime("%Y-%m-%d"), code, side, reason,
                 f" ({detail})" if detail else "")
