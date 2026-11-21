"""종목별 일봉 수집, 정제, 캐시, 품질 보고. (계획서 5-1)

- 수집: LSClient.daily_chart (t8451 일봉, KRX, 연속 조회). 다른 모듈은 이 함수나 캐시 파일만 쓴다.
- 정제: 날짜 오름차순, 중복 제거(마지막 값 유지), 숫자 변환, 가격 결측/0 이하 행 제거.
- 캐시: data/cache/{code}_{adj|raw}.csv. 마지막 저장일부터 다시 받아 덮어쓴다.
         겹치는 날 종가가 다르면(수정주가 소급 변경) 전체를 다시 받는다.
- 미완성 봉: 장 마감(15:30 KST) 전 실행 시 오늘 봉은 버린다. (계획서 2장 원칙 2)

출력 컬럼: date(datetime64), open, high, low, close, volume, value
  value(거래대금) 단위: TODO(사양 미확인) — 문서 예시상 백만원으로 추정. 실제 응답으로 확인 필요.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
MARKET_CLOSE_KST = time(15, 30)
COLUMNS = ["date", "open", "high", "low", "close", "volume", "value"]
PRICE_COLS = ["open", "high", "low", "close"]
DAILY_FIELD_MAP = {"date": "date", "open": "open", "high": "high", "low": "low",
                   "close": "close", "jdiff_vol": "volume", "value": "value"}
DEFAULT_GAP_BDAYS = 5         # 이 영업일 수보다 길게 비면 불연속 구간으로 보고


# ---------------------------------------------------------------- 품질 보고
@dataclass
class QualityReport:
    code: str
    rows: int = 0
    first_date: str | None = None
    last_date: str | None = None
    duplicates_removed: int = 0
    unsorted_input: bool = False
    missing_rows_removed: list[str] = field(default_factory=list)   # 가격 결측/0 이하로 제거된 날짜
    zero_volume_days: list[str] = field(default_factory=list)       # 거래량 0 (거래정지 추정)
    invalid_bars: list[str] = field(default_factory=list)           # high<low, 종가가 고저 범위 밖
    gaps: list[tuple[str, str, int]] = field(default_factory=list)  # (이전일, 다음일, 빠진 영업일 수)
    dropped_incomplete_today: bool = False

    @property
    def ok(self) -> bool:
        return not (self.missing_rows_removed or self.invalid_bars or self.gaps)

    def summary(self) -> str:
        lines = [f"[{self.code}] {self.rows}행, {self.first_date} ~ {self.last_date}"]
        if self.unsorted_input:
            lines.append("  - 입력 날짜 순서가 뒤섞여 있어 정렬함")
        if self.duplicates_removed:
            lines.append(f"  - 중복 날짜 {self.duplicates_removed}건 제거")
        if self.missing_rows_removed:
            lines.append(f"  - 가격 결측/0 이하 {len(self.missing_rows_removed)}건 제거: {_head(self.missing_rows_removed)}")
        if self.zero_volume_days:
            lines.append(f"  - 거래량 0(거래정지 추정) {len(self.zero_volume_days)}일: {_head(self.zero_volume_days)}")
        if self.invalid_bars:
            lines.append(f"  - 고저가 이상 {len(self.invalid_bars)}건: {_head(self.invalid_bars)}")
        if self.gaps:
            g = ", ".join(f"{a}~{b}({n}영업일)" for a, b, n in self.gaps[:5])
            lines.append(f"  - 날짜 불연속 {len(self.gaps)}구간: {g}{' ...' if len(self.gaps) > 5 else ''}")
        if self.dropped_incomplete_today:
            lines.append("  - 장 마감 전이라 오늘 미완성 봉 제외")
        if len(lines) == 1:
            lines.append("  - 이상 없음")
        return "\n".join(lines)


def _head(items: list[str], n: int = 5) -> str:
    return ", ".join(items[:n]) + (" ..." if len(items) > n else "")


def _fmt(d) -> str:
    return pd.Timestamp(d).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 파싱/정제 (순수 함수)
def parse_daily_rows(rows: Iterable[dict]) -> pd.DataFrame:
    """일봉 레코드(t8451OutBlock1 형식) 목록 → 원본 DataFrame (정제 전)."""
    df = pd.DataFrame(list(rows))
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    missing = [k for k in DAILY_FIELD_MAP if k not in df.columns]
    if missing:
        raise ValueError(f"일봉 응답에 필드가 없습니다: {missing}")
    return df[list(DAILY_FIELD_MAP)].rename(columns=DAILY_FIELD_MAP)


def clean_ohlcv(raw: pd.DataFrame, code: str = "",
                gap_bdays: int = DEFAULT_GAP_BDAYS) -> tuple[pd.DataFrame, QualityReport]:
    """정렬, 중복 제거, 숫자 변환, 결측 제거 후 품질 보고를 만든다. 입력은 수정하지 않는다."""
    rep = QualityReport(code=code)
    df = raw.copy()
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = np.nan

    df["date"] = pd.to_datetime(df["date"].astype(str).str.strip(), format="%Y%m%d", errors="coerce") \
        if not pd.api.types.is_datetime64_any_dtype(df["date"]) else df["date"]
    for c in COLUMNS[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[COLUMNS]

    df = df[df["date"].notna()]
    rep.unsorted_input = not df["date"].is_monotonic_increasing
    df = df.sort_values("date", kind="mergesort")
    before = len(df)
    df = df.drop_duplicates(subset="date", keep="last")
    rep.duplicates_removed = before - len(df)

    bad = df[PRICE_COLS].isna().any(axis=1) | (df[PRICE_COLS] <= 0).any(axis=1)
    rep.missing_rows_removed = [_fmt(d) for d in df.loc[bad, "date"]]
    df = df[~bad]

    df["volume"] = df["volume"].fillna(0).astype("int64")
    df["value"] = df["value"].fillna(0).astype("int64")
    for c in PRICE_COLS:
        df[c] = df[c].astype("float64")
    df = df.reset_index(drop=True)

    rep.zero_volume_days = [_fmt(d) for d in df.loc[df["volume"] == 0, "date"]]
    inv = (df["high"] < df["low"]) | (df["close"] > df["high"]) | (df["close"] < df["low"]) \
        | (df["open"] > df["high"]) | (df["open"] < df["low"])
    rep.invalid_bars = [_fmt(d) for d in df.loc[inv, "date"]]

    if len(df) > 1:
        d = df["date"].values.astype("datetime64[D]")
        bgap = np.busday_count(d[:-1], d[1:]) - 1        # 사이에 빠진 평일 수
        for i in np.nonzero(bgap > gap_bdays)[0]:
            rep.gaps.append((_fmt(d[i]), _fmt(d[i + 1]), int(bgap[i])))

    rep.rows = len(df)
    if len(df):
        rep.first_date, rep.last_date = _fmt(df["date"].iloc[0]), _fmt(df["date"].iloc[-1])
    return df, rep


def drop_incomplete_today(df: pd.DataFrame, now: datetime | None = None) -> tuple[pd.DataFrame, bool]:
    """장 마감 전이면 오늘 날짜 봉을 제거한다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    if df.empty or now.time() >= MARKET_CLOSE_KST:
        return df, False
    is_today = df["date"].dt.date == now.date()
    if is_today.any():
        return df[~is_today].reset_index(drop=True), True
    return df, False


