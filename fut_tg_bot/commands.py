"""텔레그램 명령 해석: /status /buy /sell /yes /no /exit /help

- 등록된 TELEGRAM_CHAT_ID 에서 온 메시지만 처리. 다른 채팅은 답하지 않고 로그만 남긴다.
- max_age_seconds(60초)보다 오래된 메시지는 무시 (재시작·네트워크 지연으로 예전 /yes 실행 방지).
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable

from botlog import event
from ls_api import BUY, SELL, ApiError
from orders import OrderDesk
from telegram_api import Message

HELP = ("🤖 명령어 [해외선물 모의투자]\n"
        "/status — 계좌·자동화 상태\n"
        "/buy 종목코드 수량 — 지정가 매수 (예: /buy HSIZ26 1)\n"
        "/sell 종목코드 수량 — 지정가 매도 (보유 시 청산, 없으면 신규 매도)\n"
        "/yes — 확인 대기 주문 전송 · /no — 취소\n"
        "/exit 종목코드 손절% 익절% — 자동 청산 (예: /exit HMHZ26 5 10)\n"
        "/exit — 설정 보기 · /exit 종목코드 off — 해제\n"
        "※ 최대 1계약. 수동 주문은 /yes 확인 후에만 나가고,\n"
        "  손절·익절에 닿으면 확인 없이 보유 전량을 청산합니다.")

EXIT_USAGE = "❓ 형식: /exit 종목코드 손절% 익절%   예) /exit HMHZ26 5 10\n해제: /exit 종목코드 off · 보기: /exit"


def _pct(v: str) -> float | None:
    try:
        x = float(v.rstrip("%"))
    except ValueError:
        return None
    return x / 100 if 0 < x < 100 else None


class Dispatcher:
    def __init__(self, chat_id: int, desk: OrderDesk, status_text: Callable[[datetime], str],
                 on_api_error: Callable[[ApiError], None] = lambda e: None,
                 bot_username: str = "Ehrhart_bot", max_age_seconds: int = 60, exits=None):
        self.chat_id, self.desk, self.status_text, self.exits = chat_id, desk, status_text, exits
        self.on_api_error, self.bot_username, self.max_age = on_api_error, bot_username.lower(), max_age_seconds

    def handle(self, msg: Message, now: datetime) -> str | None:
        if msg.chat_id != self.chat_id:
            event("CMD", "거부 (등록 안 된 채팅)")
            return None
        if msg.date and now.timestamp() - msg.date > self.max_age:
            event("CMD", f"무시 (오래된 메시지) {msg.text[:40]}")
            return None
        text = msg.text.strip()
        if not text.startswith("/"):
            return "명령은 / 로 시작합니다. /help 를 보내보세요."
        parts = text.split()
        cmd = parts[0].lower()
        if "@" in cmd:                       # 그룹방에서는 /status@Ehrhart_bot 형태로 온다
            cmd, _, target = cmd.partition("@")
            if target and target != self.bot_username:
                return None
        event("CMD", " ".join([cmd] + parts[1:])[:60])
        try:
            if cmd == "/status":
                return self.status_text(now)
            if cmd in ("/buy", "/sell"):
                if len(parts) != 3 or not parts[2].isdigit():
                    return f"❓ 형식: {cmd} 종목코드 수량   예) {cmd} HSIZ26 1"
                side = BUY if cmd == "/buy" else SELL
                return self.desk.prepare(side, parts[1].upper(), int(parts[2]), now)
            if cmd == "/yes":
                return self.desk.confirm(now)
            if cmd == "/no":
                return self.desk.cancel()
            if cmd == "/exit" and self.exits is not None:
                return self._exit(parts[1:])
            if cmd in ("/help", "/start"):
                return HELP
            return "모르는 명령입니다. /help 를 보내보세요."
        except ApiError as e:
            event("ERROR", str(e))
            self.on_api_error(e)
            return f"⚠️ {e.what} 실패 ({e.detail})\n잠시 후 다시 시도하세요. 봇은 계속 실행 중입니다."

    def _exit(self, args: list[str]) -> str:
        if not args:
            return self.exits.summary(self.exits.api.positions())
        if len(args) == 2 and args[1].lower() == "off":
            return self.exits.remove(args[0].upper())
        if len(args) != 3:
            return EXIT_USAGE
        stop, take = _pct(args[1]), _pct(args[2])
        if stop is None or take is None:
            return "❓ 손절%·익절%는 0보다 크고 100보다 작은 숫자여야 합니다.\n" + EXIT_USAGE
        return self.exits.set(args[0].upper(), stop, take)
