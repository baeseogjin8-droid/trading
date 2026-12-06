import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import newsletter as nl  # noqa: E402
from dotenv_lite import read_env  # noqa: E402
from store import KST, iso  # noqa: E402

START = datetime(2026, 11, 30, tzinfo=KST)
END = START + timedelta(days=7)


def it(i, title, inst, sentiment, move=0, hours=10):
    t = iso(START + timedelta(hours=hours))
    return {"id": f"id{i}", "title": title, "link": f"https://ex.com/{i}", "source": "S", "summary": "",
            "published_utc": t, "instruments": inst, "sentiment": sentiment, "price_move": move,
            "reason": f"근거{i}", "method": "keyword"}


ITEMS = [it(1, "Oil surges 5% on supply fears", {"OIL": 70}, 60, 1, 140),
         it(2, "Oil surges 5% as supply fears grow", {"OIL": 65}, 55, 1, 141),
         it(3, "Gold slips 1% <script>", {"GOLD": -40}, -40, 1, 100),
         it(4, "Quiet day for corn", {"CORN": 0}, 0, 0, 20)]


def test_week_range_monday_kst():
    ref = datetime(2026, 12, 7, 8, 0, tzinfo=KST)              # 월요일 아침
    assert nl.week_range(ref) == (datetime(2026, 11, 30, tzinfo=KST), datetime(2026, 12, 7, tzinfo=KST))
    assert nl.week_range(datetime(2026, 12, 6, 23, 0, tzinfo=KST), previous=False)[0] == datetime(2026, 11, 30, tzinfo=KST)


def test_build_sections():
    d = nl.build(ITEMS, START, END)
    assert (d["start"], d["end"], d["count"]) == ("2026-11-30", "2026-12-06", 4)
    rows = {r["code"]: r for r in d["rows"]}
    assert rows["OIL"]["score"] > 0 and rows["OIL"]["key_factor"].startswith("Oil surges")
    assert [n["title"] for n in d["moves"]][0].startswith("Oil surges")
    assert all(n["price_move"] for n in d["moves"])
    pop = [n["title"] for n in d["popular"]]
    assert sum(t.startswith("Oil surges") for t in pop) == 1      # 같은 이야기는 하나만
    assert d["popular"][0]["coverage"] == 2


def test_html_escapes_and_text_version():
    d = nl.build(ITEMS, START, END)
    h = nl.render_html(d)
    assert "<script>" not in h and "&lt;script&gt;" in h
    assert "2026-11-30 ~ 2026-12-06" in h and "KST" in h
    t = nl.render_text(d)
    assert "[이번 주 종목별 판단]" in t and "https://ex.com/1" in t


def test_smtp_config_requires_values_and_defaults_from():
    with pytest.raises(nl.NewsletterError, match="NEWSLETTER_SMTP_USER"):
        nl.smtp_config({})
    cfg = nl.smtp_config({"NEWSLETTER_SMTP_USER": "myid", "NEWSLETTER_SMTP_PASSWORD": "pw",
                          "NEWSLETTER_TO": "a@x.com, b@y.com"})
    assert cfg["from"] == "myid@naver.com" and cfg["to"] == ["a@x.com", "b@y.com"]
    assert (cfg["host"], cfg["port"]) == ("smtp.naver.com", 465)


class FakeSMTP:
    def __init__(self):
        self.logged, self.sent, self.quit_called = None, [], False

    def login(self, u, p):
        self.logged = (u, p)

    def send_message(self, m):
        self.sent.append(m)

    def quit(self):
        self.quit_called = True


def test_send_builds_multipart_message():
    cfg = nl.smtp_config({"NEWSLETTER_SMTP_USER": "myid", "NEWSLETTER_SMTP_PASSWORD": "pw", "NEWSLETTER_TO": "a@x.com"})
    msg = nl.make_message(nl.build(ITEMS, START, END), cfg)
    fake = FakeSMTP()
    nl.send(msg, cfg, smtp_factory=lambda c: fake)
    m = fake.sent[0]
    assert fake.logged == ("myid", "pw") and fake.quit_called
    assert m["To"] == "a@x.com" and "myid@naver.com" in m["From"]
    assert m["Subject"] == "[해외선물 주간 뉴스레터] 2026-11-30 ~ 2026-12-06"
    assert {p.get_content_type() for p in m.iter_parts()} == {"text/plain", "text/html"}


def test_sent_log(tmp_path):
    p = tmp_path / "sent.json"
    assert not nl.already_sent(p, "2026-11-30")
    nl.mark_sent(p, "2026-11-30", datetime(2026, 12, 7))
    assert nl.already_sent(p, "2026-11-30") and not nl.already_sent(p, "2026-12-07")


def test_read_env(tmp_path):
    p = tmp_path / ".env"
    p.write_bytes("﻿# c\nA=1\nB = 'two'\nexport C=\"3\"\nbad line\n".encode("utf-8"))
    assert read_env(p) == {"A": "1", "B": "two", "C": "3"}
