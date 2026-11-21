"""리스크 단위 테스트 (계획서 8장): 잔고 부족, 최대 종목 수, 중복 보유, 0주, 손절, 일일 손실 한도, 필터, 우선순위."""
import pandas as pd
import pytest

from risk.manager import (R_CASH, R_DAILY_LOSS, R_DUP_SIGNAL, R_HELD, R_MANAGED, R_MAX_POS,
                          R_MIN_VALUE, R_NOT_HELD, R_SUSPENDED, R_ZERO_QTY, AccountState,
                          Position, Quote, RiskManager, RiskParams)
from strategy.ma_cross import Signal

D = pd.Timestamp("2024-03-04")


def sig(code, side="buy", close=10_000, ms=105.0, ml=100.0):
    return Signal(code, D, side, close, ms, ml)


def q(close=10_000, value=5_000, volume=1000, **kw):
    return Quote(close=close, volume=volume, value=value, **kw)


def rm(**kw):
    base = dict(position_pct=0.10, max_positions=5, stop_loss_pct=0.08, daily_loss_limit_pct=0.03,
                min_trading_value=1_000_000_000, trading_value_unit=1_000_000, exit_rule="both")
    base.update(kw)
    return RiskManager(RiskParams(**base))


def reasons(dec):
    return {(r.code, r.reason) for r in dec.rejections}


def test_quantity_is_floor_of_budget_over_price():
    acct = AccountState(cash=10_000_000)
    dec = rm().evaluate(D, [sig("A", close=33_000)], acct, {"A": q(close=33_000)})
    (o,) = dec.orders
    assert (o.side, o.qty, o.order_type, o.reason) == ("buy", 30, "market_open", "골든크로스")  # 1,000,000/33,000=30.3
    assert o.ref_price == 33_000
    assert o.stop_price == pytest.approx(33_000 * 0.92)
    assert not dec.rejections


def test_budget_uses_total_equity_including_positions():
    acct = AccountState(cash=5_000_000, positions={"X": Position(500, 10_000)})
    dec = rm().evaluate(D, [sig("A")], acct, {"A": q(), "X": q(close=10_000)})
    assert dec.orders[0].qty == 100      # 총자산 1천만 × 10% ÷ 1만


def test_zero_quantity_rejected():
    acct = AccountState(cash=1_000_000)
    dec = rm().evaluate(D, [sig("A", close=200_000)], acct, {"A": q(close=200_000)})
    assert not dec.orders and reasons(dec) == {("A", R_ZERO_QTY)}


def test_insufficient_cash_rejected():
    # 총자산은 크지만 현금이 거의 없음
    acct = AccountState(cash=100_000, positions={"X": Position(990, 10_000)})
    dec = rm().evaluate(D, [sig("A")], acct, {"A": q(), "X": q()})
    assert not dec.orders and reasons(dec) == {("A", R_CASH)}


def test_cash_includes_buy_costs_and_is_consumed_in_order():
    acct = AccountState(cash=2_000_000)
    # 총자산 200만 × 50% = 100만 → 100주 × 1만 × (1+0.01) = 101만. 두 번째는 현금 99만으로 부족
    dec = rm(position_pct=0.5, buy_cost_rate=0.01).evaluate(
        D, [sig("A"), sig("B")], acct, {"A": q(value=9_000), "B": q(value=8_000)})
    assert [o.code for o in dec.orders] == ["A"]
    assert reasons(dec) == {("B", R_CASH)}


def test_max_positions_exceeded():
    pos = {c: Position(10, 10_000) for c in ("P1", "P2", "P3", "P4")}
    acct = AccountState(cash=10_000_000, positions=pos)
    quotes = {c: q() for c in pos} | {"A": q(value=9_000), "B": q(value=8_000)}
    dec = rm().evaluate(D, [sig("B"), sig("A")], acct, quotes)
    assert [o.code for o in dec.orders] == ["A"]          # 거래대금 큰 A가 먼저 남은 1자리
    assert reasons(dec) == {("B", R_MAX_POS)}


def test_selling_frees_a_slot_but_not_cash():
    pos = {c: Position(10, 10_000) for c in ("P1", "P2", "P3", "P4", "P5")}
    acct = AccountState(cash=10_000_000, positions=pos)
    quotes = {c: q() for c in pos} | {"A": q()}
    dec = rm().evaluate(D, [sig("P1", "sell"), sig("A")], acct, quotes)
    assert {(o.code, o.side) for o in dec.orders} == {("P1", "sell"), ("A", "buy")}


def test_already_held_and_duplicate_signal_rejected():
    acct = AccountState(cash=10_000_000, positions={"A": Position(10, 10_000)})
    dec = rm().evaluate(D, [sig("A"), sig("B"), sig("B")], acct, {"A": q(), "B": q()})
    assert [o.code for o in dec.orders] == ["B"]
    assert reasons(dec) == {("A", R_HELD), ("B", R_DUP_SIGNAL)}


