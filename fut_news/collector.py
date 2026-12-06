"""공개 RSS/Atom 뉴스 수집 (표준 라이브러리만, 가볍게).

- 출처: sources.json (Google News 검색 RSS, Yahoo Finance, Investing.com, 연합뉴스).
- 요청: 피드당 1회, 타임아웃 15초, 최대 3MB, gzip 허용, 동시 4개.
- 안전: 받은 XML에 DOCTYPE/ENTITY 선언이 있으면 버린다 (엔티티 확장 공격 방지).
- 정규화:
  고유번호 = 정규화 링크 sha1 앞 16자리
  링크 = utm_* 등 추적 파라미터, #fragment 제거
  제목 키 = 끝의 ' - 언론사' 제거, 소문자, 글자·숫자만 → 같은 제목 중복 제거
  발행시각 = UTC. 시간대 표기가 없으면 UTC로 간주 (Investing.com). 없으면 수집시각 + time_guessed=1
  짧은 설명 = HTML 제거 후 200자. 제목과 같은 내용이면 비움 (Google News)
"""
from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from store import iso, utc_now

UA = "Mozilla/5.0 (compatible; fut-news-collector/1.0)"
MAX_BYTES = 3 * 1024 * 1024
SUMMARY_LEN = 200
DROP_PARAMS = re.compile(r"^(utm_.*|oc|\.tsrc|ncid|cmpid|fbclid|gclid|ref|src)$", re.I)
ATOM = "{http://www.w3.org/2005/Atom}"


class FeedError(Exception):
    pass


# ------------------------------------------------------------ 정규화 (순수 함수)
def norm_link(url: str) -> str:
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not DROP_PARAMS.match(k)]
    return urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), p.path.rstrip("/") or "/", urlencode(q), ""))


def item_id(link_key: str) -> str:
    return hashlib.sha1(link_key.encode("utf-8")).hexdigest()[:16]


def strip_publisher(title: str, publisher: str) -> str:
    if publisher and title.endswith(" - " + publisher):
        return title[: -len(publisher) - 3].rstrip()
    return title


def title_key(title: str) -> str:
    t = re.sub(r"\s+-\s+[^-]{1,40}$", "", title)   # ' - 언론사' 꼬리
    return re.sub(r"[^0-9a-z가-힣]", "", t.casefold())


def clean_text(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(html.unescape(s)).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def short(s: str, n: int = SUMMARY_LEN) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        dt = parsedate_to_datetime(s)                       # RFC 822 (RSS)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(s.replace("Z", "+0000"), fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)                # 시간대 표기 없음 → UTC로 간주
    return dt.astimezone(timezone.utc)


# ------------------------------------------------------------ 파싱
def _t(el, tag: str) -> str:
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_feed(data: bytes, feed_name: str, now: datetime | None = None) -> list[dict]:
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise FeedError("DOCTYPE/ENTITY 선언이 있는 XML은 처리하지 않음")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise FeedError(f"XML 오류: {e}") from None
    now = now or utc_now()
    out = []
    entries = root.findall(".//item") or root.findall(f".//{ATOM}entry")
    for el in entries:
        atom = el.tag.startswith(ATOM)
        if atom:
            title = _t(el, f"{ATOM}title")
            ln = el.find(f"{ATOM}link[@rel='alternate']")
            if ln is None:
                ln = el.find(f"{ATOM}link")
            link = (ln.get("href") if ln is not None else "") or ""
            when = _t(el, f"{ATOM}published") or _t(el, f"{ATOM}updated")
            desc = _t(el, f"{ATOM}summary") or _t(el, f"{ATOM}content")
            author = _t(el, f"{ATOM}author/{ATOM}name")
        else:
            title, link = _t(el, "title"), _t(el, "link")
            when = _t(el, "pubDate") or _t(el, "{http://purl.org/dc/elements/1.1/}date")
            desc = _t(el, "description")
            author = _t(el, "source") or _t(el, "author") or _t(el, "{http://purl.org/dc/elements/1.1/}creator")
        title = clean_text(title)
        if not title or not link.startswith(("http://", "https://")):
            continue
        publisher = clean_text(_t(el, "source")) if not atom else ""
        title = strip_publisher(title, publisher)
        summary = clean_text(desc)
        if summary and (title_key(summary).startswith(title_key(title)[:30]) or len(summary) < 8):
            summary = ""                                     # Google News: 설명 = 제목 + 언론사
        if feed_name == "연합뉴스":
            summary = re.sub(r"^\([^)]{1,20}=연합뉴스\)\s*\S+\s+(?:기자|특파원)\s*=\s*", "", summary)
        dt = parse_time(when)
        source = publisher or (f"{feed_name} · {author}" if author and author not in feed_name else feed_name)
        lk = norm_link(link)
        out.append({
            "id": item_id(lk), "title": title, "link": link.strip(), "link_key": lk, "title_key": title_key(title),
            "published_utc": iso(dt or now), "time_guessed": 0 if dt else 1, "source": source[:80],
            "feed": feed_name, "summary": short(summary), "fetched_utc": iso(now),
        })
    return out


# ------------------------------------------------------------ 받기
def fetch(url: str, timeout: float = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip",
                                               "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise FeedError("3MB 초과")
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
    return data


def load_sources(path: Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def collect(sources: list[dict], fetcher=fetch, workers: int = 4) -> tuple[list[dict], list[str]]:
    """(기사 목록, 실패 메시지). 한 피드가 실패해도 나머지는 계속."""
    now = utc_now()

    def one(src):
        try:
            return parse_feed(fetcher(src["url"]), src["name"], now), None
        except Exception as e:                               # 네트워크·파싱 실패는 기록만
            return [], f"{src['name']} ({src.get('lang', '')}): {type(e).__name__}: {str(e)[:120]}"

    items, errors = [], []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for got, err in ex.map(one, sources):
            items += got
            if err:
                errors.append(err)
    # 같은 실행 안에서도 링크·제목 중복 제거 (최신 것 우선)
    items.sort(key=lambda x: x["published_utc"], reverse=True)
    seen_l, seen_t, uniq = set(), set(), []
    for it in items:
        if it["link_key"] in seen_l or it["title_key"] in seen_t:
            continue
        seen_l.add(it["link_key"])
        seen_t.add(it["title_key"])
        uniq.append(it)
    return uniq, errors
