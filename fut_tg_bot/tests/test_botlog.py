from datetime import date, datetime

import pytest

import botlog
from botlog import cleanup_old_logs, event, setup_logging


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock(datetime(2026, 11, 23, 9, 0, 0))


@pytest.fixture(autouse=True)
def close_handlers():
    yield
    log = botlog.logging.getLogger(botlog.LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()


def touch(d, name):
    p = d / name
    p.write_text("x", encoding="utf-8")
    return p


def test_cleanup_keeps_last_7_days_only(tmp_path):
    keep = [touch(tmp_path, f"bot_202611{d}.log") for d in ("23", "20", "17")]   # 오늘, 3일전, 6일전
    gone = [touch(tmp_path, f"bot_202611{d}.log") for d in ("16", "01")]         # 7일전, 22일전
    other = touch(tmp_path, "notes.txt")
    removed = cleanup_old_logs(tmp_path, date(2026, 11, 23))
    assert sorted(removed) == sorted(gone)
    assert all(p.exists() for p in keep + [other])


def test_event_line_format_and_file_name(tmp_path, clock):
    setup_logging(tmp_path, clock=clock, console=False)
    event("START", "mode=DRY_RUN")
    text = (tmp_path / "bot_20261123.log").read_text(encoding="utf-8")
    assert text.endswith("START   mode=DRY_RUN\n")
    assert text[:4] == "2026"   # asctime은 실제 시각이지만 형식만 확인


def test_secrets_masked(tmp_path, clock):
    setup_logging(tmp_path, secrets=["123:abcSECRET", "555"], clock=clock, console=False)
    event("ERROR", "url=https://api.telegram.org/bot123:abcSECRET/getUpdates chat=555")
    text = (tmp_path / "bot_20261123.log").read_text(encoding="utf-8")
    assert "abcSECRET" not in text and "555" not in text and text.count("***") == 2


def test_new_file_after_midnight_and_old_file_removed(tmp_path, clock):
    touch(tmp_path, "bot_20261117.log")          # 11-24 기준 7일 전 → 자정 넘으면 삭제
    setup_logging(tmp_path, clock=clock, console=False)
    event("BAL", "day1")
    assert (tmp_path / "bot_20261117.log").exists()   # 11-23 기준 6일 전 → 아직 보관
    clock.t = datetime(2026, 11, 24, 0, 0, 5)
    event("BAL", "day2")
    assert "day2" in (tmp_path / "bot_20261124.log").read_text(encoding="utf-8")
    assert "day2" not in (tmp_path / "bot_20261123.log").read_text(encoding="utf-8")
    assert not (tmp_path / "bot_20261117.log").exists()
