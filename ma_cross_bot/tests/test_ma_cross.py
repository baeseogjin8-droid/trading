"""전략 단위 테스트 (계획서 8장): 교차 없음, 정확히 한 번, 같은 값 지속, 55일 미만, 미래 데이터 미사용."""
import numpy as np
import pandas as pd
import pytest

from strategy.ma_cross import add_signals, extract_signals, moving_average


def make_df(closes):
    closes = np.asarray(closes, dtype=float)
    return pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=len(closes)),
                         "open": closes, "high": closes, "low": closes, "close": closes,
                         "volume": 1000, "value": 1})


def v_shape(n_down=80, n_up=80):
    """하락 후 상승: 골든크로스가 정확히 한 번 생긴다."""
    return np.r_[np.linspace(200, 100, n_down), np.linspace(101, 250, n_up)]


def test_sma_matches_manual_mean():
    s = pd.Series(np.arange(1, 11, dtype=float))
    ma = moving_average(s, 3)
    assert ma.iloc[:2].isna().all()
    assert ma.iloc[2] == pytest.approx(2.0)
    assert ma.iloc[-1] == pytest.approx(9.0)


def test_no_cross_in_steady_uptrend():
    out = add_signals(make_df(np.linspace(100, 300, 150)))
    assert not out["buy_signal"].any()
    assert not out["sell_signal"].any()


def test_exactly_one_golden_cross_at_correct_day():
    df = make_df(v_shape())
    out = add_signals(df)
    hits = out.index[out["buy_signal"]].tolist()
    assert len(hits) == 1
    i = hits[0]
    # 정의대로 검증: 전일 short <= long, 당일 short > long
    assert out.loc[i - 1, "ma_short"] <= out.loc[i - 1, "ma_long"]
    assert out.loc[i, "ma_short"] > out.loc[i, "ma_long"]
    # 손으로 계산한 이평선과 비교
    c = df["close"]
    assert out.loc[i, "ma_short"] == pytest.approx(c.iloc[i - 19:i + 1].mean())
    assert out.loc[i, "ma_long"] == pytest.approx(c.iloc[i - 54:i + 1].mean())
    assert not out["sell_signal"].any()


def test_dead_cross_after_peak():
    closes = np.r_[np.linspace(100, 300, 120), np.linspace(299, 100, 120)]
    out = add_signals(make_df(closes))
    sells = out.index[out["sell_signal"]].tolist()
    assert len(sells) == 1
    i = sells[0]
    assert out.loc[i - 1, "ma_short"] >= out.loc[i - 1, "ma_long"]
    assert out.loc[i, "ma_short"] < out.loc[i, "ma_long"]


def test_flat_prices_are_not_a_cross():
    out = add_signals(make_df([100.0] * 120))
    assert not out["buy_signal"].any() and not out["sell_signal"].any()


def test_touch_then_stay_equal_is_not_a_cross():
    # 이평선이 같아진 뒤 계속 같음: 당일 short > long 조건이 없으므로 신호 아님
    closes = np.r_[np.linspace(200, 100, 80), [100.0] * 80]
    out = add_signals(make_df(closes))
    assert not out["buy_signal"].any()


def test_shorter_than_long_window_gives_nan_and_no_signal():
    out = add_signals(make_df(np.linspace(100, 200, 54)))
    assert out["ma_long"].isna().all()
    assert out["ma_short"].iloc[19:].notna().all()
    assert not out["buy_signal"].any() and not out["sell_signal"].any()


def test_no_signal_on_first_valid_long_ma_day():
    # 장기 이평 첫 유효일은 전일 값이 없으므로 교차 판정 불가
    out = add_signals(make_df(v_shape()))
    first_valid = out["ma_long"].first_valid_index()
    assert not out.loc[first_valid, "buy_signal"]


def test_input_not_modified():
    df = make_df(v_shape())
    snapshot = df.copy()
    add_signals(df)
    pd.testing.assert_frame_equal(df, snapshot)


def test_no_lookahead_signals_stable_when_future_truncated():
    # T일까지 잘라서 계산한 신호 == 전체로 계산한 신호의 T일까지 부분
    df = make_df(v_shape())
    full = add_signals(df)
    for t in (60, 100, 130, len(df) - 1):
        part = add_signals(df.iloc[:t + 1])
        pd.testing.assert_series_equal(part["buy_signal"], full["buy_signal"].iloc[:t + 1])
        pd.testing.assert_series_equal(part["ma_short"], full["ma_short"].iloc[:t + 1])


def test_stop_loss_only_has_no_strategy_sell():
    closes = np.r_[np.linspace(100, 300, 120), np.linspace(299, 100, 120)]
    out = add_signals(make_df(closes), exit_rule="stop_loss_only")
    assert not out["sell_signal"].any()


def test_ema_option_and_invalid_params():
    out = add_signals(make_df(v_shape()), ma_type="ema")
    assert out["ma_long"].iloc[:54].isna().all() and out["buy_signal"].sum() == 1
    with pytest.raises(ValueError):
        add_signals(make_df(v_shape()), 55, 20)
    with pytest.raises(ValueError):
        add_signals(make_df(v_shape()), ma_type="wma")
    with pytest.raises(ValueError):
        add_signals(make_df(v_shape()), exit_rule="xx")
    with pytest.raises(ValueError):
        add_signals(make_df(v_shape()).iloc[::-1])


def test_extract_signals_metadata():
    out = add_signals(make_df(v_shape()))
    sigs = extract_signals(out, "005930")
    assert len(sigs) == 1
    s = sigs[0]
    row = out[out["buy_signal"]].iloc[0]
    assert (s.code, s.side, s.date) == ("005930", "buy", row["date"])
    assert s.close == row["close"] and s.ma_short == row["ma_short"]
