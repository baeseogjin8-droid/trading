from datetime import datetime

import pytest

from commands import HELP, Dispatcher
from ls_api import BUY, SELL, ApiError
from telegram_api import Message

NOW = datetime(2026, 11, 23, 14, 0, 0)
T = int(NOW.timestamp())


class FakeDesk:
    def __init__(self):
        self.calls = []

    def prepare(self, side, symbol, qty, now):
        self.calls.append(("prepare", side, symbol, qty))
        return "prepared"

    def confirm(self, now):
        self.calls.append(("confirm",))
        return "confirmed"

    def cancel(self):
        self.calls.append(("cancel",))
        return "cancelled"


@pytest.fixture
def d():
    errors = []
    disp = Dispatcher(555, FakeDesk(), lambda now: "STATUS", on_api_error=errors.append)
    disp.errors = errors
    return disp


def m(text, chat=555, date=T):
    return Message(chat, text, date)


def test_unknown_chat_ignored(d):
    assert d.handle(m("/buy HSIZ26 1", chat=999), NOW) is None
    assert d.desk.calls == []


def test_old_message_ignored(d):
    assert d.handle(m("/yes", date=T - 61), NOW) is None
    assert d.desk.calls == []


@pytest.mark.parametrize("text,call", [
    ("/buy hsiz26 1", ("prepare", BUY, "HSIZ26", 1)),
    ("/sell HSIZ26 1", ("prepare", SELL, "HSIZ26", 1)),
    ("/yes", ("confirm",)), ("/no", ("cancel",)),
    ("/YES@Ehrhart_bot", ("confirm",)),
])
def test_commands_routed(d, text, call):
    d.handle(m(text), NOW)
    assert d.desk.calls == [call]


def test_status_and_help(d):
    assert d.handle(m("/status"), NOW) == "STATUS"
    assert d.handle(m("/help"), NOW) == HELP


@pytest.mark.parametrize("text", ["/buy HSIZ26", "/buy HSIZ26 one", "/sell", "/buy HSIZ26 1 2"])
def test_bad_format_shows_usage(d, text):
    assert d.handle(m(text), NOW).startswith("❓ 형식:")
    assert d.desk.calls == []


def test_other_bot_mention_ignored(d):
    assert d.handle(m("/yes@OtherBot"), NOW) is None


def test_unknown_and_plain_text(d):
    assert "모르는 명령" in d.handle(m("/foo"), NOW)
    assert "/help" in d.handle(m("hello"), NOW)


def test_api_error_turns_into_friendly_reply(d):
    def boom(now):
        raise ApiError("CIDBQ03000 잔고", "HTTP 500")
    d.status_text = boom
    reply = d.handle(m("/status"), NOW)
    assert reply.startswith("⚠️ CIDBQ03000 잔고 실패 (HTTP 500)") and "계속 실행 중" in reply
    assert len(d.errors) == 1
