"""일자별 이벤트 방식 백테스트 엔진. (계획서 5-4)

하루 처리 순서 (거래일 T):
  1. 체결: T-1일 장 마감 후 만든 주문을 T일 시가로 체결 (매도 먼저, 그다음 매수)
     - 매수가 = 시가 × (1 + 슬리피지), 비용 = 수수료
     - 매도가 = 시가 × (1 − 슬리피지), 비용 = 수수료 + 매도 거래세
     - 해당 종목에 T일 봉이 없으면(거래정지 등) 다음 봉까지 주문을 미룬다
     - 시가 갭으로 현금이 모자라면 살 수 있는 만큼만 사고, 0주면 취소(거부 기록)
  2. 평가: T일 종가로 총자산 기록 (봉이 없는 보유 종목은 마지막 종가)
  3. 신호 → 리스크: T일 확정 종가까지의 신호로 T+1일 주문 명세 생성

미래 데이터 미사용: 신호는 strategy.add_signals(과거만 참조, 테스트로 보장), 체결은 항상 다음 봉 시가.
결정적: 날짜·종목코드 순으로만 순회하고 난수를 쓰지 않는다.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

import pandas as pd

from risk.manager import (AccountState, Order, Position, Quote, Rejection, RiskManager, RiskParams)
from strategy.ma_cross import Signal, add_signals_from_config

log = logging.getLogger(__name__)

R_FILL_CASH = "체결 시 잔고 부족"


@dataclass(frozen=True)
class Costs:
    commission_rate: float = 0.00015
    sell_tax_rate: float = 0.0018
    slippage_pct: float = 0.001

    @classmethod
    def from_config(cls, bt: dict) -> "Costs":
        return cls(float(bt.get("commission_rate", 0)), float(bt.get("sell_tax_rate", 0)),
                   float(bt.get("slippage_pct", 0)))


@dataclass
class _Lot:
    qty: int
    entry_date: pd.Timestamp
    entry_price: float        # 슬리피지 반영 체결가
    entry_cost: float         # 매수 수수료
    entry_index: int          # 거래일 번호 (보유일 계산용)


@dataclass
class BacktestResult:
    trades: pd.DataFrame          # 청산된 거래
    open_positions: pd.DataFrame  # 기간 끝에 남은 보유 (종가 평가)
    equity: pd.DataFrame          # date, cash, holdings, equity, n_positions
    orders: pd.DataFrame          # 리스크 단계가 만든 주문 명세 전체
    rejections: pd.DataFrame      # 거부 기록 전체 (리스크 + 체결)
    signals: dict[str, pd.DataFrame] = field(default_factory=dict)
    initial_capital: float = 0.0
    config: dict = field(default_factory=dict)


TRADE_COLS = ["code", "entry_date", "entry_price", "exit_date", "exit_price", "qty", "exit_reason",
              "gross_pnl", "costs", "pnl", "return_pct", "holding_days"]


def run_backtest(data: dict[str, pd.DataFrame], config: dict, start=None, end=None) -> BacktestResult:
    """data: {종목코드: 정제된 일봉 DataFrame(fetch_daily 출력)}, config: config.yaml 전체 dict.

    start/end를 주면 그 구간에서만 거래한다(초기 자본으로 새로 시작). 이동평균은 구간 이전
    데이터로 미리 계산되므로(워밍업) 구간 첫날부터 신호가 나올 수 있다. 구간 끝 이후 데이터는
    신호 계산에도 영향을 주지 않는다(add_signals가 과거만 참조).
    """
    if not data:
        raise ValueError("백테스트할 데이터가 없습니다.")
    bt = config.get("backtest", {})
    costs = Costs.from_config(bt)
    rm = RiskManager(RiskParams.from_config(config))
    capital = float(bt.get("initial_capital", 10_000_000))

    # 신호 미리 계산 (add_signals는 과거만 참조하므로 전체 계산 후 날짜별로 꺼내도 동일)
    sig = {code: add_signals_from_config(df, config["strategy"]).set_index("date")
           for code, df in sorted(data.items()) if not df.empty}
    dates = sorted(set().union(*(s.index for s in sig.values())))
    if start is not None:
        dates = [d for d in dates if d >= pd.Timestamp(start)]
    if end is not None:
        dates = [d for d in dates if d <= pd.Timestamp(end)]
    if not dates:
        raise ValueError("지정한 구간에 거래일이 없습니다.")

    cash = capital
    lots: dict[str, _Lot] = {}
    last_close: dict[str, float] = {}
    pending: list[Order] = []
    all_orders: list[Order] = []
    rejections: list[Rejection] = []
    trades: list[dict] = []
    equity_rows: list[dict] = []
    prev_equity: float | None = None

    for i, d in enumerate(dates):
        bars = {c: s.loc[d] for c, s in sig.items() if d in s.index}

        # 1) 체결 (매도 → 매수, 같은 쪽 안에서는 주문 순서 유지)
        still: list[Order] = []
        for o in sorted(pending, key=lambda o: 0 if o.side == "sell" else 1):
            bar = bars.get(o.code)
            if bar is None or float(bar["volume"]) <= 0:
                still.append(o)            # 봉 없음/거래정지 → 다음 봉으로
                continue
            op = float(bar["open"])
            if o.side == "sell":
                lot = lots.pop(o.code, None)
                if lot is None:
                    continue
                px = op * (1 - costs.slippage_pct)
                amt = lot.qty * px
                fee = amt * (costs.commission_rate + costs.sell_tax_rate)
                cash += amt - fee
                gross = (px - lot.entry_price) * lot.qty
                tc = lot.entry_cost + fee
                trades.append({"code": o.code, "entry_date": lot.entry_date, "entry_price": lot.entry_price,
                               "exit_date": d, "exit_price": px, "qty": lot.qty, "exit_reason": o.reason,
                               "gross_pnl": gross, "costs": tc, "pnl": gross - tc,
                               "return_pct": (gross - tc) / (lot.entry_price * lot.qty + lot.entry_cost),
                               "holding_days": i - lot.entry_index})
            else:
                if o.code in lots:
                    continue
                px = op * (1 + costs.slippage_pct)
                unit = px * (1 + costs.commission_rate)
                qty = o.qty if o.qty * unit <= cash else math.floor(cash / unit)
                if qty <= 0:
                    rejections.append(Rejection(d, o.code, "buy", R_FILL_CASH,
                                                f"시가 {op:,.0f}원, 현금 {cash:,.0f}원"))
                    continue
                fee = qty * px * costs.commission_rate
                cash -= qty * px + fee
                lots[o.code] = _Lot(qty, d, px, fee, i)
        pending = still

        # 2) 평가
        for c, bar in bars.items():
            last_close[c] = float(bar["close"])
        holdings = sum(l.qty * last_close.get(c, l.entry_price) for c, l in lots.items())
        equity = cash + holdings
        equity_rows.append({"date": d, "cash": cash, "holdings": holdings, "equity": equity,
                            "n_positions": len(lots)})

        # 3) 신호 → 리스크 → 다음 날 주문
        signals = []
        quotes: dict[str, Quote] = {}
        for c, bar in bars.items():
            quotes[c] = Quote(close=float(bar["close"]), volume=int(bar["volume"]), value=float(bar["value"]))
            if bar["buy_signal"] or bar["sell_signal"]:
                signals.append(Signal(c, d, "buy" if bar["buy_signal"] else "sell", float(bar["close"]),
                                      float(bar["ma_short"]), float(bar["ma_long"])))
        for c in lots:            # 오늘 봉 없는 보유 종목: 마지막 종가로 평가, 거래정지 표시
            quotes.setdefault(c, Quote(close=last_close.get(c, lots[c].entry_price), suspended=True))
        pending_codes = {(o.code, o.side) for o in pending}
        account = AccountState(cash=cash, day_start_equity=prev_equity, positions={
            c: Position(l.qty, l.entry_price, l.entry_date) for c, l in lots.items()
            if (c, "sell") not in pending_codes})   # 이미 매도 대기 중이면 중복 매도 방지
        if i == len(dates) - 1:
            prev_equity = equity
            break                 # 마지막 날 주문은 체결할 봉이 없으므로 만들지 않는다
        dec = rm.evaluate(d, signals, account, quotes)
        new = [o for o in dec.orders if (o.code, o.side) not in pending_codes]
        all_orders.extend(new)
        pending.extend(new)
        rejections.extend(dec.rejections)
        prev_equity = equity

    last = dates[-1]
    open_pos = pd.DataFrame([{"code": c, "entry_date": l.entry_date, "entry_price": l.entry_price, "qty": l.qty,
                              "last_close": last_close.get(c, l.entry_price),
                              "unrealized_pnl": (last_close.get(c, l.entry_price) - l.entry_price) * l.qty
                              - l.entry_cost, "holding_days": len(dates) - 1 - l.entry_index}
                             for c, l in sorted(lots.items())],
                            columns=["code", "entry_date", "entry_price", "qty", "last_close",
                                     "unrealized_pnl", "holding_days"])
    log.info("백테스트 완료: %s ~ %s, 종목 %d, 청산 거래 %d건, 미청산 %d건",
             dates[0].strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d"), len(sig), len(trades), len(lots))
    return BacktestResult(
        trades=pd.DataFrame(trades, columns=TRADE_COLS),
        open_positions=open_pos,
        equity=pd.DataFrame(equity_rows).set_index("date"),
        orders=pd.DataFrame([o.__dict__ for o in all_orders], columns=list(Order.__dataclass_fields__)),
        rejections=pd.DataFrame([r.__dict__ for r in rejections], columns=list(Rejection.__dataclass_fields__)),
        signals={c: s.reset_index() for c, s in sig.items()},
        initial_capital=capital, config=config)
