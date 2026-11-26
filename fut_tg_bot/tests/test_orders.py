from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from fakes import FakeLS, ord_row, pos_row, resp
from ls_api import BUY, SELL, LsApi
from orders import OrderDesk, limit_price, query_dates

NOW = datetime(2026, 11, 23, 14, 1, 10)
QUOTE = resp(block=NS(SymbolNm="Hang Seng Dec26", TrdP=25462, UntPrc=1))


def make(positions=(), orders=(), dry_run=False, order_resp=None, quote=QUOTE):
    ls = FakeLS(o3105=quote, CIDBQ01500=resp(block2=list(positions)),
                CIDBQ01800=resp(block2=list(orders)),
                CIDBT00100=order_resp or resp(block2=NS(OvrsFutsOrdNo="0000123")))
    return OrderDesk(LsApi(ls), max_qty=1, ticks=2, confirm_seconds=60, dry_run=dry_run), ls


def sent(ls):
    return [b for n, b in ls.calls if n == "CIDBT00100"]


@pytest.mark.parametrize("last,tick,ticks,buy,want", [
    (20000, 1, 2, True, 20002), (20000.4, 1, 2, True, 20002), (5800.25, 0.25, 2, True, 5800.75),
    (5800.25, 0.25, 2, False, 5799.75), (100, 0, 2, True, 100)])
def test_limit_price_on_tick_grid(last, tick, ticks, buy, want):
    assert limit_price(last, tick, ticks, buy) == want


def test_query_dates_today_and_yesterday():
    assert query_dates(NOW) == ["20261123", "20261122"]


def test_buy_prepare_shows_drawing_text_and_sends_on_yes():
    desk, ls = make()
    text = desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert "종목  HSIZ26 (Hang Seng Dec26)" in text
    assert "방향  매수 신규 1계약" in text
    assert "가격  지정가 25,464 (현재가 25,462 +2틱)" in text
    assert not sent(ls)                                   # 확인 전에는 전송 안 함
    reply = desk.confirm(NOW + timedelta(seconds=5))
    assert reply.startswith("✅ 주문 접수  주문번호 0000123")
    body = sent(ls)[0]
    assert (body.BnsTpCode, body.OvrsDrvtOrdPrc, body.OrdQty, body.AbrdFutsOrdPtnCode) == ("2", 25464, 1, "2")
    assert desk.open_orders == 1


def test_double_yes_sends_once():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    desk.confirm(NOW)
    assert "없습니다" in desk.confirm(NOW)
    assert len(sent(ls)) == 1


def test_sell_with_long_position_is_close():
    desk, ls = make(positions=[pos_row(side="2", qty=1)])
    text = desk.prepare(SELL, "HSIZ26", 1, NOW)
    assert "매도 보유 매수 청산 1계약" in text and "25,460 (현재가 25,462 −2틱)" in text
    desk.confirm(NOW)
    assert sent(ls)[0].BnsTpCode == "1"


def test_sell_without_position_is_new_short_with_warning():
    desk, _ = make()
    assert "공매도 포지션" in desk.prepare(SELL, "HSIZ26", 1, NOW)


def test_buy_when_already_long_exceeds_limit():
    desk, _ = make(positions=[pos_row(side="2", qty=1)])
    assert "한도" in desk.prepare(BUY, "HSIZ26", 1, NOW) and desk.pending is None


def test_open_order_counts_toward_limit():
    desk, _ = make(orders=[ord_row(side="2", unfilled=1)])
    assert "한도" in desk.prepare(BUY, "HSIZ26", 1, NOW)


def test_qty_over_max_refused():
    desk, _ = make()
    assert "1~1계약" in desk.prepare(BUY, "HSIZ26", 2, NOW)


def test_no_trade_price_refused():
    desk, _ = make(quote=resp(block=NS(SymbolNm="", TrdP=0, UntPrc=1)))
    assert "최근 체결가가 없습니다" in desk.prepare(BUY, "HSIZ26", 1, NOW)


def test_confirm_after_60s_expires_without_sending():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert desk.confirm(NOW + timedelta(seconds=61)).startswith("⌛")
    assert not sent(ls)


def test_only_one_pending_at_a_time():
    desk, _ = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert "확인 대기 중" in desk.prepare(SELL, "HSIZ26", 1, NOW + timedelta(seconds=10))
    assert "공매도" in desk.prepare(SELL, "HSIZ26", 1, NOW + timedelta(seconds=61))   # 만료 후엔 새 주문 가능


def test_no_cancels():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert desk.cancel().startswith("취소했습니다")
    assert desk.confirm(NOW).startswith("확인 대기 중인 주문이 없습니다") and not sent(ls)


def test_recheck_before_send_blocks_if_position_appeared():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    ls.responses["CIDBQ01500"] = resp(block2=[pos_row(side="2", qty=1)])   # 그 사이 다른 곳에서 매수됨
    assert "보내지 않았습니다" in desk.confirm(NOW) and not sent(ls)


def test_dry_run_never_sends():
    desk, ls = make(dry_run=True)
    assert "DRY_RUN" in desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert desk.confirm(NOW).startswith("🧪 [DRY_RUN]")
    assert not sent(ls) and desk.open_orders == 0


def test_rejected_order_message():
    desk, _ = make(order_resp=resp(status=400, rsp_cd="01234", rsp_msg="주문가능금액 부족", block2=None))
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert desk.confirm(NOW) == "❌ 주문 거부 [rsp_cd 01234] 주문가능금액 부족"


def test_no_response_locks_symbol_for_a_while():
    desk, ls = make(order_resp=resp(status=None, error_msg="timeout"))
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    assert desk.confirm(NOW).startswith("⚠️ 응답 없음")
    assert "잠시 막아두었습니다" in desk.prepare(BUY, "HSIZ26", 1, NOW + timedelta(seconds=10))
    assert "주문 확인" in desk.prepare(BUY, "HSIZ26", 1, NOW + timedelta(seconds=31))


def test_fill_detected_once_then_untracked():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    desk.confirm(NOW)
    assert desk.check_fills(NOW) == []                                     # 아직 미체결
    ls.responses["CIDBQ01800"] = resp(block2=[ord_row(exec_qty=1, exec_price=25464, unfilled=0)])
    assert desk.check_fills(NOW) == ["🎯 체결  HSIZ26 매수 1계약 @25,464"]
    assert desk.tracked == {} and desk.check_fills(NOW) == []


def test_fill_matches_zero_padded_order_no():
    # 실제 모의: 주문 응답 '1178', 주문내역 '0000001178'
    desk, ls = make(order_resp=resp(block2=NS(OvrsFutsOrdNo="1178")))
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    desk.confirm(NOW)
    ls.responses["CIDBQ01800"] = resp(block2=[ord_row(no="0000001178", exec_qty=1, exec_price=25464, unfilled=0)])
    assert desk.check_fills(NOW) == ["🎯 체결  HSIZ26 매수 1계약 @25,464"]
    assert desk.tracked == {}


def test_cancelled_order_reported_and_untracked():
    desk, ls = make()
    desk.prepare(BUY, "HSIZ26", 1, NOW)
    desk.confirm(NOW)
    ls.responses["CIDBQ01800"] = resp(block2=[ord_row(unfilled=0, canc=1, status="취소")])
    assert desk.check_fills(NOW) == ["🚫 HSIZ26 주문 0000123 취소 (체결 0/1)"]
    assert desk.tracked == {}
