from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

import botlog
from bot import Bot
from commands import Dispatcher
from config import Settings
from exits import ExitRule, ExitWatcher, hit, levels
from fakes import FakeLS, bal_row, ord_row, pos_row, resp
from fakes_tg import Clock, FakeTg
from ls_api import BUY, SELL, LsApi, Position
from orders import OrderDesk
from telegram_api import Message

NOW = datetime(2026, 11, 26, 11, 30, 0)


def quote(last, tick=1):
    return resp(block=NS(SymbolNm="Mini Hang Seng(2026.12)", TrdP=last, UntPrc=tick))


def make(tmp_path, positions=(pos_row(sym="HMHZ26", avg=22382, now=22395),), last=22395, orders=(),
         dry_run=False, order_resp=None):
    ls = FakeLS(o3105=quote(last), CIDBQ01500=resp(block2=list(positions)), CIDBQ01800=resp(block2=list(orders)),
                CIDBT00100=order_resp or resp(block2=NS(OvrsFutsOrdNo="0001179")))
    api = LsApi(ls)
    desk = OrderDesk(api, max_qty=1, ticks=2, confirm_seconds=60, dry_run=dry_run)
    return ExitWatcher(api, desk, tmp_path / "exits.json"), ls


def sent(ls):
    return [b for n, b in ls.calls if n == "CIDBT00100"]