# ---------------------------------------------------------------- 수집
def fetch_from_api(client, code: str, start: date | str, end: date | str | None = None,
                   adjusted: bool = True, exchange: str = "K") -> pd.DataFrame:
    """LSClient.daily_chart(t8451 연속 조회)로 [start, end] 일봉을 받는다. 정제 전 원본을 반환."""
    start_s = _yyyymmdd(start)
    end_s = _yyyymmdd(end or datetime.now(KST).date())
    rows = client.daily_chart(code, start_s, end_s, adjusted=adjusted, exchange=exchange)
    df = parse_daily_rows(rows)
    if not df.empty:   # sdate 이전 데이터가 섞여 오는 경우 대비
        ds = df["date"].astype(str).str.strip()
        df = df[(ds >= start_s) & (ds <= end_s)]
    return df


def _yyyymmdd(d: date | str) -> str:
    if isinstance(d, str):
        return pd.Timestamp(d).strftime("%Y%m%d")
    return d.strftime("%Y%m%d")


# ---------------------------------------------------------------- 캐시
def cache_path(cache_dir: str | Path, code: str, adjusted: bool) -> Path:
    return Path(cache_dir) / f"{code}_{'adj' if adjusted else 'raw'}.csv"


def load_cache(cache_dir: str | Path, code: str, adjusted: bool = True) -> pd.DataFrame | None:
    p = cache_path(cache_dir, code, adjusted)
    if not p.exists():
        return None
    df = pd.read_csv(p, dtype={"date": str})
    df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d")
    return df


