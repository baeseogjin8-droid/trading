"""주간 뉴스레터: 한 주(한국시간 월요일 00:00 ~ 다음 월요일 00:00) 뉴스를 정리해 메일로 보낸다.

구성
1. 이번 주 종목별 판단 (Score, Action, confidence, reason, Key-factor) — 주간 기준(반감기 72시간)
2. 가격 변동을 설명한 주요 뉴스 10건 (|점수| × 보도량 순)
3. 많이 보도된 뉴스 10건 (비슷한 제목 기사 수 순, 조회수 대용)
4. 종목별 주요 뉴스 (종목당 3건)
시각은 모두 한국시간으로 표시한다. 데이터는 UTC로 저장돼 있다.

발송: SMTP (기본 네이버 smtp.naver.com:465 SSL). 설정은 fut_news/.env 에만 둔다.
  NEWSLETTER_SMTP_HOST=smtp.naver.com
  NEWSLETTER_SMTP_PORT=465
  NEWSLETTER_SMTP_USER=네이버아이디          (보내는 주소 = 아이디@naver.com)
  NEWSLETTER_SMTP_PASSWORD=애플리케이션 비밀번호
  NEWSLETTER_TO=받는 주소 (쉼표로 여러 개)
같은 주를 두 번 보내지 않도록 data/newsletter_sent.json 에 기록한다 (--force 로 무시).
"""
from __future__ import annotations

import html
import json
import os
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

import scorer
from store import KST, iso, parse_iso, to_kst

WEEK_HALF_LIFE_H = 72


class NewsletterError(Exception):
    pass


