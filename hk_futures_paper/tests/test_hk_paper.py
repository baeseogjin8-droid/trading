"""스크리닝 규칙, 주문 확인 흐름, 키 안전장치 테스트. 네트워크/실키 없음."""
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest

import hk_paper
import screener as sc

TODAY = date(2026, 11, 19)


def series(n, start=100.0, step=1.0, vol=5000, end=TODAY - timedelta(days=1)):
    days = [end - timedelta(days=i) for i in range(n)][::-1]
    return [{"date": d.strftime("%Y%m%d"), "close": start + i * step, "volume": vol} for i, d in enumerate(days)]


def master(sym, base, y, m, exch="HKEX", tick="1"):
    return {"Symbol": sym, "SymbolNm": sym, "BscGdsCd": base, "ExchCd": exch,
            "LstngYr": y, "LstngM": m, "UntPrc": tick}


# ---------------------------------------------------------------- 스크리너
def test_hkex_filter_and_expired_months_removed():
    rows = [master("HMHX26", "HMH", "2026", "11"), master("HMHV26", "HMH", "2026", "10"),
            master("ESZ26", "ES", "2026", "12", exch="CME"), master("HSIZ26", "HSI", "26", "12")]
    syms = {c.symbol for c in sc.hkex_contracts(rows, TODAY)}
    assert syms == {"HMHX26", "HSIZ26"}


def test_month_letter_codes_from_real_master():
    rows = [master("HBIX26", "HBI", "2026", "X"), master("HBIZ26", "HBI", "2026", "Z"),
            master("HBIV26", "HBI", "2026", "V"), master("CUSF27", "CUS", "2027", "F")]
    cs = {c.symbol: c.month for c in sc.hkex_contracts(rows, TODAY)}
    assert cs == {"HBIX26": 11, "HBIZ26": 12, "CUSF27": 1}     # V(10월)은 만기 지남


def test_nearest_two_months_per_product():
    cs = sc.hkex_contracts([master(f"HMH{m}", "HMH", "2026", m) for m in ("11", "12")] +
                           [master("HMH01", "HMH", "2027", "01")], TODAY)
    assert [c.symbol for c in sc.nearest_per_product(cs)] == ["HMH11", "HMH12"]


def test_metrics_need_55_bars():
    c = sc.Contract("A", "A", "A", 2026, 12)
    m = sc.compute_metrics(c, series(40), today=TODAY)
    assert m.ma_long is None and any("부족" in r for r in m.reasons)
    m = sc.compute_metrics(c, series(80), today=TODAY)
    assert m.ma_short > m.ma_long and m.ret > 0


def test_stale_contract_excluded():
    c = sc.Contract("OLD", "OLD", "X", 2026, 11)
    m = sc.compute_metrics(c, series(80, end=TODAY - timedelta(days=30)), today=TODAY)
    assert m.ma_long is None and any("최근 일봉 없음" in r for r in m.reasons)


def test_screen_picks_strongest_uptrend_among_liquid():
    def mk(sym, base, step, vol):
        return sc.compute_metrics(sc.Contract(sym, sym, base, 2026, 12), series(80, step=step, vol=vol), today=TODAY)
    ms = [mk("UP1", "A", 1.0, 5000), mk("UP2", "B", 2.0, 5000),
          mk("DOWN", "C", -1.0, 9000), mk("THIN", "D", 5.0, 10)]
    reps, chosen = sc.screen(ms, min_avg_volume=1000, top_n=5)
    assert chosen.symbol == "UP2"
    by = {m.symbol: m for m in reps}
    assert not by["DOWN"].trend_up and not by["THIN"].liquid


def test_representative_month_is_most_traded():
    a = sc.compute_metrics(sc.Contract("HMHX26", "", "HMH", 2026, 11), series(80, vol=100), today=TODAY)
    b = sc.compute_metrics(sc.Contract("HMHZ26", "", "HMH", 2026, 12), series(80, vol=9000), today=TODAY)
    assert [m.symbol for m in sc.pick_representative([a, b])] == ["HMHZ26"]


def test_no_candidate_returns_none():
    m = sc.compute_metrics(sc.Contract("D", "D", "D", 2026, 12), series(80, step=-1), today=TODAY)
    assert sc.screen([m])[1] is None


@pytest.mark.parametrize("last,tick,ticks,buy,want", [
    (20000, 1, 2, True, 20002), (20000.4, 1, 2, True, 20002), (5800.25, 0.25, 2, True, 5800.75),
    (5800.25, 0.25, 2, False, 5799.75), (100, 0, 2, True, 100)])
def test_limit_price_on_tick_grid(last, tick, ticks, buy, want):
    assert sc.limit_price(last, tick, ticks, buy) == want


# ---------------------------------------------------------------- 키 안전장치
def test_paper_keys_required(monkeypatch, tmp_path):
    monkeypatch.setattr(hk_paper, "HERE", tmp_path)
    monkeypatch.delenv("APPKEY_FUTURE_FAKE", raising=False)
    monkeypatch.delenv("APPSECRET_FUTURE_FAKE", raising=False)
    with pytest.raises(hk_paper.Abort):
        hk_paper.paper_keys()


def test_paper_key_equal_to_live_key_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(hk_paper, "HERE", tmp_path)
    monkeypatch.setenv("APPKEY_FUTURE_FAKE", "SAMEKEY123")
    monkeypatch.setenv("APPSECRET_FUTURE_FAKE", "S")
    monkeypatch.setenv("LS_APPKEY", "SAMEKEY123")
    with pytest.raises(hk_paper.Abort) as ei:
        hk_paper.paper_keys()
    assert "SAMEKEY123" not in str(ei.value)


