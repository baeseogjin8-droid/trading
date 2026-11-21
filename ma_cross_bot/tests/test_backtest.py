"""백테스트 테스트 (계획서 8장): 손계산 시나리오 일치, 비용 반영, 미래 데이터 미사용, 결정성, 리포트."""
import copy

import numpy as np
import pandas as pd
import pytest

from backtest.engine import run_backtest
from backtest.report import compute_metrics, evaluate_pass, make_report, max_drawdown, save_outputs
from backtest.sample import make_sample_ohlcv

# 단기 2 / 장기 3 이평으로 손계산 가능한 시나리오 (가격 ×1000)
#  idx    0   1  2  3   4   5   6  7  8  9
CLOSES = [10, 9, 8, 9, 11, 12, 11, 9, 8, 8]
#  MA2: -, 9.5, 8.5, 8.5, 10, 11.5, 11.5, 10, 8.5, 8
#  MA3: -, -, 9, 8.67, 9.33, 10.67, 11.33, 10.67, 9.33, 8.33
#  골든크로스 idx4 → idx5 시가 매수, 데드크로스 idx7 → idx8 시가 매도


def scenario_df(closes=CLOSES, volume_zero_at=()):
    c = np.asarray(closes, float) * 1000
    o = c + 500                       # 시가 = 종가 + 500 (체결가가 종가가 아님을 확인)
    vol = np.full(len(c), 1000)
    for i in volume_zero_at:
        vol[i] = 0
    return pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=len(c)), "open": o,
                         "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c,
                         "volume": vol, "value": 1})


def cfg(**over):
    c = {"strategy": {"short_window": 2, "long_window": 3, "ma_type": "sma", "price_field": "close",
                      "exit_rule": "dead_cross"},
         "risk": {"position_pct": 0.5, "max_positions": 5, "stop_loss_pct": 0.08,
                  "daily_loss_limit_pct": 0, "min_trading_value": 0, "priority": "code_asc"},
         "backtest": {"initial_capital": 1_000_000, "commission_rate": 0.001, "sell_tax_rate": 0.002,
                      "slippage_pct": 0.01},
         "pass_criteria": {"max_drawdown": 0.25, "min_trades": 1}}
    for k, v in over.items():
        c[k] = {**c[k], **v}
    return c


def test_hand_calculated_round_trip():
    res = run_backtest({"A": scenario_df()}, cfg())
    (t,) = res.trades.to_dict("records")
    d = pd.bdate_range("2024-01-01", periods=10)
    # 수량: 총자산 100만 × 50% ÷ 신호일 종가 11,000 = 45주
    assert t["qty"] == 45
    assert t["entry_date"] == d[5] and t["exit_date"] == d[8]
    assert t["entry_price"] == pytest.approx(12_500 * 1.01)       # 12,625
    assert t["exit_price"] == pytest.approx(8_500 * 0.99)         # 8,415
    assert t["gross_pnl"] == pytest.approx((8_415 - 12_625) * 45)  # -189,450
    buy_fee = 45 * 12_625 * 0.001                                  # 568.125
    sell_fee = 45 * 8_415 * (0.001 + 0.002)                        # 1,136.025
    assert t["costs"] == pytest.approx(buy_fee + sell_fee)
    assert t["pnl"] == pytest.approx(-189_450 - buy_fee - sell_fee)
    assert t["holding_days"] == 3 and t["exit_reason"] == "데드크로스"
    eq = res.equity["equity"]
    assert eq.iloc[-1] == pytest.approx(1_000_000 + t["pnl"])
    # 매수일 종가 평가: 현금 + 45주 × 12,000
    assert eq.loc[d[5]] == pytest.approx(1_000_000 - 45 * 12_625 - buy_fee + 45 * 12_000)
    assert eq.loc[d[4]] == 1_000_000          # 신호일에는 아직 체결 없음
    assert res.open_positions.empty


def test_stop_loss_sells_next_open():
    res = run_backtest({"A": scenario_df()}, cfg(strategy={"exit_rule": "both"}))
    (t,) = res.trades.to_dict("records")
    # idx6 종가 11,000 ≤ 12,625 × 0.92 = 11,615 → idx7 시가 9,500 매도
    assert t["exit_reason"] == "손절"
    assert t["exit_date"] == pd.bdate_range("2024-01-01", periods=10)[7]
    assert t["exit_price"] == pytest.approx(9_500 * 0.99)


