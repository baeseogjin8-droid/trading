import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backtest as bt
from continuous import stitch


def flat(n, px=100.0, rng=1.0, start=0):
    """가격 px 주변에서 고가 px+rng, 저가 px-rng 인 봉 n개 (TR = 2*rng)."""
    return [bt.Bar(date=f"D{start + i:04d}", open=px, high=px + rng, low=px - rng, close=px) for i in range(n)]


def bar(i, o, h, l, c):
    return bt.Bar(date=f"D{i:04d}", open=o, high=h, low=l, close=c)


def test_long_entry_next_open_and_exit10():
    bars = flat(25)
    bars.append(bar(25, 100, 103, 100, 102))      # 종가 102 > 20일 고가 101 → 매수 신호
    bars.append(bar(26, 102.5, 104, 102, 103))    # 다음날 시가 102.5 진입
    bars.append(bar(27, 103, 104, 102.5, 103))
    bars.append(bar(28, 103, 103, 98, 98.5))      # 손절가 = 102.5 - ATR
    res = bt.run(bars)
    t = res.trades[0]
    assert t.side == 1 and t.entry_date == "D0026" and t.entry_price == 102.5
    # ATR(신호일) = (19*2 + 3)/20 = 2.05 → 손절 100.45, 28일 저가 98에서 손절가 체결
    assert abs(t.atr - 2.05) < 1e-9
    assert t.reason == "stop" and abs(t.exit_price - 100.45) < 1e-9
    assert abs(t.r - (-1.0)) < 1e-9


def test_stop_gap_fills_at_open():
    bars = flat(25)
    bars.append(bar(25, 100, 103, 100, 102))
    bars.append(bar(26, 102.5, 104, 102, 103))
    bars.append(bar(27, 95, 96, 94, 95))          # 시가가 손절가(100.45)보다 아래 → 시가 95 체결
    t = bt.run(bars).trades[0]
    assert t.reason == "stop" and t.exit_price == 95


def test_exit10_signal_close_based():
    bars = flat(25)
    bars.append(bar(25, 100, 103, 100, 102))      # 매수 신호
    for i in range(26, 40):                        # 천천히 상승 (손절 안 걸림)
        p = 102 + (i - 26) * 0.5
        bars.append(bar(i, p, p + 0.6, p - 0.4, p + 0.3))
    last = bars[-1].close
    ll10 = min(b.low for b in bars[-10:])
    bars.append(bar(40, last, last, ll10 - 0.1, ll10 - 0.05))  # 종가가 10일 저가 아래 (저가는 손절가 위)
    bars.append(bar(41, ll10 - 0.2, ll10, ll10 - 0.5, ll10 - 0.3))
    t = bt.run(bars).trades[0]
    assert t.reason == "exit10" and t.exit_date == "D0041" and t.exit_price == ll10 - 0.2


def test_short_entry_and_stop_above():
    bars = flat(25)
    bars.append(bar(25, 100, 100, 97, 98))        # 종가 98 < 20일 저가 99 → 매도 신호
    bars.append(bar(26, 97.5, 98, 97, 97.5))
    bars.append(bar(27, 97.5, 101, 97, 100))      # 손절 = 97.5 + ATR(=2.05)
    t = bt.run(bars).trades[0]
    assert t.side == -1 and t.reason == "stop"
    assert abs(t.exit_price - (97.5 + t.atr)) < 1e-9 and t.points < 0


def test_slippage_both_sides():
    bars = flat(25)
    bars.append(bar(25, 100, 103, 100, 102))
    bars.append(bar(26, 102.5, 104, 102, 103))
    bars.append(bar(27, 103, 103, 98, 98.5))
    t = bt.run(bars, bt.Params(slip=0.5)).trades[0]
    assert t.entry_price == 103.0                  # 시가 + 1틱
    assert abs(t.exit_price - (103.0 - t.atr - 0.5)) < 1e-9


def test_no_signal_before_warmup_and_no_lookahead():
    bars = flat(10) + [bar(10, 100, 200, 100, 150)]
    assert bt.run(bars).trades == []
    # 마지막 봉 신호는 체결되지 않고 next_action으로만 나온다
    bars = flat(25) + [bar(25, 100, 103, 100, 102)]
    res = bt.run(bars)
    assert res.trades == [] and "매수 진입" in res.next_action


def test_open_position_marked_to_close():
    bars = flat(25)
    bars.append(bar(25, 100, 103, 100, 102))
    bars.append(bar(26, 102.5, 104, 102, 103))
    res = bt.run(bars)
    assert res.trades[-1].reason == "open" and res.position == 1
    assert bt.summarize(res.trades).trades == 0


def test_summary_pf_and_dd():
    ts = [bt.Trade(1, "a", 100, 100, 1, 99, "b", 103, "exit10"),
          bt.Trade(1, "a", 100, 100, 1, 99, "b", 99, "stop"),
          bt.Trade(1, "a", 100, 100, 1, 99, "b", 99, "stop")]
    s = bt.summarize(ts)
    assert s.trades == 3 and s.wins == 1 and abs(s.pf - 1.5) < 1e-9
    assert abs(s.total_r - 1.0) < 1e-9 and abs(s.max_dd_r - 2.0) < 1e-9


