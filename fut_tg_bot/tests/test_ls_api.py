import pytest
from types import SimpleNamespace as NS

from fakes import FakeLS, bal_row, ord_row, pos_row, resp
from ls_api import BUY, SELL, ApiError, LsApi, is_order_accepted


def api(**r):
    return LsApi(FakeLS(**r))


def test_login_is_paper_trading():
    a = api()
    a.login("k", "s")
    assert a.ls.calls[0] == ("login", True)


def test_login_failure():
    a = api()
    a.ls.login_ok = False
    with pytest.raises(ApiError, match="로그인"):
        a.login("k", "s")


def test_balance_prefers_total_row_and_accepts_non_00000_code():
    a = api(CIDBQ03000=resp(block2=[bal_row(asset=1, cur="HKD"), bal_row(asset=50320, pnl=320)], rsp_cd="00136"))
    b = a.balance()
    assert b.asset == 50320 and b.eval_pnl == 320 and b.currency == "USD"


@pytest.mark.parametrize("r", [resp(status=500, error_msg="서버 오류"), resp(status=None), None,
                               resp(block2=[])])
def test_balance_failures_raise(r):
    with pytest.raises(ApiError, match="CIDBQ03000"):
        api(CIDBQ03000=r).balance()


def test_positions_mapping_and_empty_rows_skipped():
    a = api(CIDBQ01500=resp(block2=[pos_row(), pos_row(sym="MHIZ26", side="1", qty=1, pnl=-5), pos_row(qty=0)]))
    ps = a.positions()
    assert [(p.symbol, p.side, p.signed_qty) for p in ps] == [("HSIZ26", BUY, 1), ("MHIZ26", SELL, -1)]
    body = a.ls.calls[0][1]
    assert body.QryDt == "" and body.BalTpCode == "1"


def test_quote_uses_last_trade_not_prev_close():
    a = api(o3105=resp(block=NS(SymbolNm="Hang Seng Dec26", TrdP=0, UntPrc=1, CloseP=25000)))
    q = a.quote("HSIZ26")
    assert q.last == 0 and q.tick == 1 and q.name == "Hang Seng Dec26"


def test_orders_merges_dates_and_filters_symbol():
    rows = {"20261123": [ord_row(no="1"), ord_row(no="X", sym="OTHER")], "20261122": [ord_row(no="1"), ord_row(no="2")]}
    a = api(CIDBQ01800=lambda body: resp(block2=rows[body.OrdDt]))
    got = a.orders("HSIZ26", ["20261123", "20261122"])
    assert sorted(o.order_no for o in got) == ["1", "2"]
    assert got[0].open_qty_signed == 1


def test_build_order_fields():
    o = LsApi().build_order("HSIZ26", SELL, 1, 25458, "20261123")
    assert (o.BnsTpCode, o.AbrdFutsOrdPtnCode, o.FutsOrdTpCode, o.OrdQty, o.OvrsDrvtOrdPrc) == ("1", "2", "1", 1, 25458)
    assert LsApi().build_order("HSIZ26", BUY, 1, 1.0, "20261123").BnsTpCode == "2"


def test_send_order_accepted():
    a = api(CIDBT00100=resp(block2=NS(OvrsFutsOrdNo="0000123")))
    r = a.send_order("HSIZ26", BUY, 1, 25466, "20261123")
    assert r.accepted and r.order_no == "0000123"


@pytest.mark.parametrize("r,no_resp", [
    (resp(block2=NS(OvrsFutsOrdNo=""), rsp_cd="00000"), False),          # 코드는 정상인데 주문번호 없음
    (resp(status=400, rsp_cd="01234", rsp_msg="주문가능금액 부족", block2=None), False),
    (resp(status=None, error_msg="timeout"), True),
    (RuntimeError("network"), True),
])
def test_send_order_not_accepted(r, no_resp):
    res = api(CIDBT00100=r).send_order("HSIZ26", BUY, 1, 25466, "20261123")
    assert not res.accepted and res.no_response is no_resp


def test_is_order_accepted_none():
    assert not is_order_accepted(None)
