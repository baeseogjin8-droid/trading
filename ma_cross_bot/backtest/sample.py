"""데모·테스트용 합성 일봉 (실제 시세 아님). LS 키 없이 백테스트 흐름을 확인할 때만 쓴다.

상승·하락·횡보 국면을 번갈아 만드는 결정적(seed 고정) 랜덤워크. 출력 형식은 fetch_daily와 같다.
value는 LS 거래대금 추정 단위(백만원)에 맞춰 종가×거래량/1e6 으로 넣는다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

REGIMES = ((0.0012, 0.015), (-0.0010, 0.018), (0.0, 0.010))   # (일 평균 수익률, 일 변동성): 상승/하락/횡보


def make_sample_ohlcv(code: str = "SAMPLE", start: str = "2018-01-01", periods: int = 1500,
                      seed: int = 7, start_price: float = 50_000) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = []
    while len(rets) < periods:
        mu, sigma = REGIMES[rng.integers(len(REGIMES))]
        n = int(rng.integers(60, 200))
        rets.extend(rng.normal(mu, sigma, n))
    rets = np.array(rets[:periods])
    close = start_price * np.exp(np.cumsum(rets))
    open_ = np.r_[start_price, close[:-1]] * np.exp(rng.normal(0, 0.004, periods))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, periods)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, periods)))
    tick = lambda a: np.round(a / 10) * 10
    volume = rng.integers(200_000, 2_000_000, periods)
    df = pd.DataFrame({"date": pd.bdate_range(start, periods=periods), "open": tick(open_),
                       "high": tick(high), "low": tick(low), "close": tick(close), "volume": volume})
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    df["value"] = (df["close"] * df["volume"] / 1e6).round().astype("int64")
    return df
