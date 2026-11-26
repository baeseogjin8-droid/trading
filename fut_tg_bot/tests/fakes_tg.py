"""테스트용 가짜 텔레그램 + 시계."""
from __future__ import annotations

from datetime import datetime, timedelta

from telegram_api import Message


class Clock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class FakeTg:
    """inbox: tick마다 꺼낼 메시지 묶음 목록. sent: 보낸 (chat_id, text)."""

    def __init__(self, clock: Clock, chat_id: int = 555, username: str = "Ehrhart_bot"):
        self.clock, self.chat_id, self.username = clock, chat_id, username
        self.inbox: list[list[str]] = []
        self.sent: list[tuple[int, str]] = []
        self.skipped = False

    def say(self, *texts: str):
        self.inbox.append(list(texts))

    def get_me(self):
        return self.username

    def skip_old(self):
        self.skipped = True
        return 0

    def get_updates(self, timeout=5):
        batch = self.inbox.pop(0) if self.inbox else []
        ts = int(self.clock().timestamp())
        return [Message(self.chat_id, t, ts) for t in batch]

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))
        return True

    def texts(self):
        return [t for _, t in self.sent]