def save_cache(df: pd.DataFrame, cache_dir: str | Path, code: str, adjusted: bool = True) -> Path:
    p = cache_path(cache_dir, code, adjusted)
    p.parent.mkdir(parents=True, exist_ok=True)
    out = df.copy()
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")
    tmp = p.with_suffix(".tmp")
    out.to_csv(tmp, index=False)
    tmp.replace(p)          # 쓰는 도중 중단돼도 기존 캐시가 깨지지 않게
    return p


def update_daily(client, code: str, start: date | str, end: date | str | None = None, *,
                 cache_dir: str | Path, adjusted: bool = True, now: datetime | None = None,
                 gap_bdays: int = DEFAULT_GAP_BDAYS) -> tuple[pd.DataFrame, QualityReport]:
    """캐시를 반영해 일봉을 갱신하고 (정제된 DataFrame, 품질 보고)를 반환한다."""
    start_ts = pd.Timestamp(start)
    cached = load_cache(cache_dir, code, adjusted)
    cached_start = _read_meta_start(cache_dir, code, adjusted)

    # 캐시가 없거나, 캐시를 만들 때 요청한 시작일보다 더 과거를 원하면 전체 수집
    full = cached is None or cached.empty or cached_start is None or start_ts < cached_start
    if not full:
        last = cached["date"].iloc[-1]
        new_raw = fetch_from_api(client, code, last.date(), end, adjusted)
        new, _ = clean_ohlcv(new_raw, code)
        overlap = new[new["date"] == last]
        if not overlap.empty and not np.isclose(overlap["close"].iloc[0], cached["close"].iloc[-1]):
            log.warning("%s 겹치는 날(%s) 종가가 캐시와 달라 전체를 다시 받습니다 (수정주가 변경 추정).",
                        code, _fmt(last))
            full = True
        else:
            merged = pd.concat([cached, new], ignore_index=True)   # 같은 날짜는 새 값 유지
            meta_start = cached_start

    if full:
        merged = fetch_from_api(client, code, start_ts.date(), end, adjusted)
        meta_start = start_ts

    df, rep = clean_ohlcv(merged, code, gap_bdays)
    rep.unsorted_input = False   # API 연속 조회는 과거 방향으로 오므로 정렬은 정상 동작
    df = df[df["date"] >= start_ts].reset_index(drop=True)
    df, rep.dropped_incomplete_today = drop_incomplete_today(df, now)
    rep.rows = len(df)
    if len(df):
        rep.first_date, rep.last_date = _fmt(df["date"].iloc[0]), _fmt(df["date"].iloc[-1])
    # 요청 시작일보다 과거 행은 잘라서 반환하지만, 캐시에는 받아 둔 전체를 저장한다
    full_df, _ = drop_incomplete_today(clean_ohlcv(merged, code)[0], now)
    save_cache(full_df, cache_dir, code, adjusted)
    _write_meta_start(cache_dir, code, adjusted, min(meta_start, start_ts))
    return df, rep


def _meta_path(cache_dir, code, adjusted) -> Path:
    return cache_path(cache_dir, code, adjusted).with_suffix(".meta.json")


def _read_meta_start(cache_dir, code, adjusted) -> pd.Timestamp | None:
    p = _meta_path(cache_dir, code, adjusted)
    if not p.exists():
        return None
    try:
        return pd.Timestamp(json.loads(p.read_text(encoding="utf-8"))["start"])
    except (ValueError, KeyError):
        return None


def _write_meta_start(cache_dir, code, adjusted, start: pd.Timestamp) -> None:
    _meta_path(cache_dir, code, adjusted).write_text(
        json.dumps({"start": _fmt(start)}), encoding="utf-8")
