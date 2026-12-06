"""SQLite 저장소 (표준 라이브러리만).

- 시각은 모두 UTC ISO 문자열 'YYYY-MM-DDTHH:MM:SSZ' 로 저장한다. 화면 변환은 to_kst().
- 같은 링크(link_key) 또는 같은 제목(title_key)은 한 번만 저장된다 (UNIQUE 제약 + INSERT OR IGNORE).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    id TEXT PRIMARY KEY,            -- 고유번호: 정규화 링크의 sha1 앞 16자리
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    link_key TEXT NOT NULL UNIQUE,
    title_key TEXT NOT NULL UNIQUE,
    published_utc TEXT NOT NULL,
    source TEXT NOT NULL,           -- 언론사/작성자
    feed TEXT NOT NULL,             -- 수집 경로 (Google News, 연합뉴스 ...)
    summary TEXT NOT NULL DEFAULT '',
    fetched_utc TEXT NOT NULL,
    time_guessed INTEGER NOT NULL DEFAULT 0   -- 발행시각이 없어 수집시각으로 대신한 경우 1
);
CREATE INDEX IF NOT EXISTS news_pub ON news(published_utc DESC);
CREATE TABLE IF NOT EXISTS scores (
    news_id TEXT PRIMARY KEY REFERENCES news(id) ON DELETE CASCADE,
    method TEXT NOT NULL,           -- keyword / claude
    scored_utc TEXT NOT NULL,
    sentiment INTEGER NOT NULL,     -- 기사 전체 감성 -100..100
    price_move INTEGER NOT NULL,    -- 가격 변동을 설명하는 기사 1
    instruments TEXT NOT NULL,      -- {"OIL": 40, ...} 종목별 방향 점수
    reason TEXT NOT NULL DEFAULT ''
);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def to_kst(s: str) -> str:
    return parse_iso(s).astimezone(KST).strftime("%Y-%m-%d %H:%M KST")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def add(self, items: list[dict]) -> int:
        """새로 들어간 개수. 같은 링크·같은 제목은 무시."""
        before = self.db.total_changes
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO news (id,title,link,link_key,title_key,published_utc,source,feed,summary,"
                "fetched_utc,time_guessed) VALUES (:id,:title,:link,:link_key,:title_key,:published_utc,:source,"
                ":feed,:summary,:fetched_utc,:time_guessed)", items)
        return self.db.total_changes - before

    def latest(self, limit: int = 50, since_utc: str | None = None, until_utc: str | None = None) -> list[dict]:
        """최신순. since 이상, until 미만."""
        q = ("SELECT n.*, s.method, s.sentiment, s.price_move, s.instruments, s.reason "
             "FROM news n LEFT JOIN scores s ON s.news_id = n.id WHERE 1=1")
        args: list = []
        if since_utc:
            q += " AND n.published_utc >= ?"
            args.append(since_utc)
        if until_utc:
            q += " AND n.published_utc < ?"
            args.append(until_utc)
        q += " ORDER BY n.published_utc DESC, n.fetched_utc DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in self.db.execute(q, args):
            d = dict(r)
            d["instruments"] = json.loads(d["instruments"]) if d.get("instruments") else None
            out.append(d)
        return out

    def unscored(self, since_utc: str, limit: int, method: str | None = None) -> list[dict]:
        """점수가 없거나(또는 method가 다른) 기사."""
        q = ("SELECT n.* FROM news n LEFT JOIN scores s ON s.news_id = n.id WHERE n.published_utc >= ? "
             "AND (s.news_id IS NULL" + (" OR s.method != ?" if method else "") + ") "
             "ORDER BY n.published_utc DESC LIMIT ?")
        args = [since_utc] + ([method] if method else []) + [limit]
        return [dict(r) for r in self.db.execute(q, args)]

    def save_scores(self, rows: list[dict]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO scores (news_id,method,scored_utc,sentiment,price_move,instruments,reason) "
                "VALUES (:news_id,:method,:scored_utc,:sentiment,:price_move,:instruments,:reason)",
                [{**r, "instruments": json.dumps(r["instruments"], ensure_ascii=False)} for r in rows])

    def clear_scores(self, method: str, since_utc: str) -> int:
        """since 이후 기사 중 method 점수를 지운다 (종목을 추가한 뒤 다시 매길 때)."""
        with self.db:
            cur = self.db.execute("DELETE FROM scores WHERE method = ? AND news_id IN "
                                  "(SELECT id FROM news WHERE published_utc >= ?)", (method, since_utc))
        return cur.rowcount

    def prune(self, keep_days: int) -> int:
        cut = iso(utc_now() - timedelta(days=keep_days))
        with self.db:
            cur = self.db.execute("DELETE FROM news WHERE published_utc < ?", (cut,))
        return cur.rowcount

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM news").fetchone()[0]
