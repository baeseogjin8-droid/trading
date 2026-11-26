"""로그: 날짜별 파일 logs/bot_YYYYMMDD.log, 핵심 사건만 한 줄씩, 7일만 보관.

형식: `2026-11-23 14:01:15 ORDER   BUY HSIZ26 1 @25466 LIMIT -> accepted no=0000123`
종류: START LOGIN BAL CMD ORDER FILL ERROR STOP
키·토큰·채팅ID는 '***'로 가린다.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path

LOGGER_NAME = "bot"
KEEP_DAYS = 7
FILE_RE = re.compile(r"^bot_(\d{8})\.log$")
FMT = "%(asctime)s %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"


def cleanup_old_logs(log_dir: Path, today: date, keep_days: int = KEEP_DAYS) -> list[Path]:
    """오늘 포함 최근 keep_days일 파일만 남기고 지운다. 지운 파일 목록을 돌려준다."""
    removed = []
    oldest_kept = today - timedelta(days=keep_days - 1)
    for p in Path(log_dir).glob("bot_*.log"):
        m = FILE_RE.match(p.name)
        if not m:
            continue
        try:
            d = datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        if d < oldest_kept:
            try:
                p.unlink()
                removed.append(p)
            except OSError:
                pass   # 다른 프로그램이 열고 있으면 다음 정리 때 다시 시도
    return removed


class MaskFilter(logging.Filter):
    def __init__(self, secrets):
        super().__init__()
        self.secrets = sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True)

    def filter(self, record):
        msg = record.getMessage()
        for s in self.secrets:
            msg = msg.replace(s, "***")
        record.msg, record.args = msg, None
        return True


class DailyFileHandler(logging.Handler):
    """날짜가 바뀌면 새 파일을 열고 오래된 파일을 정리한다. (Windows 파일 잠금 문제 없는 방식)"""

    def __init__(self, log_dir: Path, clock=datetime.now, keep_days: int = KEEP_DAYS):
        super().__init__()
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.clock, self.keep_days = clock, keep_days
        self._day, self._stream = None, None

    def _open_for(self, day: date):
        if self._stream:
            self._stream.close()
        self._day = day
        self._stream = open(self.log_dir / f"bot_{day:%Y%m%d}.log", "a", encoding="utf-8")
        cleanup_old_logs(self.log_dir, day, self.keep_days)

    def emit(self, record):
        try:
            day = self.clock().date()
            if day != self._day:
                self._open_for(day)
            self._stream.write(self.format(record) + "\n")
            self._stream.flush()
        except Exception:
            self.handleError(record)

    def close(self):
        if self._stream:
            self._stream.close()
            self._stream = None
        super().close()


def setup_logging(log_dir: Path, secrets=(), clock=datetime.now, console: bool = True) -> logging.Logger:
    log = logging.getLogger(LOGGER_NAME)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    for f in list(log.filters):
        log.removeFilter(f)
    log.setLevel(logging.INFO)
    log.propagate = False
    log.addFilter(MaskFilter(secrets))
    fmt = logging.Formatter(FMT, DATEFMT)
    fh = DailyFileHandler(log_dir, clock)
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if console:
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        log.addHandler(ch)
    cleanup_old_logs(Path(log_dir), clock().date())
    # 라이브러리 자체 로그는 경고 이상만 화면에 (파일에는 남기지 않아 로그를 심플하게 유지)
    logging.basicConfig(level=logging.WARNING, format=FMT, datefmt=DATEFMT)
    return log


def event(kind: str, text: str = "") -> None:
    """핵심 사건 한 줄 기록. kind는 8칸으로 맞춘다."""
    logging.getLogger(LOGGER_NAME).info(f"{kind:<7} {text}".rstrip())
