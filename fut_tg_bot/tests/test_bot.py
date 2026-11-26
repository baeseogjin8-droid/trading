from datetime import datetime
from types import SimpleNamespace as NS

import pytest

import botlog
from bot import Bot, next_slot
from config import Settings
from fakes import FakeLS, bal_row, ord_row, resp
from fakes_tg import Clock, FakeTg
from ls_api import LsApi


@pytest.fixture
def env(tmp_path):
    clock = Clock(datetime(2026, 11, 23, 9, 0, 0))
    s = Settings(appkey="k", appsecret="s", tg_token="t", tg_chat_id=555, dry_run=False,
                 log_dir=tmp_path / "logs", data_dir=tmp_path / "data")
    botlog.setup_logging(s.log_dir, s.secrets(), clock=clock, console=False)
    ls = FakeLS(CIDBQ03000=resp(block2=[bal_row()]), CIDBQ01500=resp(block2=[]), CIDBQ01800=resp(block2=[]),
                o3105=resp(block=NS(SymbolNm="Hang Seng Dec26", TrdP=25462, UntPrc=1)),
                CIDBT00100=resp(block2=NS(OvrsFutsOrdNo="0000123")))
    tg = FakeTg(clock)
    bot = Bot(s, LsApi(ls), tg, clock=clock, poll_seconds=0)
    yield NS(bot=bot, ls=ls, tg=tg, clock=clock, log=lambda: "".join(
        p.read_text(encoding="utf-8") for p in sorted(s.log_dir.glob("*.log"))))
    log = botlog.logging.getLogger(botlog.LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()


@pytest.mark.parametrize("now,want", [
    (datetime(2026, 11, 23, 9, 0, 0), datetime(2026, 11, 23, 10, 0)),
    (datetime(2026, 11, 23, 9, 59, 59), datetime(2026, 11, 23, 10, 0)),
    (datetime(2026, 11, 23, 23, 30), datetime(2026, 11, 24, 0, 0)),
])
def test_next_slot_hourly(now, want):
    assert next_slot(now, 60) == want


def test_start_skips_old_messages_sends_start_and_logs_balance(env):
    env.bot.start()
    assert env.tg.skipped
    assert env.tg.texts()[0].startswith("🤖 [모의] 봇 시작 09:00")
    assert "START   mode=PAPER_ORDER" in env.log() and "BAL     asset=50000.00" in env.log()


def test_hourly_report_only_on_the_hour(env):
    env.bot.start()
    env.clock.advance(minutes=30)
    env.bot.tick()
    assert not any("정기 보고" in t for t in env.tg.texts())
    env.clock.advance(minutes=30)
    env.bot.tick()
    assert env.tg.texts()[-1].startswith("⏰ 정기 보고 10:00 [모의]")
    env.bot.tick()
    assert sum("정기 보고" in t for t in env.tg.texts()) == 1


def test_buy_yes_then_fill_notification(env):
    env.bot.start()
    env.tg.say("/buy HSIZ26 1")
    env.bot.tick()
    env.tg.say("/yes")
    env.bot.tick()
    assert env.tg.texts()[-1].startswith("✅ 주문 접수")
    env.ls.responses["CIDBQ01800"] = resp(block2=[ord_row(exec_qty=1, exec_price=25464, unfilled=0)])
    env.clock.advance(seconds=20)
    env.bot.tick()
    assert env.tg.texts()[-1] == "🎯 체결  HSIZ26 매수 1계약 @25,464"
    assert "FILL    BUY HSIZ26 1 @25464" in env.log()


def test_three_failures_alert_once_then_recovery(env):
    env.bot.start()
    env.ls.responses["CIDBQ03000"] = resp(status=500, error_msg="서버 오류")
    for _ in range(4):
        env.tg.say("/status")
        env.bot.tick()
    alerts = [t for t in env.tg.texts() if t.startswith("🚨")]
    assert len(alerts) == 1 and "3회 연속" in alerts[0]
    env.ls.responses["CIDBQ03000"] = resp(block2=[bal_row()])
    env.tg.say("/status")
    env.bot.tick()
    assert any(t.startswith("✅ 복구") for t in env.tg.texts())
    assert env.tg.texts()[-1].startswith("📊 계좌 상태")
    assert "오늘 에러 4건" in env.tg.texts()[-1]


def test_error_count_resets_next_day(env):
    env.bot.start()
    env.bot.info.errors_today = 5
    env.clock.t = datetime(2026, 11, 24, 0, 0, 1)
    env.bot.tick()
    assert env.bot.info.errors_today == 0


def test_run_handles_ctrl_c(env, monkeypatch):
    def boom():
        raise KeyboardInterrupt
    monkeypatch.setattr(env.bot, "tick", boom)
    env.bot.run()
    assert "STOP    Ctrl+C" in env.log() and env.tg.texts()[-1].startswith("🛑 [모의] 봇 종료")
