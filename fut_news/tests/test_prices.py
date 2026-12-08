import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prices as p  # noqa: E402

DAY = 86400
T0 = 1_780_000_000          # 기준 타임스탬프


def chart(closes, start=None, end=None, gmtoffset=0):
    ts = [T0 + i * DAY for i in range(len(closes))]
    meta = {"gmtoffset": gmtoffset}
    if start is not None:
        meta["currentTradingPeriod"] = {"regular": {"start": start, "end": end}}
    return {"chart": {"result": [{"meta": meta, "timestamp": ts, "indicators": {"quote": [{"close": closes}]}}]}}


def series(vals):
    return [(f"d{i:03d}", v) for i, v in enumerate(vals)]


def test_golden_cross_on_last_bar():
    # 내려가 있다가 크게 올라 마지막 봉에서 MA20이 MA55를 넘을 때까지 봉을 더한다
    s = series([100.0] * 55 + [90.0] * 20)
    m0 = p.ma_cross(s)
    assert m0["state"] == "below"
    for _ in range(40):
        s.append((f"x{len(s)}", 130.0))
        m = p.ma_cross(s)
        if m["recent"] and m["recent"]["bars_ago"] == 0:
            break
    assert m["cross_today"] and m["recent"]["type"] == "golden" and m["state"] == "above"
    assert p.label(m).startswith("▲ 20/55 상향돌파")


def test_dead_cross_recent_and_label_with_bars_ago():
    s = series([100.0] * 55 + [110.0] * 25)
    for _ in range(60):
        s.append((f"y{len(s)}", 80.0))
        m = p.ma_cross(s)
        if m["recent"]:
            break
    s += [(f"z{i}", 80.0) for i in range(2)]
    m = p.ma_cross(s)
    assert m["recent"]["type"] == "dead" and m["recent"]["bars_ago"] == 2 and not m["cross_today"]
    assert "하향돌파" in p.label(m) and "2봉 전" in p.label(m)


def test_no_recent_cross_shows_state_and_gap():
    s = series([100.0 + i * 0.1 for i in range(100)])                  # 꾸준한 상승
    m = p.ma_cross(s)
    assert m["recent"] is None and m["state"] == "above" and m["gap_pct"] > 0
    assert p.label(m).startswith("20>55 (+")


def test_too_short_series():
    assert p.ma_cross(series([1.0] * 55)) is None and p.label(None) == "–"


def test_incomplete_last_bar_dropped_during_session():
    c = chart([1.0, 2.0, 3.0], start=T0 + 2 * DAY - 10, end=T0 + 2 * DAY + 3600)
    assert [x[1] for x in p.closes(c, now_ts=T0 + 2 * DAY + 60)] == [1.0, 2.0]       # 장중
    assert [x[1] for x in p.closes(c, now_ts=T0 + 2 * DAY + 7200)] == [1.0, 2.0, 3.0]  # 장 마감 후


def test_none_closes_skipped():
    assert [x[1] for x in p.closes(chart([1.0, None, 3.0]), now_ts=0)] == [1.0, 3.0]


def test_load_uses_fetcher_cache_and_reports_errors(tmp_path):
    calls = []

    def fake(sym):
        calls.append(sym)
        if sym == "NG=F":
            raise TimeoutError()
        return chart([100.0 + i for i in range(80)])
    now = datetime.fromtimestamp(T0 + 200 * DAY, timezone.utc)
    data, errs = p.load(tmp_path / "c.json", now=now, fetcher=fake)
    assert data["OIL"]["long"]["symbol"] == "CL=F" and data["OIL"]["long"]["state"] == "above"
    assert (data["OIL"]["short"]["short"], data["OIL"]["short"]["long"]) == (3, 5)
    assert data["NATGAS"] is None and errs == ["NG=F: TimeoutError"]
    n = len(calls)
    data2, _ = p.load(tmp_path / "c.json", now=now, fetcher=fake)     # 1시간 캐시
    assert len(calls) == n and data2["OIL"]["long"]["state"] == "above"


