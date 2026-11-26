"""텔레그램 호출은 이 파일에서만 한다 (Bot API: getMe, getUpdates, sendMessage — requests 사용).

- 실패해도 예외를 밖으로 던지지 않는다 (봇은 계속 돈다). 오류 종류만 기록하고 토큰/URL은 기록하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

import requests

from botlog import event

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4000   # 텔레그램 메시지 한도 4096자


@dataclass
class Message:
    chat_id: int
    text: str
    date: int    # 유닉스 시각(초)


class TelegramApi:
    def __init__(self, token: str, session=None):
        self.token = token
        self.session = session or requests.Session()
        self.offset = 0
        self.fail_count = 0

    def _call(self, method: str, http_timeout: float, **params):
        try:
            r = self.session.post(API.format(token=self.token, method=method), json=params, timeout=http_timeout)
            data = r.json()
        except Exception as e:
            self._fail(method, type(e).__name__)
            return None
        if not data.get("ok"):
            self._fail(method, f"{data.get('error_code', '')} {data.get('description', '')}".strip())
            return None
        self.fail_count = 0
        return data.get("result")

    def _fail(self, method: str, why: str):
        self.fail_count += 1
        if self.fail_count in (1, 10) or self.fail_count % 100 == 0:   # 끊김이 길어도 로그가 넘치지 않게
            event("ERROR", f"TELEGRAM {method} 실패 ({why}) x{self.fail_count}")

    def get_me(self) -> str | None:
        """봇 username (예: 'Ehrhart_bot'). 실패하면 None."""
        res = self._call("getMe", 15)
        return res.get("username") if res else None

    def skip_old(self) -> int:
        """켜기 전에 쌓인 메시지는 처리하지 않고 건너뛴다 (예전 /yes 재실행 방지). 건너뛴 마지막 id."""
        res = self._call("getUpdates", 15, offset=-1, timeout=0)
        if res:
            self.offset = res[-1]["update_id"] + 1
        return self.offset

    def get_updates(self, timeout: int = 5) -> list[Message]:
        res = self._call("getUpdates", timeout + 10, offset=self.offset, timeout=timeout,
                         allowed_updates=["message"])
        out = []
        for u in res or []:
            self.offset = max(self.offset, u["update_id"] + 1)
            m = u.get("message") or {}
            if "text" in m and "chat" in m:
                out.append(Message(chat_id=int(m["chat"]["id"]), text=str(m["text"]), date=int(m.get("date", 0))))
        return out

    def send(self, chat_id: int, text: str) -> bool:
        if len(text) > MAX_LEN:
            text = text[:MAX_LEN - 20] + "\n…(생략)"
        return self._call("sendMessage", 15, chat_id=chat_id, text=text) is not None
