"""통합 테스트: main.main → 로그인 → 텔레그램 확인 → 봇 루프 → 로그 파일.
LS와 텔레그램만 가짜. 시나리오: 시작 → 남의 채팅 /buy(무시) → /status → /buy → /yes → 체결 → 정시 보고 → 종료.
"""
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

import botlog
import main as app
from fakes import FakeLS, bal_row, ord_row, pos_row, resp
from fakes_tg import Clock, FakeTg
from ls_api import LsApi
from telegram_api import Message

ENV = ("APPKEY_FUTURE_FAKE=paperkey\nAPPSECRET_FUTURE_FAKE=papersecret\n"
       "TELEGRAM_BOT_TOKEN=123:SECRETTOKEN\nTELEGRAM_CHAT_ID=555\n")


class ScriptedTg(FakeTg):
    """tick마다 시계를 20초씩 움직이고, 정해진 tick에 메시지/LS 상태 변경을 일으킨다."""

    def __init__(self, clock, script):
        super().__init__(clock)
        self.script, self.n = script, 0

    def get_updates(self, timeout=5):
        self.clock.advance(seconds=20)
        self.n += 1
        action = self.script.get(self.n)
        if callable(action):
            action()
            return []
        if action == "STRANGER":
            return [Message(999, "/buy HSIZ26 1", int(self.clock().timestamp()))]
        return [Message(555, action, int(self.clock().timestamp()))] if action else []


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in ("APPKEY_FUTURE_FAKE", "APPSECRET_FUTURE_FAKE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
              "DRY_RUN", "APPKEY", "LS_APPKEY"):
        monkeypatch.delenv(k, raising=False)
    yield
    log = botlog.logging.getLogger(botlog.LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()


def run_scenario(tmp_path, dry_run: bool):
    env = tmp_path / ".env"
    env.write_text(ENV + f"DRY_RUN={'true' if dry_run else 'false'}\n", encoding="utf-8")
    clock = Clock(datetime(2026, 11, 23, 9, 58, 0))
    ls = FakeLS(CIDBQ03000=resp(block2=[bal_row(asset=50000)], rsp_cd="00136"), CIDBQ01500=resp(block2=[]),
                CIDBQ01800=resp(block2=[]), o3105=resp(block=NS(SymbolNm="Hang Seng Dec26", TrdP=25462, UntPrc=1)),
                CIDBT00100=resp(block2=NS(OvrsFutsOrdNo="0000123")))

    def filled():
        ls.responses["CIDBQ01800"] = resp(block2=[ord_row(exec_qty=1, exec_price=25464, unfilled=0)])
        ls.responses["CIDBQ01500"] = resp(block2=[pos_row(avg=25464, now=25470, pnl=60)])
        ls.responses["CIDBQ03000"] = resp(block2=[bal_row(asset=50060, pnl=60)])

    script = {1: "STRANGER", 2: "/status", 3: "/buy HSIZ26 1", 4: "/yes", 5: filled}
    holder = {}

    def make_tg(token):
        holder["tg"] = ScriptedTg(clock, script)
        return holder["tg"]

    code = app.main(["run", "--env", str(env)], make_api=lambda: LsApi(ls), make_tg=make_tg, clock=clock,
                    log_dir=tmp_path / "logs", data_dir=tmp_path / "data", max_ticks=8)
    log = (tmp_path / "logs" / "bot_20261123.log").read_text(encoding="utf-8")
    return code, holder["tg"], ls, log


def test_full_flow_paper_orders(tmp_path):
    code, tg, ls, log = run_scenario(tmp_path, dry_run=False)
    texts = tg.texts()
    assert code == 0
    assert all(chat == 555 for chat, _ in tg.sent)                       # 남에게는 아무것도 안 보냄
    assert texts[0].startswith("🤖 [모의] 봇 시작")
    assert texts[1].startswith("📊 계좌 상태") and "보유 포지션 없음" in texts[1]
    assert texts[2].startswith("📝 주문 확인") and "지정가 25,464" in texts[2]
    assert texts[3].startswith("✅ 주문 접수  주문번호 0000123")
    assert "🎯 체결  HSIZ26 매수 1계약 @25,464" in texts
    report = next(t for t in texts if t.startswith("⏰ 정기 보고 10:00"))
    assert "평가자산 $50,060.00 · 오늘 +0.12% · 포지션 1개" in report
    assert texts[-1].startswith("🛑 [모의] 봇 종료")
    assert len([n for n, _ in ls.calls if n == "CIDBT00100"]) == 1
    # 로그: 핵심 사건이 순서대로, 비밀값 없음
    kinds = [line.split()[2] for line in log.splitlines()]
    for k in ["LOGIN", "TELEGRAM", "START", "BAL", "CMD", "ORDER", "FILL", "STOP"]:
        assert k in kinds, k
    assert kinds.index("ORDER") < kinds.index("FILL") < kinds.index("STOP")
    assert "CMD     거부 (등록 안 된 채팅)" in log
    assert "ORDER   BUY HSIZ26 1 @25464 LIMIT -> accepted no=0000123" in log
    for secret in ("paperkey", "papersecret", "SECRETTOKEN", "555"):
        assert secret not in log


def test_full_flow_dry_run_sends_nothing(tmp_path):
    code, tg, ls, log = run_scenario(tmp_path, dry_run=True)
    assert code == 0
    assert not [n for n, _ in ls.calls if n == "CIDBT00100"]
    assert any(t.startswith("🧪 [DRY_RUN]") for t in tg.texts())
    assert "ORDER   BUY HSIZ26 1 @25464 LIMIT -> DRY_RUN" in log and "START   mode=DRY_RUN" in log


def test_missing_keys_stops_before_login(tmp_path):
    (tmp_path / ".env").write_text("", encoding="utf-8")
    called = []
    code = app.main(["--env", str(tmp_path / ".env")], make_api=lambda: called.append(1),
                    log_dir=tmp_path / "logs")
    log = next((tmp_path / "logs").glob("*.log")).read_text(encoding="utf-8")
    assert code == 2 and not called
    assert "APPKEY_FUTURE_FAKE" in log and "TELEGRAM_BOT_TOKEN" in log


def test_wrong_bot_token_refused(tmp_path):
    env = tmp_path / ".env"
    env.write_text(ENV, encoding="utf-8")
    clock = Clock(datetime(2026, 11, 23, 9, 0))
    code = app.main(["--env", str(env)], make_api=lambda: LsApi(FakeLS()),
                    make_tg=lambda t: FakeTg(clock, username="SomeOtherBot"), clock=clock, log_dir=tmp_path / "logs")
    assert code == 1
    assert "@SomeOtherBot 봇의 것입니다" in next((tmp_path / "logs").glob("*.log")).read_text(encoding="utf-8")


def test_check_mode_queries_and_sends_test_message_without_orders(tmp_path):
    env = tmp_path / ".env"
    env.write_text(ENV + "DRY_RUN=false\n", encoding="utf-8")
    clock = Clock(datetime(2026, 11, 23, 9, 0))
    ls = FakeLS(CIDBQ03000=resp(block2=[bal_row()]), CIDBQ01500=resp(block2=[]))
    tg = FakeTg(clock)
    code = app.main(["check", "--env", str(env)], make_api=lambda: LsApi(ls), make_tg=lambda t: tg,
                    clock=clock, log_dir=tmp_path / "logs")
    assert code == 0 and tg.texts()[0].startswith("✅ 연결 확인 [모의]")
    assert not [n for n, _ in ls.calls if n == "CIDBT00100"]