def test_filters_suspended_managed_min_value():
    acct = AccountState(cash=10_000_000)
    quotes = {"S": q(volume=0), "T": q(suspended=True), "M": q(managed=True), "L": q(value=999), "OK": q()}
    dec = rm().evaluate(D, [sig(c) for c in quotes], acct, quotes)
    assert [o.code for o in dec.orders] == ["OK"]
    assert reasons(dec) == {("S", R_SUSPENDED), ("T", R_SUSPENDED), ("M", R_MANAGED), ("L", R_MIN_VALUE)}


def test_trading_value_unit_conversion():
    # value=1000 × 단위 100만원 = 10억 → 기준(10억) 통과; 단위가 1원이면 미달
    acct = AccountState(cash=10_000_000)
    assert rm().evaluate(D, [sig("A")], acct, {"A": q(value=1000)}).orders
    dec = rm(trading_value_unit=1).evaluate(D, [sig("A")], acct, {"A": q(value=1000)})
    assert reasons(dec) == {("A", R_MIN_VALUE)}


def test_priority_signal_strength_and_code():
    pos = {c: Position(10, 10_000) for c in ("P1", "P2", "P3", "P4")}
    acct = AccountState(cash=10_000_000, positions=pos)
    quotes = {c: q() for c in pos} | {"A": q(value=9_000), "B": q(value=1_000)}
    sigs = [sig("A", ms=101, ml=100), sig("B", ms=120, ml=100)]
    assert rm(priority="signal_strength_desc").evaluate(D, sigs, acct, quotes).orders[0].code == "B"
    assert rm(priority="code_asc").evaluate(D, sigs, acct, quotes).orders[0].code == "A"


def test_stop_loss_triggers_at_threshold():
    acct = AccountState(cash=0, positions={"A": Position(50, 10_000), "B": Position(5, 10_000)})
    quotes = {"A": q(close=9_200), "B": q(close=9_201)}     # 손절가 9,200
    dec = rm().evaluate(D, [], acct, quotes)
    (o,) = dec.orders
    assert (o.code, o.side, o.qty, o.reason, o.order_type) == ("A", "sell", 50, "손절", "market_open")


def test_stop_loss_and_dead_cross_same_day_single_order():
    acct = AccountState(cash=0, positions={"A": Position(50, 10_000)})
    dec = rm().evaluate(D, [sig("A", "sell", close=9_000)], acct, {"A": q(close=9_000)})
    assert [(o.code, o.reason) for o in dec.orders] == [("A", "손절")]


def test_exit_rule_controls_stop_loss_and_dead_cross():
    acct = AccountState(cash=0, positions={"A": Position(50, 10_000), "B": Position(5, 10_000)})
    quotes = {"A": q(close=9_000), "B": q()}
    sigs = [sig("B", "sell")]
    dc = rm(exit_rule="dead_cross").evaluate(D, sigs, acct, quotes)
    assert [(o.code, o.reason) for o in dc.orders] == [("B", "데드크로스")]   # 손절 없음
    sl = rm(exit_rule="stop_loss_only").evaluate(D, sigs, acct, quotes)
    assert [(o.code, o.reason) for o in sl.orders] == [("A", "손절")]       # 데드크로스 무시
    assert rm(exit_rule="dead_cross").evaluate(D, [sig("A")], AccountState(10_000_000), {"A": q()}) \
        .orders[0].stop_price is None


def test_sell_signal_for_unheld_is_recorded():
    dec = rm().evaluate(D, [sig("Z", "sell")], AccountState(cash=1_000_000), {"Z": q()})
    assert not dec.orders and reasons(dec) == {("Z", R_NOT_HELD)}


def test_daily_loss_limit_blocks_buys_but_not_stop_loss():
    acct = AccountState(cash=5_000_000, positions={"X": Position(500, 10_000)}, day_start_equity=10_000_000)
    quotes = {"X": q(close=9_000), "A": q()}                 # 총자산 950만 → -5%
    dec = rm().evaluate(D, [sig("A")], acct, quotes)
    assert [(o.code, o.reason) for o in dec.orders] == [("X", "손절")]
    assert reasons(dec) == {("A", R_DAILY_LOSS)}


def test_account_not_modified_and_frames():
    acct = AccountState(cash=10_000_000, positions={"X": Position(10, 10_000)})
    dec = rm().evaluate(D, [sig("A"), sig("X")], acct, {"A": q(), "X": q()})
    assert acct.cash == 10_000_000 and list(acct.positions) == ["X"]
    assert list(dec.orders_frame()["code"]) == ["A"]
    assert list(dec.rejections_frame()["reason"]) == [R_HELD]


def test_params_from_config_and_validation():
    cfg = {"risk": {"position_pct": 0.2, "max_positions": 3, "priority": "code_asc"},
           "strategy": {"exit_rule": "both"},
           "backtest": {"commission_rate": 0.00015, "slippage_pct": 0.001}}
    p = RiskParams.from_config(cfg)
    assert (p.position_pct, p.max_positions, p.exit_rule) == (0.2, 3, "both")
    assert p.buy_cost_rate == pytest.approx(0.00115)
    for bad in ({"position_pct": 0}, {"max_positions": 0}, {"stop_loss_pct": 1}, {"priority": "x"}):
        with pytest.raises(ValueError):
            RiskParams(**bad)
