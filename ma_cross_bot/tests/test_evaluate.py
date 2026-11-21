"""순서 7 테스트: 구간 분할, 워밍업, 단순 보유 손계산, 연도별 표, 최종 판정, 산출물."""
import math

import numpy as np
import pandas as pd
import pytest

from backtest.engine import run_backtest
from backtest.evaluate import buy_and_hold, evaluate, save_evaluation, split_date, yearly_table
from backtest.sample import make_sample_ohlcv
from tests.test_backtest import cfg, scenario_df

D = pd.bdate_range("2024-01-01", periods=10)


def multi(n=3, periods=900):
    return {f"S{i}": make_sample_ohlcv(f"S{i}", seed=10 + i, periods=periods) for i in range(n)}


def test_split_date_by_ratio():
    data = {"A": scenario_df()}
    assert split_date(data, 0.7) == D[7]
    with pytest.raises(ValueError):
        split_date(data, 1.0)


def test_period_run_uses_warmup_and_starts_fresh():
    # 골든크로스는 idx4. 거래 구간을 idx3부터 시작해도 이평선은 이전 데이터로 계산돼 같은 거래가 나온다
    full = run_backtest({"A": scenario_df()}, cfg())
    part = run_backtest({"A": scenario_df()}, cfg(), start=D[3])
    assert part.equity.index[0] == D[3] and part.equity["equity"].iloc[0] == 1_000_000
    pd.testing.assert_frame_equal(part.trades, full.trades)


def test_period_end_leaves_open_position():
    res = run_backtest({"A": scenario_df()}, cfg(), end=D[6])
    assert res.trades.empty and len(res.open_positions) == 1
    assert res.equity.index[-1] == D[6]


def test_buy_and_hold_hand_calculated():
    bh = buy_and_hold({"A": scenario_df()}, cfg())
    unit = 10_500 * 1.01 * 1.001                  # 첫날 시가 + 슬리피지 + 수수료
    qty = math.floor(1_000_000 / unit)            # 94주
    assert qty == 94
    assert bh.iloc[0] == pytest.approx(1_000_000 - qty * unit + qty * 10_000)
    assert bh.iloc[-1] == pytest.approx(1_000_000 - qty * unit + qty * 8_000)


def test_buy_and_hold_equal_weight_and_late_listing():
    a = scenario_df()
    b = scenario_df().iloc[3:].reset_index(drop=True)          # B는 idx3부터 상장
    bh = buy_and_hold({"A": a, "B": b}, cfg(backtest={"commission_rate": 0, "slippage_pct": 0}))
    # 첫날: A 47주(50만/10,500) + B 몫 50만은 현금
    assert bh.iloc[0] == pytest.approx(1_000_000 - 47 * 10_500 + 47 * 10_000)
    # idx3: B를 시가 9,500에 52주 매수
    exp = 1_000_000 - 47 * 10_500 - 52 * 9_500 + 47 * 9_000 + 52 * 9_000
    assert bh.loc[D[3]] == pytest.approx(exp)


def test_yearly_returns_compound_to_total():
    data = multi()
    c = cfg(strategy={"short_window": 20, "long_window": 55}, risk={"position_pct": 0.3})
    res = run_backtest(data, c)
    bh = buy_and_hold(data, c)
    y = yearly_table(res, bh)
    total = res.equity["equity"].iloc[-1] / res.initial_capital - 1
    assert np.prod(1 + y["수익률"]) - 1 == pytest.approx(total)
    assert np.prod(1 + y["BH수익률"]) - 1 == pytest.approx(bh.iloc[-1] / res.initial_capital - 1)
    assert y["청산거래"].sum() == len(res.trades)
    assert list(y["연도"]) == sorted(set(res.equity.index.year))


def test_evaluate_periods_and_judgement(tmp_path):
    data = multi()
    c = cfg(strategy={"short_window": 20, "long_window": 55}, risk={"position_pct": 0.3},
            backtest={"train_ratio": 0.7}, pass_criteria={"max_drawdown": 0.99, "min_trades": 1})
    ev = evaluate(data, c)
    assert list(ev.periods["구간"]) == ["전체", "학습", "검증"]
    assert ev.train.equity.index[-1] < ev.split_date == ev.test.equity.index[0]
    assert ev.test.equity["equity"].iloc[0] == pytest.approx(c["backtest"]["initial_capital"], rel=0.01)
    assert ev.passed
    # 검증 구간 MDD 한도를 아주 작게 → 최종 미통과, 사유에 검증 구간 표시
    strict = evaluate(data, cfg(strategy={"short_window": 20, "long_window": 55}, risk={"position_pct": 0.3},
                                pass_criteria={"max_drawdown": 0.0001, "min_trades": 1}))
    assert not strict.passed and any(f.startswith("[검증 구간]") for f in strict.report.failures)

    paths = save_evaluation(ev, tmp_path, "테스트")
    for k in ("periods", "yearly", "trades_train", "trades_test", "summary", "chart", "trades"):
        assert paths[k].exists() and paths[k].stat().st_size > 0
    text = paths["summary"].read_text(encoding="utf-8")
    assert "[구간별 성과]" in text and "[연도별 성과]" in text