def test_costs_reflected():
    free = run_backtest({"A": scenario_df()}, cfg(backtest={"commission_rate": 0, "sell_tax_rate": 0,
                                                            "slippage_pct": 0}))
    paid = run_backtest({"A": scenario_df()}, cfg())
    tf, tp = free.trades.iloc[0], paid.trades.iloc[0]
    assert tf["costs"] == 0 and tf["entry_price"] == 12_500 and tf["exit_price"] == 8_500
    assert tf["pnl"] == pytest.approx((8_500 - 12_500) * 45)
    assert tp["pnl"] < tf["pnl"]


def test_fill_delayed_when_no_trading():
    # idx8 거래량 0(거래정지) → 매도는 idx9 시가로 미뤄짐
    res = run_backtest({"A": scenario_df(volume_zero_at=[8])}, cfg())
    t = res.trades.iloc[0]
    assert t["exit_date"] == pd.bdate_range("2024-01-01", periods=10)[9]
    assert t["exit_price"] == pytest.approx(8_500 * 0.99)


def test_no_lookahead_truncated_future_gives_same_past():
    df = make_sample_ohlcv(periods=400, seed=3)
    c = cfg(strategy={"short_window": 20, "long_window": 55})
    full = run_backtest({"S": df}, c)
    for t in (150, 260, 330):
        part = run_backtest({"S": df.iloc[:t + 1]}, c)
        pd.testing.assert_frame_equal(part.equity, full.equity.iloc[:t + 1])


def test_future_price_change_does_not_affect_past():
    df = make_sample_ohlcv(periods=400, seed=3)
    bumped = df.copy()
    bumped.loc[300:, ["open", "high", "low", "close"]] *= 3
    c = cfg(strategy={"short_window": 20, "long_window": 55})
    a, b = run_backtest({"S": df}, c), run_backtest({"S": bumped}, c)
    pd.testing.assert_frame_equal(a.equity.iloc[:300], b.equity.iloc[:300])


def test_deterministic_and_config_not_modified():
    data = {"B": make_sample_ohlcv("B", seed=1, periods=600), "A": make_sample_ohlcv("A", seed=2, periods=600)}
    c = cfg(strategy={"short_window": 20, "long_window": 55})
    snap = copy.deepcopy(c)
    r1, r2 = run_backtest(data, c), run_backtest(dict(reversed(list(data.items()))), c)
    pd.testing.assert_frame_equal(r1.trades, r2.trades)
    pd.testing.assert_frame_equal(r1.equity, r2.equity)
    assert c == snap


def test_multi_stock_cash_never_negative_and_positions_capped():
    data = {f"S{i}": make_sample_ohlcv(f"S{i}", seed=i, periods=800) for i in range(6)}
    c = cfg(strategy={"short_window": 20, "long_window": 55}, risk={"position_pct": 0.3, "max_positions": 3})
    res = run_backtest(data, c)
    assert (res.equity["cash"] >= -1e-6).all()
    assert res.equity["n_positions"].max() <= 3
    assert len(res.trades) > 0


def test_max_drawdown_and_pass_criteria():
    eq = pd.Series([100, 120, 90, 130, 104])
    assert max_drawdown(eq) == pytest.approx(0.25)    # 120 → 90
    m = {"max_drawdown": 0.3, "n_trades": 5}
    ok, fails = evaluate_pass(m, {"max_drawdown": 0.25, "min_trades": 30})
    assert not ok and len(fails) == 2
    assert evaluate_pass({"max_drawdown": 0.1, "n_trades": 40}, {"max_drawdown": 0.25, "min_trades": 30})[0]


def test_metrics_and_outputs(tmp_path):
    res = run_backtest({"A": scenario_df()}, cfg())
    m = compute_metrics(res)
    assert m["n_trades"] == 1 and m["win_rate"] == 0
    assert m["total_return"] == pytest.approx(res.trades["pnl"].sum() / 1_000_000)
    rep = make_report(res)
    assert 0.18 < m["max_drawdown"] < 0.25 and rep.passed     # 낙폭 약 19%, 거래 1건 ≥ 최소 1건
    paths = save_outputs(res, rep, tmp_path, "테스트")
    for p in paths.values():
        assert p.exists() and p.stat().st_size > 0
    assert "누적 수익률" in paths["summary"].read_text(encoding="utf-8")