def test_stitch_back_adjusts_roll():
    a = {"expiry": 202611, "bars": [
        {"date": "20261101", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 50},
        {"date": "20261102", "open": 100, "high": 101, "low": 99, "close": 101, "volume": 40},
        {"date": "20261103", "open": 101, "high": 102, "low": 100, "close": 101, "volume": 5}]}
    b = {"expiry": 202612, "bars": [
        {"date": "20261101", "open": 110, "high": 111, "low": 109, "close": 110, "volume": 1},
        {"date": "20261102", "open": 110, "high": 111, "low": 109, "close": 111, "volume": 2},
        {"date": "20261103", "open": 111, "high": 112, "low": 110, "close": 111, "volume": 60},
        {"date": "20261104", "open": 111, "high": 113, "low": 110, "close": 112, "volume": 70}]}
    bars, rolls = stitch({"X26": a, "Z26": b}, before="20261105", confirm=1)
    assert [r["to"] for r in rolls] == ["Z26"] and rolls[0]["diff"] == 10
    assert [x.close for x in bars] == [110, 111, 111, 112]     # 이전 봉은 +10 보정
    assert bars[0].offset == 10 and bars[2].offset == 0 and bars[2].roll


def test_stitch_never_rolls_back_and_skips_today():
    a = {"expiry": 202612, "bars": [{"date": d, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 10}
                                     for d in ("20261101", "20261102", "20261124")]}
    old = {"expiry": 202611, "bars": [{"date": "20261102", "open": 9, "high": 9, "low": 9, "close": 9, "volume": 99}]}
    bars, rolls = stitch({"Z": a, "X": old}, before="20261124")
    # 첫날은 X에 봉이 없어 Z로 시작 → 만기가 앞선 X로는 돌아가지 않음, 오늘 봉 제외
    assert rolls == [] and [b.date for b in bars] == ["20261101", "20261102"]


def test_stitch_starts_at_first_traded_day():
    a = {"expiry": 202612, "bars": [
        {"date": "20261101", "open": 5, "high": 5, "low": 5, "close": 5, "volume": 0},
        {"date": "20261102", "open": 5, "high": 6, "low": 4, "close": 5, "volume": 3}]}
    bars, _ = stitch({"Z": a}, before="20261130")
    assert [b.date for b in bars] == ["20261102"]


def _series(expiry, closes_vols, start=1):
    return {"expiry": expiry, "bars": [
        {"date": f"202611{start + i:02d}", "open": c, "high": c, "low": c, "close": c, "volume": v}
        for i, (c, v) in enumerate(closes_vols)]}


def test_stitch_ignores_short_far_month_spike():
    # 먼 월물(U)이 이틀만 거래량이 많음 → 교체하지 않고 근월물(Z) 유지 (CUS가 U27에 붙던 버그)
    z = _series(202612, [(10, 100)] * 6)
    u = _series(202709, [(9, 1), (9, 500), (9, 500), (9, 1), (9, 1), (9, 1)])
    bars, rolls = stitch({"Z": z, "U": u}, before="20261130")
    assert rolls == [] and [b.close for b in bars] == [10] * 6


def test_stitch_rolls_after_confirm_days_to_nearest():
    # H와 M 모두 3일 연속 Z보다 많음 → 만기가 더 가까운 H로 교체, 교체일은 3일째
    z = _series(202612, [(10, 100)] * 5)
    h = _series(202703, [(12, 50), (12, 200), (12, 200), (12, 200), (12, 200)])
    m = _series(202706, [(13, 50), (13, 300), (13, 300), (13, 300), (13, 300)])
    bars, rolls = stitch({"Z": z, "H": h, "M": m}, before="20261130")
    assert [(r["date"], r["to"], r["diff"]) for r in rolls] == [("20261104", "H", 2)]
    assert [b.close for b in bars] == [12, 12, 12, 12, 12]   # 앞 3개는 10+2 보정


def test_stitch_no_volume_roll_far_from_expiry():
    # 2026-11 기준 Z27(만기 13개월 뒤)보다 H28이 계속 많아도 교체하지 않음 (LS 초반 먼 월물 구간)
    z = _series(202712, [(10, 5)] * 5)
    h = _series(202803, [(12, 50)] * 5)
    bars, rolls = stitch({"Z": z, "H": h}, before="20261130")
    assert rolls == [] and [b.close for b in bars] == [10] * 5


def test_stitch_starts_on_nearest_traded_month():
    z = _series(202612, [(10, 5)] * 3)
    u = _series(202709, [(9, 50)] * 3)
    bars, _ = stitch({"Z": z, "U": u}, before="20261130")
    assert [b.close for b in bars] == [10] * 3


def test_stitch_rolls_immediately_when_current_has_no_bar():
    z = _series(202612, [(10, 100)] * 2)
    h = _series(202703, [(12, 1)] * 4)
    bars, rolls = stitch({"Z": z, "H": h}, before="20261130")
    assert [(r["date"], r["to"], r["diff"]) for r in rolls] == [("20261103", "H", 2)]
    assert [b.close for b in bars] == [12, 12, 12, 12]
