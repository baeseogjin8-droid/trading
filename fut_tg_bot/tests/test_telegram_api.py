from datetime import datetime

import pytest
import requests

import botlog
from telegram_api import TelegramApi


class FakeResp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def post(self, url, json, timeout):
        self.calls.append((url, json))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return FakeResp(a)


def upd(uid, text, chat=555, date=100):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text, "date": date}}


@pytest.fixture
def logfile(tmp_path):
    botlog.setup_logging(tmp_path, secrets=["TOKEN123"], console=False)
    yield lambda: next(tmp_path.glob("bot_*.log")).read_text(encoding="utf-8")
    log = botlog.logging.getLogger(botlog.LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()


def test_skip_old_sets_offset():
    s = FakeSession({"ok": True, "result": [upd(41, "/yes")]})
    t = TelegramApi("TOKEN123", s)
    assert t.skip_old() == 42
    assert s.calls[0][1]["offset"] == -1


def test_get_updates_parses_and_advances_offset():
    s = FakeSession({"ok": True, "result": [upd(1, "/status"), {"update_id": 2, "edited_message": {}},
                                            upd(3, "/buy HSIZ26 1", chat=-100)]})
    t = TelegramApi("TOKEN123", s)
    msgs = t.get_updates()
    assert [(m.chat_id, m.text) for m in msgs] == [(555, "/status"), (-100, "/buy HSIZ26 1")]
    assert t.offset == 4


def test_send_ok_and_long_text_trimmed():
    s = FakeSession({"ok": True, "result": {}})
    assert TelegramApi("TOKEN123", s).send(555, "x" * 5000)
    assert len(s.calls[0][1]["text"]) <= 4000


def test_network_error_logged_without_token(logfile):
    s = FakeSession(requests.ConnectionError("https://api.telegram.org/botTOKEN123/sendMessage"))
    t = TelegramApi("TOKEN123", s)
    assert t.send(555, "hi") is False
    text = logfile()
    assert "ERROR   TELEGRAM sendMessage 실패 (ConnectionError)" in text and "TOKEN123" not in text


def test_api_error_returns_empty():
    s = FakeSession({"ok": False, "error_code": 401, "description": "Unauthorized"})
    assert TelegramApi("bad", s).get_updates() == []


def test_get_me_username():
    s = FakeSession({"ok": True, "result": {"username": "Ehrhart_bot"}})
    assert TelegramApi("TOKEN123", s).get_me() == "Ehrhart_bot"
