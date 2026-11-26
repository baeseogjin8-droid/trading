"""봇 루프 (한 줄로만 돈다 — 스레드 없음).

tick 한 번 = 텔레그램 메시지 확인(최대 5초 대기) → 명령 처리 → (미체결 있으면 15초마다) 체결 확인
           → (손절·익절 규칙 있으면 15초마다) 현재가 확인·자동 청산 → (매 정시) 정기 보고.
LS 조회가 3회 연속 실패하면 🚨 알림 1번, 다시 성공하면 ✅ 복구 알림.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from botlog import event
from commands import Dispatcher
from config import Settings
from exits import ExitWatcher
from ls_api import ApiError, LsApi
from orders import OrderDesk
from status import BotInfo, DayStart, bal_log_line, format_report, format_status
from telegram_api import TelegramApi

ALERT_STREAK = 3


def next_slot(now: datetime, minutes: int) -> datetime:
    """자정부터 minutes 간격의 다음 시각 (60 → 다음 정시)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    passed = int((now - midnight).total_seconds() // 60)
    return midnight + timedelta(minutes=(passed // minutes + 1) * minutes)


class Bot:
    def __init__(self, s: Settings, api: LsApi, tg: TelegramApi, clock=datetime.now, poll_seconds: int = 5):
        self.s, self.api, self.tg, self.clock, self.poll = s, api, tg, clock, poll_seconds
        now = clock()
        self.info = BotInfo(started_at=now, dry_run=s.dry_run)
        self.desk = OrderDesk(api, s.max_qty, s.ticks, s.confirm_seconds, s.dry_run)
        self.day = DayStart(s.data_dir / "day_start.json")
        self.exits = ExitWatcher(api, self.desk, s.data_dir / "exits.json", retry_seconds=s.exit_retry_seconds)
        self.dispatcher = Dispatcher(s.tg_chat_id, self.desk, self.status_text, self.api_failed,
                                     s.tg_username, max_age_seconds=s.confirm_seconds, exits=self.exits)
        self.next_exit = now
        self.fail_streak = 0
        self.today = now.date()
        self.next_report = next_slot(now, s.report_minutes)
        self.next_fill = now

    # ------------------------------------------------------------ 보조
    def notify(self, text: str) -> None:
        self.tg.send(self.s.tg_chat_id, text)

    def api_ok(self, now: datetime) -> None:
        if self.fail_streak >= ALERT_STREAK:
            event("ERROR", "복구: LS 조회 다시 정상")
            self.notify(f"✅ 복구 {now:%H:%M}  LS 조회가 다시 정상입니다.")
        self.fail_streak = 0
        self.info.last_ok = now

    def api_failed(self, e: ApiError) -> None:
        self.fail_streak += 1
        self.info.errors_today += 1
        if self.fail_streak == ALERT_STREAK:
            self.notify(f"🚨 에러 {self.clock():%H:%M}  {e.what} 실패 ({e.detail}) {ALERT_STREAK}회 연속.\n"
                        f"계속 재시도합니다. 봇은 실행 중입니다.")

    def _snapshot(self, now: datetime):
        bal = self.api.balance()
        pos = self.api.positions()
        base, base_time = self.day.base(bal.asset, now)
        self.api_ok(now)
        return bal, pos, base, base_time

    def status_text(self, now: datetime) -> str:
        bal, pos, base, base_time = self._snapshot(now)
        self.info.open_orders = self.desk.open_orders
        return format_status(bal, pos, base, base_time, self.info, now) + "\n" + self.exits.summary(pos)

    def _balance_log(self, now: datetime, send_report: bool) -> None:
        try:
            bal, pos, base, _ = self._snapshot(now)
        except ApiError as e:
            event("ERROR", str(e))
            self.api_failed(e)
            return
        event("BAL", bal_log_line(bal, pos, base))
        if send_report:
            self.notify(format_report(bal, pos, base, self.info, now))

    # ------------------------------------------------------------ 수명
    def start(self) -> None:
        now = self.clock()
        mode = "DRY_RUN" if self.s.dry_run else "PAPER_ORDER"
        event("START", f"mode={mode}")
        self.tg.skip_old()                    # 켜기 전에 쌓인 메시지(예전 /yes 등)는 처리하지 않음
        self.notify(f"🤖 [모의] 봇 시작 {now:%H:%M}\n"
                    f"모드: {'DRY_RUN (주문 실제 전송 안 함)' if self.s.dry_run else '⚠ 모의주문 전송 ON'}\n"
                    f"명령: /status /buy /sell /exit /help")
        self._balance_log(now, send_report=False)
        if self.exits.rules:
            try:
                self.notify(self.exits.summary(self.api.positions()))
            except ApiError as e:
                event("ERROR", str(e))
                self.api_failed(e)

    def tick(self) -> None:
        msgs = self.tg.get_updates(self.poll)
        now = self.clock()
        if now.date() != self.today:
            self.today, self.info.errors_today = now.date(), 0
        for m in msgs:
            reply = self.dispatcher.handle(m, now)
            if reply:
                self.notify(reply)
        if self.desk.tracked and now >= self.next_fill:
            self.next_fill = now + timedelta(seconds=self.s.fill_check_seconds)
            try:
                fills = self.desk.check_fills(now)
                self.api_ok(now)
            except ApiError as e:
                event("ERROR", str(e))
                self.api_failed(e)
                fills = []
            for text in fills:
                self.notify(text)
        if self.exits.rules and now >= self.next_exit:
            self.next_exit = now + timedelta(seconds=self.s.exit_check_seconds)
            try:
                hits = self.exits.check(now)
                self.api_ok(now)
            except ApiError as e:
                event("ERROR", str(e))
                self.api_failed(e)
                hits = []
            for text in hits:
                self.notify(text)
            if self.desk.tracked:
                self.next_fill = min(self.next_fill, now + timedelta(seconds=self.s.fill_check_seconds))
        if now >= self.next_report:
            self.next_report = next_slot(now, self.s.report_minutes)
            self._balance_log(now, send_report=True)

    def stop(self, reason: str) -> None:
        event("STOP", reason)
        self.notify(f"🛑 [모의] 봇 종료 {self.clock():%H:%M} ({reason})")

    def run(self, max_ticks: int | None = None) -> None:
        self.start()
        n = 0
        try:
            while max_ticks is None or n < max_ticks:
                self.tick()
                n += 1
        except KeyboardInterrupt:
            self.stop("Ctrl+C")
            return
        self.stop("종료")
