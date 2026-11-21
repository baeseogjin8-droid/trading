"""LSClient(programgarden-finance 래퍼) 테스트. 라이브러리를 가짜 객체로 대체, 네트워크 없음."""
import logging

import pytest

from data.ls_client import (DryRunBlocked, LSAPIError, LSAuthError, LSClient,
                            ensure_order_allowed)
from programgarden_finance.ls.status import RequestStatus

KEY, SECRET = "TESTKEY-0000-1111", "TESTSECRET-2222-3333"


class Row:
    def __init__(self, **kw):
        self.kw = {"date": "20261117", "open": 100, "high": 110, "low": 90, "close": 105,
                   "jdiff_vol": 1000, "value": 1, "jongchk": 0, "rate": 0.0, "pricechk": 0,
                   "ratevalue": 0, "sign": "2", **kw}

    def model_dump(self):
        return dict(self.kw)


class Resp:
    def __init__(self, rows=(), status=200, rsp_cd="00000", rsp_msg="정상", error_msg=None):
        self.block1 = list(rows)
        self.status_code, self.rsp_cd, self.rsp_msg, self.error_msg = status, rsp_cd, rsp_msg, error_msg


class FakeTR:
    def __init__(self, pages, fail_after=None):
        self.pages, self.fail_after = pages, fail_after

    def req(self):
        return self.pages[0]

    def occurs_req(self, callback=None, delay=1):
        out = []
        for i, p in enumerate(self.pages):
            if self.fail_after is not None and i == self.fail_after:
                callback and callback(p, RequestStatus.FAIL)
                break
            out.append(p)
            callback and callback(p, RequestStatus.RESPONSE)
        return out


class FakeLS:
    def __init__(self, tr=None, login_ok=True, login_exc=None):
        self.tr, self.login_ok, self.login_exc = tr, login_ok, login_exc
        self.login_calls, self.t8451_calls = [], []

    def login(self, **kw):
        self.login_calls.append(kw)
        if self.login_exc:
            raise self.login_exc
        return self.login_ok

    def korea_stock(self):
        return self

    def chart(self):
        return self

    def t8451(self, body, options=None):
        self.t8451_calls.append((body, options))
        return self.tr


def client(fake, **kw):
    return LSClient(KEY, SECRET, ls=fake, **kw)


def test_daily_chart_sends_documented_inblock_and_rate_limit():
    fake = FakeLS(FakeTR([Resp([Row()])]))
    rows = client(fake).daily_chart("005930", "20240101", "20241231", adjusted=True)
    body, opts = fake.t8451_calls[0]
    assert (body.shcode, body.gubun, body.qrycnt, body.sdate, body.edate) == \
        ("005930", "2", 500, "20240101", "20241231")
    assert body.sujung == "Y" and body.comp_yn == "N" and body.exchgubun == "K"
    assert opts.rate_limit_count == 1 and opts.rate_limit_seconds == 1 and opts.on_rate_limit == "wait"
    assert rows == [{"date": "20261117", "open": 100, "high": 110, "low": 90, "close": 105,
                     "jdiff_vol": 1000, "value": 1}]


def test_daily_chart_flattens_all_pages():
    fake = FakeLS(FakeTR([Resp([Row(date="20261117")]), Resp([Row(date="20261116"), Row(date="20261113")])]))
    rows = client(fake).daily_chart("005930", "", "20261117")
    assert [r["date"] for r in rows] == ["20261117", "20261116", "20261113"]


def test_unadjusted_sends_sujung_n():
    fake = FakeLS(FakeTR([Resp()]))
    client(fake).daily_chart("005930", "", "20261117", adjusted=False)
    assert fake.t8451_calls[0][0].sujung == "N"


def test_mid_pagination_failure_raises_instead_of_partial_data():
    bad = Resp(status=500, rsp_cd="IGW00201", rsp_msg="호출 거래건수를 초과하였습니다.",
               error_msg="HTTP 500: 호출 거래건수를 초과하였습니다.")
    fake = FakeLS(FakeTR([Resp([Row()]), bad], fail_after=1))
    with pytest.raises(LSAPIError) as ei:
        client(fake).daily_chart("005930", "", "20261117")
    assert ei.value.rsp_cd == "IGW00201"


@pytest.mark.parametrize("resp", [
    Resp(status=500, rsp_cd="IGW00201", error_msg="HTTP 500"),
    Resp(status=None, rsp_cd="", error_msg="ConnectionError"),
    Resp(status=200, rsp_cd="IGW40013", rsp_msg="데이터 조회에 실패 했습니다."),
])
def test_first_page_error_raises(resp):
    fake = FakeLS(FakeTR([resp]))
    with pytest.raises(LSAPIError):
        client(fake).daily_chart("005930", "", "20261117", continuous=False)


def test_login_once_and_failure_modes():
    fake = FakeLS(FakeTR([Resp()]))
    c = client(fake, paper_trading=True)
    c.daily_chart("005930", "", "20261117")
    c.daily_chart("005930", "", "20261117")
    assert len(fake.login_calls) == 1
    assert fake.login_calls[0] == {"appkey": KEY, "appsecretkey": SECRET, "paper_trading": True}

    with pytest.raises(LSAuthError):
        client(FakeLS(login_ok=False)).login()
    with pytest.raises(LSAuthError) as ei:
        client(FakeLS(login_exc=RuntimeError(f"bad key {SECRET}"))).login()
    assert SECRET not in str(ei.value)       # 예외 메시지로 키가 새지 않음


def test_order_tr_blocked_in_dry_run():
    with pytest.raises(DryRunBlocked):
        ensure_order_allowed("CSPAT00601", dry_run=True)
    ensure_order_allowed("CSPAT00601", dry_run=False)     # 차단 해제 시 통과
    ensure_order_allowed("t8451", dry_run=True)            # 조회 TR은 항상 통과


def test_secrets_not_in_repr_or_logs(caplog):
    fake = FakeLS(FakeTR([Resp([Row()])]))
    c = client(fake)
    with caplog.at_level(logging.DEBUG):
        c.daily_chart("005930", "", "20261117")
    text = caplog.text + repr(c)
    assert KEY not in text and SECRET not in text


def test_empty_keys_rejected():
    with pytest.raises(ValueError):
        LSClient("", "", ls=FakeLS())