# ------------------------------------------------------------ 기간
def week_range(ref_kst: datetime, previous: bool = True) -> tuple[datetime, datetime]:
    """한국시간 월요일 00:00 기준 한 주. previous=True면 ref가 속한 주의 '지난 주'."""
    monday = (ref_kst - timedelta(days=ref_kst.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    start = monday - timedelta(days=7) if previous else monday
    return start, start + timedelta(days=7)


def kst_date(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d")


# ------------------------------------------------------------ 내용
def _same_story(a: dict, b: dict) -> bool:
    """가격 변동 기사 둘이 같은 소식인지: 같은 종목이 같은 방향이고, 24시간 안에 나왔거나 제목이 비슷한 경우."""
    if not any(s * b["instruments"].get(c, 0) > 0 for c, s in a["instruments"].items()):
        return False
    if abs(parse_iso(a["published_utc"]) - parse_iso(b["published_utc"])) < timedelta(hours=24):
        return True
    ta, tb = scorer._tokens(a["title"]), scorer._tokens(b["title"])
    return len(ta & tb) / max(1, min(len(ta), len(tb))) >= 0.5


def pick_moves(ranked: list[dict], limit: int = 10, per_inst: int = 2) -> list[dict]:
    """영향 큰 순서로 정렬된 기사에서 종목별로 고르게 고른다.
    1차는 종목당 1건, 자리가 남으면 2차로 종목당 per_inst건까지. 같은 소식은 하나만."""
    picked: list[dict] = []
    count: dict[str, int] = {}
    for cap in range(1, per_inst + 1):
        for it in ranked:
            if len(picked) == limit:
                break
            codes = [c for c, s in it["instruments"].items() if s]
            if any(count.get(c, 0) >= cap for c in codes) or any(_same_story(it, p) for p in picked):
                continue
            picked.append(it)
            for c in codes:
                count[c] = count.get(c, 0) + 1
    order = {it["id"]: i for i, it in enumerate(ranked)}
    return sorted(picked, key=lambda it: order[it["id"]])


def build(items: list[dict], start_kst: datetime, end_kst: datetime) -> dict:
    """items: 그 주 기사 (점수 포함). 뉴스레터에 들어갈 내용."""
    end_utc = end_kst.astimezone(KST)
    rows = scorer.aggregate(items, now=end_utc, window_h=24 * 7, half_life_h=WEEK_HALF_LIFE_H)
    scored = [it for it in items if it.get("sentiment") is not None]
    cov = scorer.coverage(scored)
    # 목록에는 방향이 있는 기사만 (대시보드 기본 목록과 같은 기준). 종목과 무관하거나 방향 없는 기사는 뺀다
    directed = [it for it in scored if any((it.get("instruments") or {}).values())]
    newest = sorted(directed, key=lambda it: it["published_utc"], reverse=True)
    for r in rows:
        r["top"] = [{"title": it["title"], "link": it["link"], "source": it["source"], "published_utc": it["published_utc"],
                     "score": it["instruments"][r["code"]]} for it in newest if it["instruments"].get(r["code"])][:3]

    def brief(it):
        return {"title": it["title"], "link": it["link"], "source": it["source"],
                "kst": to_kst(it["published_utc"]), "score": it["sentiment"], "reason": it.get("reason") or "",
                "coverage": cov.get(it["id"], 1), "price_move": bool(it.get("price_move"))}

    moves = pick_moves(sorted((it for it in directed if it.get("price_move")),
                              key=lambda it: abs(it["sentiment"]) * cov[it["id"]], reverse=True))
    # 많이 보도된 뉴스: 같은 이야기 묶음에서 하나만
    popular, seen = [], set()
    for it in sorted(directed, key=lambda it: (cov[it["id"]], it["published_utc"]), reverse=True):
        key = frozenset(scorer._tokens(it["title"]))
        if any(len(key & s) / max(1, min(len(key), len(s))) >= 0.5 for s in seen):
            continue
        seen.add(key)
        popular.append(it)
        if len(popular) == 10:
            break
    methods = {it.get("method") for it in scored}
    return {
        "start": kst_date(start_kst), "end": kst_date(end_kst - timedelta(days=1)),
        "count": len(items), "scored": len(scored), "directed": len(directed),
        "method": "Claude AI" if methods == {"claude"} else "키워드(규칙)" if methods else "-",
        "rows": rows, "moves": [brief(it) for it in moves], "popular": [brief(it) for it in popular],
    }


# ------------------------------------------------------------ 렌더링 (메일용 인라인 스타일)
C = {"pos": "#1a7f4b", "neg": "#c62828", "neu": "#6b7280", "line": "#e5e7eb", "muted": "#6b7280", "link": "#1d4ed8"}
ACT = {"buy": ("#e7f6ee", C["pos"]), "sell": ("#fdecec", C["neg"]), "hold": ("#f1f2f4", C["neu"])}


def _tone(s):
    return C["pos"] if s is not None and s >= 15 else C["neg"] if s is not None and s <= -15 else C["neu"]


def _sgn(s):
    return "–" if s is None else f"{s:+d}"


def _e(s):
    return html.escape(str(s or ""), quote=True)


def _a(url, text):
    url = url if str(url).startswith(("http://", "https://")) else "#"
    return f'<a href="{_e(url)}" style="color:{C["link"]};text-decoration:none">{_e(text)}</a>'


def _news_li(n):
    tag = (f' <span style="font-size:11px;border:1px solid {C["line"]};border-radius:3px;padding:0 3px;'
           f'color:{C["muted"]}">가격변동</span>') if n["price_move"] else ""
    cov = f" · 비슷한 기사 {n['coverage']}건" if n["coverage"] > 1 else ""
    reason = f'<br><span style="color:{C["muted"]};font-size:12px">근거: {_e(n["reason"])}</span>' if n["reason"] else ""
    return (f'<li style="margin:0 0 8px">'
            f'<b style="color:{_tone(n["score"])}">{_sgn(n["score"])}</b> {_a(n["link"], n["title"])}{tag}'
            f'<br><span style="color:{C["muted"]};font-size:12px">{_e(n["source"])} · {_e(n["kst"])}{cov}</span>{reason}</li>')


def render_html(d: dict) -> str:
    th = f'style="text-align:left;padding:6px 8px;border-bottom:2px solid {C["line"]};font-size:12px;color:{C["muted"]}"'
    td = f'style="padding:6px 8px;border-bottom:1px solid {C["line"]};vertical-align:top;font-size:13px"'
    rows = []
    last_group = None
    for r in d["rows"]:
        if r.get("group") != last_group:                  # 분류 제목 줄
            last_group = r.get("group")
            rows.append(f'<tr><td colspan="9" style="padding:12px 8px 4px;font-size:12px;font-weight:bold;'
                        f'color:{C["link"]};border-bottom:1px solid {C["line"]}">{_e(last_group)}</td></tr>')
        bg, fg = ACT[r["action"]]
        kf = _a(r["key_link"], r["key_factor"]) if r["key_factor"] else f'<span style="color:{C["muted"]}">–</span>'
        def ma_td(ma, lab):
            col = (C["pos"] if ma["recent"]["type"] == "golden" else C["neg"]) if ma and ma.get("recent") else C["muted"]
            return f'<td {td}><span style="color:{col};white-space:nowrap">{_e(lab)}</span></td>'
        def trend_td(t, lab):
            col = {"up": C["pos"], "down": C["neg"]}.get((t or {}).get("state"), C["muted"])
            return f'<td {td}><span style="color:{col};white-space:nowrap">{_e(lab)}</span></td>'
        rows.append(
            f'<tr><td {td}><b>{_e(r["name"])}</b></td>'
            f'<td {td} align="right"><b style="color:{_tone(r["score"])}">{_sgn(r["score"])}</b></td>'
            f'<td {td}><span style="background:{bg};color:{fg};border-radius:4px;padding:1px 6px;font-size:12px;'
            f'font-weight:bold">{r["action"]}</span></td>'
            f'<td {td} align="right">{r["confidence"]}</td>'
            f'{ma_td(r.get("ma"), r.get("ma_label", "–"))}{ma_td(r.get("ma_s"), r.get("ma_s_label", "–"))}'
            f'{trend_td(r.get("trend"), r.get("trend_label", "–"))}'
            f'<td {td}>{_e(r["reason"])}</td><td {td}>{kf}</td></tr>')
    per_inst = []
    for r in d["rows"]:
        if r["top"]:
            items = "".join(
                f'<li style="margin:0 0 4px"><b style="color:{_tone(n["score"])}">{_sgn(n["score"])}</b> '
                f'{_a(n["link"], n["title"])} <span style="color:{C["muted"]};font-size:12px">{_e(n["source"])} · '
                f'{_e(to_kst(n["published_utc"]))}</span></li>' for n in r["top"])
            per_inst.append(f'<p style="margin:12px 0 4px"><b>{_e(r["name"])}</b></p>'
                            f'<ul style="margin:0;padding-left:18px">{items}</ul>')

    def section(title, body):
        return (f'<h2 style="font-size:16px;margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid {C["line"]}">'
                f'{title}</h2>{body}')

    def ul(lst, empty):
        return (f'<ul style="margin:0;padding-left:18px">{"".join(_news_li(n) for n in lst)}</ul>' if lst
                else f'<p style="color:{C["muted"]}">{empty}</p>')

    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>해외선물 주간 뉴스레터</title></head>
<body style="margin:0;background:#f6f7f9">
<div style="max-width:760px;margin:0 auto;background:#fff;padding:24px 28px;font-family:'Malgun Gothic',Apple SD Gothic Neo,sans-serif;color:#111827;line-height:1.5">
<p style="margin:0;color:{C["muted"]};font-size:12px">해외선물 주간 뉴스레터</p>
<h1 style="font-size:22px;margin:4px 0 6px">{_e(d["start"])} ~ {_e(d["end"])} 주간 정리</h1>
<p style="margin:0;color:{C["muted"]};font-size:13px">뉴스 {d["count"]}건 · 방향 있는 기사 {d["directed"]}건 · 점수 방식 {_e(d["method"])} · 시각은 한국시간</p>
{section("이번 주 종목별 판단", f'<table cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse"><tr><th {th}>종목</th><th {th}>Score</th><th {th}>Action</th><th {th}>conf</th><th {th}>20/55일선</th><th {th}>3/5일선</th><th {th}>10일 추세선</th><th {th}>reason</th><th {th}>Key-factor</th></tr>{"".join(rows)}</table>')}
{section("가격 변동을 설명한 주요 뉴스", ul(d["moves"], "이번 주 가격 변동 기사 없음"))}
{section("많이 보도된 뉴스", ul(d["popular"], "뉴스 없음"))}
{section("종목별 주요 뉴스", "".join(per_inst) or f'<p style="color:{C["muted"]}">관련 뉴스 없음</p>')}
<p style="margin:28px 0 0;color:{C["muted"]};font-size:11px;line-height:1.6">공개 RSS(Google News, Yahoo Finance, Investing.com, 연합뉴스) 기준 자동 정리입니다.
Score는 뉴스 감성의 가중평균이며 조회수 대신 보도량(비슷한 제목 기사 수)을 반영합니다. 매매 신호로 검증되지 않은 참고 자료입니다.</p>
</div></body></html>"""


def render_text(d: dict) -> str:
    out = [f"해외선물 주간 뉴스레터 {d['start']} ~ {d['end']}",
           f"뉴스 {d['count']}건 · 점수 방식 {d['method']} · 시각은 한국시간", "",
           "[이번 주 종목별 판단]"]
    last_group = None
    for r in d["rows"]:
        if r.get("group") != last_group:
            last_group = r.get("group")
            out.append(f"  <{last_group}>")
        out.append(f"- {r['name']}: {_sgn(r['score'])} {r['action']} (conf {r['confidence']}) "
                   f"[{r.get('ma_label', '–')} | {r.get('ma_s_label', '–')} | 추세 {r.get('trend_label', '–')}] {r['reason']}")
        if r["key_factor"]:
            out.append(f"    Key-factor: {r['key_factor']}  {r['key_link']}")
    for title, lst in (("가격 변동을 설명한 주요 뉴스", d["moves"]), ("많이 보도된 뉴스", d["popular"])):
        out += ["", f"[{title}]"]
        out += [f"- {_sgn(n['score'])} {n['title']} ({n['source']}, {n['kst']})\n    {n['link']}" for n in lst] or ["- 없음"]
    out += ["", "매매 신호로 검증되지 않은 참고 자료입니다."]
    return "\n".join(out)


# ------------------------------------------------------------ 발송
def smtp_config(env: dict) -> dict:
    get = lambda k, d="": (env.get(k) or os.getenv(k) or d).strip()  # noqa: E731
    cfg = {"host": get("NEWSLETTER_SMTP_HOST", "smtp.naver.com"), "port": int(get("NEWSLETTER_SMTP_PORT", "465")),
           "user": get("NEWSLETTER_SMTP_USER"), "password": get("NEWSLETTER_SMTP_PASSWORD"),
           "to": [x.strip() for x in get("NEWSLETTER_TO").split(",") if x.strip()],
           "from": get("NEWSLETTER_FROM")}
    missing = [k for k, v in (("NEWSLETTER_SMTP_USER", cfg["user"]), ("NEWSLETTER_SMTP_PASSWORD", cfg["password"]),
                              ("NEWSLETTER_TO", cfg["to"])) if not v]
    if missing:
        raise NewsletterError(f".env 에 {', '.join(missing)} 를 입력하세요.")
    if not cfg["from"]:
        cfg["from"] = cfg["user"] if "@" in cfg["user"] else f"{cfg['user']}@naver.com"
    return cfg


def make_message(d: dict, cfg: dict) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"[해외선물 주간 뉴스레터] {d['start']} ~ {d['end']}"
    msg["From"] = formataddr(("해외선물 뉴스봇", cfg["from"]))
    msg["To"] = ", ".join(cfg["to"])
    msg["Message-ID"] = make_msgid(domain=cfg["from"].split("@")[-1])
    msg.set_content(render_text(d))
    msg.add_alternative(render_html(d), subtype="html")
    return msg


def send(msg: EmailMessage, cfg: dict, smtp_factory=None) -> None:
    ctx = ssl.create_default_context()
    if smtp_factory:
        server = smtp_factory(cfg)
    elif cfg["port"] == 465:
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=30)
        server.starttls(context=ctx)
    try:
        server.login(cfg["user"], cfg["password"])
        server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise NewsletterError("SMTP 로그인 실패 — 아이디/애플리케이션 비밀번호, 네이버 메일 'POP3/SMTP 사용' 설정 확인") from None
    finally:
        try:
            server.quit()
        except Exception:
            pass


# ------------------------------------------------------------ 중복 발송 방지
def already_sent(path: Path, week: str) -> bool:
    try:
        return week in json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def mark_sent(path: Path, week: str, when_utc: datetime) -> None:
    path = Path(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d[week] = iso(when_utc)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
