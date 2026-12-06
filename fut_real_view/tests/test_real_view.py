import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import real_view as rv  # noqa: E402

SRC = (Path(__file__).resolve().parents[1] / "real_view.py").read_text(encoding="utf-8")


def test_no_order_code_in_source():
    # 주문 TR(CIDBT*), 주문 함수 흔적이 없어야 한다
    assert not re.search(r"CIDBT|send_order|order\(\)", SRC)
    assert "paper_trading=False" in SRC


@pytest.mark.parametrize("acct,show,want", [
    ("55512345871", False, "*******5871"), ("55512345871", True, "55512345871"), ("123", False, "123"), ("", False, "")])
def test_mask(acct, show, want):
    assert rv.mask(acct, show) == want


def test_load_keys_requires_values(tmp_path):
    env = tmp_path / ".env"
    env.write_text("APPKEY_FUTURE_REAL=\nAPPSECRET_FUTURE_REAL=\n", encoding="utf-8")
    with pytest.raises(rv.ViewError, match="실투자 키"):
        rv.load_keys(env, mock_files=())
    env.write_text("APPKEY_FUTURE_REAL=발급받은키\nAPPSECRET_FUTURE_REAL=x1\n", encoding="utf-8")
    with pytest.raises(rv.ViewError):
        rv.load_keys(env, mock_files=())


def test_load_keys_refuses_mock_key(tmp_path):
    mock_dir = tmp_path / "fut_tg_bot"
    mock_dir.mkdir()
    (mock_dir / ".env").write_text("APPKEY_FUTURE_FAKE=SAMEKEY123\n", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("APPKEY_FUTURE_REAL=SAMEKEY123\nAPPSECRET_FUTURE_REAL=S9\n", encoding="utf-8")
    with pytest.raises(rv.ViewError, match="모의투자 키"):
        rv.load_keys(env, mock_files=(mock_dir / ".env",))


def test_load_keys_ok_and_bom(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes("﻿APPKEY_FUTURE_REAL=REALK1\nAPPSECRET_FUTURE_REAL=REALS1\n".encode("utf-8"))
    assert rv.load_keys(env, mock_files=()) == ("REALK1", "REALS1")


def test_report_masks_account_and_skips_empty_currencies():
    d = {"account": "55512345871",
         "balances": [{"cur": "USD", "deposit": 1234.5, "asset": 1300, "orderable": 1000, "eval_pnl": 65.5,
                       "realized": 0, "margin": 200},
                      {"cur": "JPY", "deposit": 0, "asset": 0, "orderable": 0, "eval_pnl": 0, "realized": 0,
                       "margin": 0}],
         "positions": [{"symbol": "HMHZ26", "name": "Mini Hang Seng", "side": "매수", "qty": 1, "avg": 22382,
                        "now": 22683, "pnl": 3010}]}
    text = rv.report(d)
    assert "계좌번호  *******5871" in text and "55512345871" not in text
    assert "USD" in text and "JPY" not in text
    assert "HMHZ26 Mini Hang Seng  매수 1계약 @22,382 → 22,683  평가손익 3,010" in text
    assert "55512345871" in rv.report(d, show_account=True)


def test_report_no_data():
    text = rv.report({"account": "", "balances": [], "positions": []})
    assert "(응답에 없음)" in text and "통화별 잔고(CIDBQ03000) 없음" in text and "보유 포지션 없음" in text


def test_report_shows_krw_deposit_from_cidbq05300():
    # 2026-12-03 실계좌: CIDBQ03000은 비고 CIDBQ05300에만 KRW 1,332
    text = rv.report({"account": "00455702226", "balances": [], "positions": [],
                      "deposits": [{"cur": "KRW", "deposit": 1332, "orderable": 1332, "withdrawable": 1332,
                                    "eval_pnl": 0, "margin": 0}]})
    assert " KRW  예수금 1,332 · 주문가능 1,332 · 인출가능 1,332" in text
    assert "*******2226" in text
