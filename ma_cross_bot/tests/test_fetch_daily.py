"""데이터 단계 테스트: 정제(결측/중복/순서), 품질 보고, 캐시 증분 갱신. 네트워크 없음."""
from datetime import datetime

import pandas as pd
import pytest

from data.fetch_daily import (KST, clean_ohlcv, drop_incomplete_today, fetch_from_api,
                              load_cache, parse_daily_rows, update_daily)


def bar(d, o=100, h=110, l=90, c=105, v=1000, val=1):
    return {"date": d, "open": o, "high": h, "low": l, "close": c, "jdiff_vol": v, "value": val}


def bdays(start, n):
    return [d.strftime("%Y%m%d") for d in pd.bdate_range(start, periods=n)]


class FakeClient:
    """LSClient.daily_chart 흉내: [sdate, edate] 행을 최신 페이지부터 이어 붙여 반환."""

    def __init__(self, rows, page_size=3):
        self.rows = sorted(rows, key=lambda r: r["date"])
        self.page_size = page_size
        self.calls = []

    def daily_chart(self, code, sdate, edate, *, adjusted=True, exchange="K", **kw):
        self.calls.append({"shcode": code, "sdate": sdate, "edate": edate,
                           "sujung": "Y" if adjusted else "N", "exchgubun": exchange})
        sel = [r for r in self.rows if sdate <= r["date"] <= edate]
        out = []
        while sel:                         # LS처럼 최근 페이지부터 과거 방향으로
            chunk, sel = sel[-self.page_size:], sel[:-self.page_size]
            out.extend(chunk)
        return out


AFTER_CLOSE = datetime(2026, 11, 18, 16, 0, tzinfo=KST)


# ---------------------------------------------------------------- 정제
def test_clean_sorts_dedupes_and_converts_types():
    raw = parse_daily_rows([bar("20240103", c=103), bar("20240102", c=102),
                       bar("20240103", c=999), bar("20240104", c="104")])
    df, rep = clean_ohlcv(raw, "005930")
    assert list(df["date"].dt.strftime("%Y%m%d")) == ["20240102", "20240103", "20240104"]
    assert df.loc[1, "close"] == 999          # 중복은 마지막 값 유지
    assert df["close"].dtype == "float64" and df["volume"].dtype == "int64"
    assert rep.unsorted_input and rep.duplicates_removed == 1


def test_clean_removes_missing_and_zero_price_rows():
    raw = parse_daily_rows([bar("20240102"), bar("20240103", c=None), bar("20240104", o=0), bar("20240105")])
    df, rep = clean_ohlcv(raw)
    assert len(df) == 2
    assert rep.missing_rows_removed == ["2024-01-03", "2024-01-04"]
    assert not rep.ok


def test_clean_does_not_modify_input():
    raw = parse_daily_rows([bar("20240103"), bar("20240102")])
    snapshot = raw.copy()
    clean_ohlcv(raw)
    pd.testing.assert_frame_equal(raw, snapshot)


def test_quality_flags_zero_volume_invalid_bar_and_gap():
    rows = [bar("20240102"), bar("20240103", v=0), bar("20240104", h=80, l=90),
            bar("20240122")]                   # 01-04 → 01-22: 빠진 평일 11일
    _, rep = clean_ohlcv(parse_daily_rows(rows), gap_bdays=5)
    assert rep.zero_volume_days == ["2024-01-03"]
    assert rep.invalid_bars == ["2024-01-04"]
    assert rep.gaps == [("2024-01-04", "2024-01-22", 11)]


def test_holiday_break_is_not_a_gap():
    # 설 연휴처럼 평일 3일이 빠진 경우는 불연속으로 보지 않는다 (기본 5영업일 초과만)
    _, rep = clean_ohlcv(parse_daily_rows([bar("20240208"), bar("20240214")]))
    assert rep.gaps == []


def test_parse_rejects_missing_fields():
    with pytest.raises(ValueError):
        parse_daily_rows([{"date": "20240102", "close": 1}])


def test_drop_incomplete_today_only_before_close():
    df, _ = clean_ohlcv(parse_daily_rows([bar("20261117"), bar("20261118")]))
    before = datetime(2026, 11, 18, 14, 0, tzinfo=KST)
    out, dropped = drop_incomplete_today(df, before)
    assert dropped and out["date"].iloc[-1] == pd.Timestamp("2026-11-17")
    out, dropped = drop_incomplete_today(df, AFTER_CLOSE)
    assert not dropped and len(out) == 2


# ---------------------------------------------------------------- 수집
def test_fetch_passes_range_and_options_to_client():
    rows = [bar(d) for d in bdays("2024-01-01", 10)]
    client = FakeClient(rows, page_size=3)
    df = fetch_from_api(client, "005930", "2024-01-01", "2024-12-31", adjusted=True)
    assert len(df) == 10
    c = client.calls[0]
    assert c["sdate"] == "20240101" and c["edate"] == "20241231"
    assert c["sujung"] == "Y" and c["exchgubun"] == "K"


# ---------------------------------------------------------------- 캐시
def test_update_daily_writes_cache_then_fetches_incrementally(tmp_path):
    days = bdays("2024-01-01", 20)
    client = FakeClient([bar(d) for d in days[:15]])
    df, rep = update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert len(df) == 15 and rep.ok
    assert (tmp_path / "005930_adj.csv").exists()

    client.rows = [bar(d) for d in days]               # 5일 추가
    client.calls.clear()
    df, rep = update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert len(df) == 20
    assert client.calls[0]["sdate"] == days[14]       # 마지막 저장일부터만 요청
    assert len(load_cache(tmp_path, "005930")) == 20


def test_update_daily_no_new_data_keeps_cache(tmp_path):
    days = bdays("2024-01-01", 10)
    client = FakeClient([bar(d) for d in days])
    update_daily(client, "005930", "2024-01-01", "2024-01-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    client.rows = []                                    # 새 데이터 없음 (휴장일 등)
    df, _ = update_daily(client, "005930", "2024-01-01", "2024-01-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert len(df) == 10


def test_update_daily_refetches_all_when_adjusted_history_changes(tmp_path):
    days = bdays("2024-01-01", 10)
    client = FakeClient([bar(d, c=100) for d in days])
    update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)

    # 액면분할 등으로 과거 수정주가 전체가 절반으로 바뀜
    client.rows = [bar(d, o=50, h=55, l=45, c=50) for d in days]
    client.calls.clear()
    df, _ = update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert len(client.calls) == 2 and client.calls[1]["sdate"] == "20240101"
    assert (df["close"] == 50).all()


def test_update_daily_refetches_when_earlier_start_requested(tmp_path):
    days = bdays("2024-01-01", 30)
    client = FakeClient([bar(d) for d in days])
    update_daily(client, "005930", days[10], "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    client.calls.clear()
    df, _ = update_daily(client, "005930", days[0], "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert client.calls[0]["sdate"] == days[0] and len(df) == 30


def test_update_daily_late_listing_does_not_refetch_every_time(tmp_path):
    days = bdays("2024-06-03", 10)                     # 시작일보다 늦게 상장
    client = FakeClient([bar(d) for d in days])
    update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    client.calls.clear()
    update_daily(client, "005930", "2024-01-01", "2024-12-31", cache_dir=tmp_path, now=AFTER_CLOSE)
    assert client.calls[0]["sdate"] == days[-1]       # 전체가 아닌 증분 요청