@pytest.fixture(autouse=True)
def _log(tmp_path):
    botlog.setup_logging(tmp_path / "logs", [], console=False)
    yield
    log = botlog.logging.getLogger(botlog.LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()


# ------------------------------------------------------------ 계산
def test_levels_and_hit_long_and_short():
    r = ExitRule("X", 0.05, 0.10)
    long = Position("X", "", BUY, 1, 22382, 0, 0)
    stop, take = levels(r, long)
    assert stop == pytest.approx(21262.9) and take == pytest.approx(24620.2)
    assert hit(r, long, 21262) == "손절" and hit(r, long, 24621) == "익절" and hit(r, long, 22400) is None
    short = Position("X", "", SELL, 1, 20000, 0, 0)
    assert levels(r, short) == pytest.approx((21000, 18000))
    assert hit(r, short, 21000) == "손절" and hit(r, short, 18000) == "익절" and hit(r, short, 20500) is None


# ------------------------------------------------------------ 자동 청산
def test_no_hit_sends_nothing(tmp_path):
    w, ls = make(tmp_path)
    w.set("HMHZ26", 0.05, 0.10)
    assert w.check(NOW) == [] and not sent(ls)


def test_stop_hit_sells_whole_long_position_without_confirm(tmp_path):
    w, ls = make(tmp_path, last=21260)
    w.set("HMHZ26", 0.05, 0.10)
    msgs = w.check(NOW)
    body = sent(ls)[0]
    assert (body.BnsTpCode, body.OvrsDrvtOrdPrc, body.OrdQty) == ("1", 21258, 1)     # 매도, 현재가 −2틱
    assert msgs[0].startswith("🔔 손절 도달 [모의] HMHZ26 현재가 21,260 (평균가 22,382, −5%)")
    assert "✅ 주문 접수  주문번호 0001179" in msgs[0]


def test_take_hit_sells(tmp_path):
    w, ls = make(tmp_path, last=24625)
    w.set("HMHZ26", 0.05, 0.10)
    assert w.check(NOW)[0].startswith("🔔 익절 도달")
    assert sent(ls)[0].BnsTpCode == "1"


def test_short_position_stop_buys_back(tmp_path):
    w, ls = make(tmp_path, positions=[pos_row(sym="HMHZ26", side="1", avg=20000)], last=21001)
    w.set("HMHZ26", 0.05, 0.10)
    w.check(NOW)
    body = sent(ls)[0]
    assert (body.BnsTpCode, body.OvrsDrvtOrdPrc) == ("2", 21003)                      # 매수 청산, +2틱


def test_no_second_order_while_first_is_open(tmp_path):
    w, ls = make(tmp_path, last=21260)
    w.set("HMHZ26", 0.05, 0.10)
    w.check(NOW)
    w.check(NOW + timedelta(seconds=15))                    # 봇이 추적 중인 미체결 → 안 보냄
    assert len(sent(ls)) == 1


def test_existing_open_close_order_blocks_send(tmp_path):
    w, ls = make(tmp_path, last=21260, orders=[ord_row(sym="HMHZ26", side="1", unfilled=1)])
    w.set("HMHZ26", 0.05, 0.10)
    assert w.check(NOW) == [] and not sent(ls)


def test_rejected_retries_after_interval_and_notifies_once(tmp_path):
    w, ls = make(tmp_path, last=21260, order_resp=resp(status=500, rsp_cd="01425", rsp_msg="장 종료"))
    w.set("HMHZ26", 0.05, 0.10)
    first = w.check(NOW)
    assert len(first) == 1 and "❌ 주문 거부 [rsp_cd 01425]" in first[0] and "60초마다" in first[0]
    assert w.check(NOW + timedelta(seconds=30)) == [] and len(sent(ls)) == 1     # 60초 전에는 안 보냄
    assert w.check(NOW + timedelta(seconds=61)) == [] and len(sent(ls)) == 2     # 다시 보내지만 알림은 안 함
    ls.responses["CIDBT00100"] = resp(block2=NS(OvrsFutsOrdNo="0001180"))
    ok = w.check(NOW + timedelta(seconds=130))
    assert "주문번호 0001180" in ok[0]


def test_dry_run_records_once(tmp_path):
    w, ls = make(tmp_path, last=21260, dry_run=True)
    w.set("HMHZ26", 0.05, 0.10)
    assert "DRY_RUN" in w.check(NOW)[0]
    assert w.check(NOW + timedelta(seconds=15)) == []
    assert not sent(ls)


def test_rule_waits_without_position_then_removed_after_close(tmp_path):
    w, ls = make(tmp_path, positions=[])
    assert "보유가 없습니다" in w.set("HMHZ26", 0.05, 0.10)
    for i in range(5):                                       # 보유를 본 적 없음 → 지우지 않음
        assert w.check(NOW + timedelta(seconds=i)) == []
    assert "HMHZ26" in w.rules
    ls.responses["CIDBQ01500"] = resp(block2=[pos_row(sym="HMHZ26", avg=22382)])
    w.check(NOW)
    ls.responses["CIDBQ01500"] = resp(block2=[])
    assert w.check(NOW) == [] and w.check(NOW) == []         # 2회까지는 유지 (조회 공백 대비)
    assert w.check(NOW) == ["✅ HMHZ26 보유 0 확인 — 손절·익절 해제"]
    assert w.rules == {}


def test_rules_persist_across_restart(tmp_path):
    w, _ = make(tmp_path)
    w.set("HMHZ26", 0.05, 0.10)
    w2, _ = make(tmp_path)
    assert w2.rules["HMHZ26"].stop_pct == 0.05 and w2.rules["HMHZ26"].take_pct == 0.10
    w2.remove("HMHZ26")
    w3, _ = make(tmp_path)
    assert w3.rules == {}


def test_no_position_no_order_even_if_price_hit(tmp_path):
    w, ls = make(tmp_path, positions=[], last=1)
    w.set("HMHZ26", 0.05, 0.10)
    assert w.check(NOW) == [] and not sent(ls)


# ------------------------------------------------------------ 명령
@pytest.fixture
def disp(tmp_path):
    w, ls = make(tmp_path)
    return Dispatcher(555, w.desk, lambda now: "STATUS", exits=w), w


def say(d, text):
    return d.handle(Message(555, text, int(NOW.timestamp())), NOW)


def test_exit_command_set_show_off(disp):
    d, w = disp
    r = say(d, "/exit hmhz26 5 10")
    assert r.startswith("🛡 손절·익절 설정 [모의] HMHZ26  손절 −5% · 익절 +10%")
    assert "손절 21,262.9 (−5%) · 익절 24,620.2 (+10%)" in r
    assert "HMHZ26 매수 1계약 @22,382" in say(d, "/exit")
    assert "해제" in say(d, "/exit HMHZ26 off") and w.rules == {}
    assert say(d, "/exit").startswith("🛡 손절·익절 없음")


@pytest.mark.parametrize("text", ["/exit HMHZ26 5", "/exit HMHZ26 0 10", "/exit HMHZ26 5 abc", "/exit HMHZ26 5 100"])
def test_exit_command_rejects_bad_input(disp, text):
    d, w = disp
    assert say(d, text).startswith("❓") and w.rules == {}


# ------------------------------------------------------------ 봇 루프
def test_bot_loop_auto_close_and_fill_notice(tmp_path):
    clock = Clock(NOW)
    s = Settings(appkey="k", appsecret="s", tg_token="t", tg_chat_id=555, dry_run=False,
                 log_dir=tmp_path / "logs", data_dir=tmp_path / "data")
    ls = FakeLS(CIDBQ03000=resp(block2=[bal_row()]), CIDBQ01500=resp(block2=[pos_row(sym="HMHZ26", avg=22382)]),
                CIDBQ01800=resp(block2=[]), o3105=quote(22395),
                CIDBT00100=resp(block2=NS(OvrsFutsOrdNo="0001179")))
    tg = FakeTg(clock)
    bot = Bot(s, LsApi(ls), tg, clock=clock, poll_seconds=0)
    bot.start()
    tg.say("/exit HMHZ26 5 10")
    bot.tick()
    assert tg.texts()[-1].startswith("🛡 손절·익절 설정")
    ls.responses["o3105"] = quote(21250)
    clock.advance(seconds=16)
    bot.tick()
    assert tg.texts()[-1].startswith("🔔 손절 도달")
    assert "🛡 손절·익절" in (tg.say("/status") or bot.tick() or tg.texts()[-1])
    ls.responses["CIDBQ01800"] = resp(block2=[ord_row(no="0001179", sym="HMHZ26", side="1", exec_qty=1,
                                                      exec_price=21248, unfilled=0)])
    clock.advance(seconds=16)
    bot.tick()
    assert "🎯 체결  HMHZ26 매도 1계약 @21,248" in tg.texts()