def test_cache_refetched_when_instrument_added(tmp_path):
    import json
    now = datetime.fromtimestamp(T0 + 200 * DAY, timezone.utc)
    (tmp_path / "c.json").write_text(json.dumps({"v": p.CACHE_VERSION, "fetched_ts": now.timestamp(),
                                                 "data": {"OIL": None}}))
    calls = []
    p.load(tmp_path / "c.json", now=now, fetcher=lambda s: calls.append(s) or chart([1.0] * 80))
    assert len(calls) == len(p.SYMBOLS)


def test_attach():
    rows = p.attach([{"code": "OIL"}, {"code": "CORN"}], {"OIL": None})
    assert rows[0]["ma_label"] == "–" and rows[1]["ma"] is None and rows[1]["ma_s_label"] == "–"


def test_old_cache_format_is_refetched(tmp_path):
    import json
    now = datetime.fromtimestamp(T0 + 200 * DAY, timezone.utc)
    old = {code: {"state": "above"} for code in p.SYMBOLS}          # v1: 버전 키 없음
    (tmp_path / "c.json").write_text(json.dumps({"fetched_ts": now.timestamp(), "data": old}))
    calls = []
    p.load(tmp_path / "c.json", now=now, fetcher=lambda s: calls.append(s) or chart([1.0] * 80))
    assert len(calls) == len(p.SYMBOLS)


def test_short_pair_3_5_cross_and_label():
    s = series([100.0] * 10 + [90.0, 89.0, 88.0, 87.0, 86.0])      # 내려가 3일선 < 5일선
    assert p.ma_cross(s, 3, 5, 3)["state"] == "below"
    s.append(("up1", 120.0))                                        # 하루 급등 → 3일선이 5일선 위로
    m = p.ma_cross(s, 3, 5, 3)
    assert m["cross_today"] and m["recent"]["type"] == "golden"
    assert p.label(m).startswith("▲ 3/5 상향돌파")
    s += [("f1", 120.0), ("f2", 120.0), ("f3", 120.0)]               # 3봉이 지나면 교차 표시 사라짐
    m = p.ma_cross(s, 3, 5, 3)
    assert m["recent"] is None and p.label(m).startswith("3>5 (+")


def test_pairs_defaults():
    assert p.PAIRS == {"long": (20, 55, 5), "short": (3, 5, 3)}


def hl(highs, lows):
    return [(f"d{i:03d}", h, lo, (h + lo) / 2) for i, (h, lo) in enumerate(zip(highs, lows))]


def test_trend_up_down_side():
    up = p.trend(hl([110 + i for i in range(10)], [100 + i for i in range(10)]))       # 고점↑ 저점↑
    assert up["state"] == "up" and up["hi_pct"] > 0 and up["lo_pct"] > 0
    assert p.trend_label(up) == "▲ 상승"
    down = p.trend(hl([110 - i for i in range(10)], [100 - i for i in range(10)]))     # 고점↓ 저점↓
    assert down["state"] == "down" and p.trend_label(down).startswith("▼ 하락")
    wide = p.trend(hl([110 + i for i in range(10)], [100 - i for i in range(10)]))     # 고점↑ 저점↓ (엇갈림)
    assert wide["state"] == "side" and p.trend_label(wide).startswith("– 횡보")


def test_trend_uses_last_10_bars_only():
    b = hl([200 - i for i in range(20)] + [110 + i for i in range(10)],
           [190 - i for i in range(20)] + [100 + i for i in range(10)])
    t = p.trend(b)
    assert t["state"] == "up" and t["from"] == "d020"
    assert p.trend(b[:9]) is None and p.trend_label(None) == "–"


def test_bars_reads_high_low_and_falls_back_to_close():
    c = chart([1.0, 2.0])
    c["chart"]["result"][0]["indicators"]["quote"][0].update(high=[1.5, None], low=[0.5, 1.8])
    assert [x[1:] for x in p.bars(c, now_ts=0)] == [(1.5, 0.5, 1.0), (2.0, 1.8, 2.0)]


def test_load_includes_trend(tmp_path):
    now = datetime.fromtimestamp(T0 + 200 * DAY, timezone.utc)
    data, _ = p.load(tmp_path / "c.json", now=now, fetcher=lambda s: chart([100.0 + i for i in range(80)]))
    assert data["OIL"]["trend"]["state"] == "up"
    rows = p.attach([{"code": "OIL"}], data)
    assert rows[0]["trend_label"].startswith("▲ 상승")
