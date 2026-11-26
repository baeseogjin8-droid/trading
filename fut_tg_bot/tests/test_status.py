from datetime import datetime

import pytest

from ls_api import BUY, SELL, Balance, Position
from status import BotInfo, DayStart, bal_log_line, day_return, format_report, format_status, num

NOW = datetime(2026, 11, 23, 14, 5, 12)
BAL = Balance(asset=50320, deposit=50000, orderable=41200, eval_pnl=320, realized_pnl=0)
POS = [Position("HSIZ26", "Hang Seng Dec26", BUY, 1, 25400, 25464, 320.0)]
INFO = BotInfo(started_at=datetime(2026, 11, 23, 12, 0, 0), dry_run=True)


def test_day_return():
    assert day_return(50320, 50000) == pytest.approx(0.0064)
    assert day_return(100, 0) == 0.0


def test_day_start_saved_and_reused_same_day(tmp_path):
    ds = DayStart(tmp_path / "day_start.json")
    assert ds.base(50000, datetime(2026, 11, 23, 9, 0)) == (50000, "09:00")
    assert ds.base(51000, datetime(2026, 11, 23, 15, 0)) == (50000, "09:00")   # 같은 날 → 처음 값 유지
    assert ds.base(51000, datetime(2026, 11, 24, 0, 1)) == (51000, "00:01")    # 날짜 바뀜 → 새 기준


def test_day_start_broken_file_recovers(tmp_path):
    p = tmp_path / "day_start.json"
    p.write_text("{broken", encoding="utf-8")
    assert DayStart(p).base(100, NOW)[0] == 100


def test_status_matches_drawing():
    text = format_status(BAL, POS, 50000, "09:00", INFO, NOW)
    for want in ["📊 계좌 상태 [모의] 11-23 14:05", "평가자산   $50,320.00", "예수금     $50,000.00",
                 "주문가능   $41,200.00", "평가손익   +$320.00", "오늘 수익률 +0.64%",
                 "보유 포지션 1개", " HSIZ26 매수 1계약 @25,400 → 25,464  +$320.00", "미체결 주문 0건",
                 "⚙ 자동화: 실행 중 2시간 5분 · DRY_RUN", "마지막 조회 14:05:12 · 오늘 에러 0건"]:
        assert want in text, want


def test_status_empty_positions_and_loss():
    bal = Balance(asset=49900, deposit=50000, orderable=50000, eval_pnl=-100, realized_pnl=0)
    text = format_status(bal, [], 50000, "09:00", INFO, NOW)
    assert "보유 포지션 없음" in text and "평가손익   -$100.00" in text and "-0.20%" in text


def test_short_position_shown_as_sell():
    p = [Position("HSIZ26", "", SELL, 1, 25400, 25300, 500.0)]
    assert "HSIZ26 매도 1계약" in format_status(BAL, p, 50000, "09:00", INFO, NOW)


def test_report_and_log_line():
    assert format_report(BAL, POS, 50000, INFO, datetime(2026, 11, 23, 15, 0)) == \
        "⏰ 정기 보고 15:00 [모의]\n평가자산 $50,320.00 · 오늘 +0.64% · 포지션 1개 · 에러 0건"
    assert bal_log_line(BAL, POS, 50000) == "asset=50320.00 dps=50000.00 pnl=320.00 ret=+0.64% pos=1"


@pytest.mark.parametrize("v,want", [(25400, "25,400"), (0.64935, "0.64935"), (5800.25, "5,800.25"), (0, "0")])
def test_num(v, want):
    assert num(v) == want