# ---------------------------------------------------------------- 주문 흐름
OKQ = dict(error_msg=None, status_code=200, rsp_cd="00000", rsp_msg="")


class FakeLS:
    def __init__(self, order_resp, positions=(), orders=(), trdp=20000.0, acct_fail=False):
        self.sent = []
        self.order_resp = order_resp
        self.positions, self.orders, self.trdp, self.acct_fail = list(positions), list(orders), trdp, acct_fail

    def accno(self):
        return self

    def CIDBQ01500(self, body):
        r = NS(**OKQ, block2=self.positions)
        if self.acct_fail:
            r = NS(error_msg="HTTP 500", status_code=500, rsp_cd="IGW00201", rsp_msg="", block2=[])
        return NS(req=lambda: r)

    def CIDBQ01800(self, body):
        self.order_query = body
        return NS(req=lambda: NS(**OKQ, block2=self.orders))

    def overseas_futureoption(self):
        return self

    def market(self):
        return self

    def order(self):
        return self

    def o3105(self, body):
        blk = NS(TrdP=self.trdp, CloseP=19900.0, UntPrc=1.0, DlStrtTm="091500", DlEndTm="163000")
        return NS(req=lambda: NS(block=blk, error_msg=None, status_code=200, rsp_cd="00000", rsp_msg=""))

    def CIDBT00100(self, body):
        self.sent.append(body)
        return NS(req=lambda: self.order_resp)


CHOSEN = NS(symbol="HMHZ26", name="Mini Hang Seng", ret=0.05)
OK = NS(status_code=200, error_msg=None, rsp_cd="00000", rsp_msg="ok", block2=NS(OvrsFutsOrdNo="2250"))


def test_order_not_sent_without_yes():
    ls = FakeLS(OK)
    assert hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "y") == 1
    assert ls.sent == []


def test_order_sent_on_yes_with_expected_fields():
    ls = FakeLS(OK)
    assert hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes") == 0
    b = ls.sent[0]
    assert (b.IsuCodeVal, b.FutsOrdTpCode, b.BnsTpCode, b.AbrdFutsOrdPtnCode, b.OrdQty) == \
        ("HMHZ26", "1", "2", "2", 1)
    assert b.OvrsDrvtOrdPrc == 20002.0      # TrdP(최근 체결가) 기준, CloseP(전일종가) 아님


@pytest.mark.parametrize("resp", [
    NS(status_code=500, error_msg="HTTP 500", rsp_cd="IGW00201", rsp_msg="", block2=None),
    NS(status_code=200, error_msg=None, rsp_cd="00000", rsp_msg="", block2=NS(OvrsFutsOrdNo="")),
    NS(status_code=200, error_msg=None, rsp_cd="00000", rsp_msg="", block2=None)])
def test_order_rejections_detected(resp):
    assert hk_paper.run_order(FakeLS(resp), CHOSEN, ticks=2, ask=lambda _: "yes") == 1


def test_existing_position_blocks_new_order():
    ls = FakeLS(OK, positions=[NS(IsuCodeVal="HMHZ26", BalQty=1.0)])
    assert hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes") == 1
    assert ls.sent == []


def test_todays_order_blocks_new_order_but_cancelled_does_not():
    ls = FakeLS(OK, orders=[NS(IsuCodeVal="HMHZ26", OvrsFutsOrdNo="2250", BnsTpNm="매수", TpCodeNm="신규")])
    assert hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes") == 1 and ls.sent == []
    ls = FakeLS(OK, orders=[NS(IsuCodeVal="HMHZ26", OvrsFutsOrdNo="2250", BnsTpNm="매수", TpCodeNm="취소")])
    assert hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes") == 0 and len(ls.sent) == 1


def test_account_query_failure_aborts_without_ordering():
    ls = FakeLS(OK, acct_fail=True)
    with pytest.raises(hk_paper.Abort):
        hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes")
    assert ls.sent == []


def test_no_trade_price_aborts_instead_of_using_prev_close():
    ls = FakeLS(OK, trdp=0.0)
    with pytest.raises(hk_paper.Abort):
        hk_paper.run_order(ls, CHOSEN, ticks=2, ask=lambda _: "yes")
    assert ls.sent == []


def test_no_response_warns_to_check_history(capsys):
    resp = NS(status_code=None, error_msg="Timeout", rsp_cd="", rsp_msg="", block2=None)
    assert hk_paper.run_order(FakeLS(resp), CHOSEN, ticks=2, ask=lambda _: "yes") == 1
    assert "주문내역" in capsys.readouterr().out


def test_live_key_in_other_project_env_file_is_refused(monkeypatch, tmp_path):
    live = tmp_path / "ma_cross_bot" / ".env"
    live.parent.mkdir()
    live.write_text("LS_APPKEY=LIVEKEY999", encoding="utf-8")
    monkeypatch.setattr(hk_paper, "HERE", tmp_path)
    monkeypatch.setattr(hk_paper, "LIVE_ENV_FILES", (live,))
    for v in hk_paper.LIVE_KEY_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("APPKEY_FUTURE_FAKE", "LIVEKEY999")
    monkeypatch.setenv("APPSECRET_FUTURE_FAKE", "S")
    with pytest.raises(hk_paper.Abort) as ei:
        hk_paper.paper_keys()
    assert "LIVEKEY999" not in str(ei.value)
