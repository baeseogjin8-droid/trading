"""이동평균 계산과 골든크로스/데드크로스 신호. (계획서 5-2)

- 신호는 T일 확정 종가까지의 정보로만 계산한다. 체결은 T+1일 시가로 가정하며, 이는
  백테스트 엔진이 담당한다. 이 모듈은 미래 행(shift(-1))을 절대 참조하지 않는다.
- 이동평균이 NaN인 날(기간보다 데이터가 짧은 구간)과 그 다음 날에는 신호가 없다.
  (교차 판정에 전일 값이 필요하기 때문)
- 순수 함수: 입력 DataFrame을 수정하지 않고 새 DataFrame을 반환한다.

출력 컬럼(입력 컬럼에 추가):
  ma_short, ma_long  : 이동평균
  buy_signal         : 전일 ma_short <= ma_long 이고 당일 ma_short > ma_long
  sell_signal        : exit_rule에 따른 매도 신호 (데드크로스: 전일 >= , 당일 <)
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

MA_TYPES = ("sma", "ema")
# 매도 규칙 (계획서 10장 4번). 손절 판정 자체는 리스크 단계(risk/manager.py)가 한다.
# dead_cross: 데드크로스 매도만 (손절 없음)
# stop_loss_only: 전략 매도 신호 없음, 손절만
# both: 데드크로스 + 손절
EXIT_RULES = ("dead_cross", "stop_loss_only", "both")


def moving_average(s: pd.Series, window: int, ma_type: str = "sma") -> pd.Series:
    """window개 값이 쌓이기 전에는 NaN. 중간에 NaN이 있으면 그 구간도 NaN(SMA)."""
    if window < 1:
        raise ValueError("window는 1 이상이어야 합니다.")
    if ma_type == "sma":
        return s.rolling(window=window, min_periods=window).mean()
    if ma_type == "ema":
        return s.ewm(span=window, adjust=False, min_periods=window).mean()
    raise ValueError(f"지원하지 않는 ma_type: {ma_type} (가능: {', '.join(MA_TYPES)})")


def _cross_up(a: pd.Series, b: pd.Series) -> pd.Series:
    prev_a, prev_b = a.shift(1), b.shift(1)
    out = (prev_a <= prev_b) & (a > b)
    return out & a.notna() & b.notna() & prev_a.notna() & prev_b.notna()


def _cross_down(a: pd.Series, b: pd.Series) -> pd.Series:
    prev_a, prev_b = a.shift(1), b.shift(1)
    out = (prev_a >= prev_b) & (a < b)
    return out & a.notna() & b.notna() & prev_a.notna() & prev_b.notna()


def add_signals(df: pd.DataFrame, short_window: int = 20, long_window: int = 55, *,
                ma_type: str = "sma", price_field: str = "close",
                exit_rule: str = "dead_cross") -> pd.DataFrame:
    """이동평균과 매수/매도 신호 컬럼을 붙인 새 DataFrame을 반환한다.

    df는 date 오름차순으로 정렬돼 있어야 한다(fetch_daily 출력 형식).
    """
    if short_window >= long_window:
        raise ValueError("short_window는 long_window보다 작아야 합니다.")
    if exit_rule not in EXIT_RULES:
        raise ValueError(f"지원하지 않는 exit_rule: {exit_rule} (가능: {', '.join(EXIT_RULES)})")
    if price_field not in df.columns:
        raise ValueError(f"가격 컬럼이 없습니다: {price_field}")
    if "date" in df.columns and not df["date"].is_monotonic_increasing:
        raise ValueError("date가 오름차순이 아닙니다. 먼저 clean_ohlcv로 정제하세요.")

    out = df.copy()
    price = pd.to_numeric(out[price_field], errors="coerce")
    out["ma_short"] = moving_average(price, short_window, ma_type)
    out["ma_long"] = moving_average(price, long_window, ma_type)
    out["buy_signal"] = _cross_up(out["ma_short"], out["ma_long"]).astype(bool)
    if exit_rule in ("dead_cross", "both"):
        out["sell_signal"] = _cross_down(out["ma_short"], out["ma_long"]).astype(bool)
    else:
        out["sell_signal"] = False
    return out


def add_signals_from_config(df: pd.DataFrame, strategy_cfg: dict) -> pd.DataFrame:
    """config.yaml의 strategy 섹션으로 add_signals 호출."""
    return add_signals(df, int(strategy_cfg.get("short_window", 20)),
                       int(strategy_cfg.get("long_window", 55)),
                       ma_type=strategy_cfg.get("ma_type", "sma"),
                       price_field=strategy_cfg.get("price_field", "close"),
                       exit_rule=strategy_cfg.get("exit_rule", "dead_cross"))


@dataclass(frozen=True)
class Signal:
    """신호 메타정보: 종목, 신호일, 방향, 종가, 두 이평선 값."""
    code: str
    date: pd.Timestamp
    side: str          # "buy" | "sell"
    close: float
    ma_short: float
    ma_long: float


def extract_signals(sig_df: pd.DataFrame, code: str) -> list[Signal]:
    """add_signals 결과에서 신호가 난 날만 Signal 목록(날짜 오름차순)으로 뽑는다."""
    res: list[Signal] = []
    mask = sig_df["buy_signal"] | sig_df["sell_signal"]
    for _, r in sig_df[mask].iterrows():
        res.append(Signal(code=code, date=pd.Timestamp(r["date"]) if "date" in r else pd.NaT,
                          side="buy" if r["buy_signal"] else "sell", close=float(r["close"]),
                          ma_short=float(r["ma_short"]), ma_long=float(r["ma_long"])))
    return res
