"""해외선물 경제뉴스 수집·감성 점수·대시보드 (명령줄).

  python news.py collect                 # 뉴스 수집 → data/news.db (중복 제거, 14일 지난 것 삭제)
  python news.py list [--limit 30]       # 최신순 목록 (한국시간 표시)
  python news.py score                   # 감성 점수 (Claude 인증 있으면 AI, 없으면 키워드) + 종목 표 출력
  python news.py dashboard               # output/dashboard.html 생성
  python news.py dashboard --this-week   # 이번 주(월요일~지금, KST) 기준 output/dashboard_week.html
  python news.py run                     # collect → score → dashboard 한 번에 (cron용)
  python news.py newsletter [--send]     # 지난주(월~일, KST) 뉴스레터 → output/newsletter_*.html, --send면 메일 발송
  python news.py serve [--port 8765]     # output/ 폴더를 로컬 웹서버로 (127.0.0.1)

옵션: --db 경로, --keyword (Claude 인증이 있어도 키워드 점수만), --json (list/score 출력을 JSON으로)
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import smtplib
import sys
from datetime import timedelta
from pathlib import Path

import collector
import lexicon
import dashboard
import newsletter
import prices
import scorer
from store import KST, Store, iso, to_kst, utc_now

HERE = Path(__file__).resolve().parent
KEEP_DAYS = 14
SCORE_HOURS = 48
SCORE_LIMIT_CLAUDE = 300     # 한 번 실행에 Claude로 점수 매길 최대 건수 (비용 상한)
SCORE_LIMIT_KEYWORD = 5000


def cmd_collect(st: Store, a) -> int:
    items, errors = collector.collect(collector.load_sources(HERE / "sources.json"))
    added = st.add(items)
    pruned = st.prune(KEEP_DAYS)
    print(f"수집 {len(items)}건 → 새로 저장 {added}건 (중복 제외) · {KEEP_DAYS}일 지난 기사 {pruned}건 삭제 · 전체 {st.count()}건")
    for e in errors:
        print(f"  ⚠ {e}", file=sys.stderr)
    return 0


def ma_data() -> dict:
    """종목별 20/55일선 교차 (Yahoo 일봉, 1시간 캐시). 실패해도 표는 만든다."""
    data, errs = prices.load(HERE / "data" / "prices.json")
    for e in errs:
        print(f"  ⚠ 일봉 {e}", file=sys.stderr)
    return data


def cmd_list(st: Store, a) -> int:
    rows = st.latest(a.limit)
    if a.json:
        print(json.dumps([{k: r[k] for k in ("id", "title", "link", "published_utc", "source", "summary")}
                          | {"published_kst": to_kst(r["published_utc"])} for r in rows], ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        guess = " (시각 추정)" if r["time_guessed"] else ""
        print(f"[{r['id']}] {to_kst(r['published_utc'])}{guess} · {r['source']}\n  {r['title']}\n  {r['link']}")
        if r["summary"]:
            print(f"  {r['summary']}")
    return 0


def news_items(st: Store, limit: int, since: str, until: str | None = None) -> list[dict]:
    """집계·화면용 기사. 시세 페이지 등은 DB에 두고 여기서만 뺀다 (규칙을 고치면 바로 반영)."""
    return [it for it in st.latest(limit, since, until) if not lexicon.is_noise(it["title"])]


def score(st: Store, a, since: str | None = None) -> tuple[str, list[str]]:
    since = since or iso(utc_now() - timedelta(hours=SCORE_HOURS))
    use_claude = not a.keyword and scorer.claude_available()
    method = "claude" if use_claude else "keyword"
    if getattr(a, "rescore", False):                    # 종목 추가 후: 키워드 점수만 다시 (Claude 점수는 비용 때문에 유지)
        print(f"키워드 점수 초기화 {st.clear_scores('keyword', since)}건", file=sys.stderr)
    # Claude가 켜지면 예전 키워드 점수도 다시 매긴다
    todo = st.unscored(since, SCORE_LIMIT_CLAUDE if use_claude else SCORE_LIMIT_KEYWORD,
                       method="claude" if use_claude else None)
    warns = []
    if todo:
        if use_claude:
            rows, warns = scorer.claude_scores(todo)
        else:
            rows = [scorer.keyword_score(it) for it in todo]
        st.save_scores(rows)
    return method, warns + [f"점수 매김 {len(todo)}건 ({method})"]


def cmd_score(st: Store, a) -> int:
    method, notes = score(st, a)
    for n in notes:
        print(n, file=sys.stderr)
    rows = prices.attach(scorer.aggregate(news_items(st, 5000, iso(utc_now() - timedelta(hours=SCORE_HOURS)))), ma_data())
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    print(f"{'종목':<8}{'Score':>6}  {'Action':<5} {'conf':>4}  {'20/55 (일봉 종가)':<26} {'3/5 (단기)':<24} reason / Key-factor")
    last_group = None
    for r in rows:
        if r["group"] != last_group:
            last_group = r["group"]
            print(f"── {last_group}")
        print(f"{r['name']:<8}{r['score']:>+6}  {r['action']:<5} {r['confidence']:>4}  {r['ma_label']:<26} {r['ma_s_label']:<24} {r['reason']}")
        if r["key_factor"]:
            print(f"{'':<79}↳ {r['key_factor']}")
    return 0


def week_start(now):
    """이번 주 월요일 00:00 (한국시간)."""
    return newsletter.week_range(now.astimezone(KST), previous=False)[0]


def cmd_dashboard(st: Store, a) -> int:
    now = utc_now()
    if a.this_week:                                       # 이번 주 월요일 00:00(KST)부터 지금까지, 반감기는 뉴스레터와 같게
        start = week_start(now)
        items = news_items(st, 20000, iso(start))
        rows = scorer.aggregate(items, now=now, window_h=24 * 7, half_life_h=newsletter.WEEK_HALF_LIFE_H)
        period, name = f"이번 주({newsletter.kst_date(start)[5:]} ~ {newsletter.kst_date(now)[5:]})", "dashboard_week.html"
    else:
        items = news_items(st, 5000, iso(now - timedelta(hours=SCORE_HOURS)))
        rows = scorer.aggregate(items, now=now)
        period, name = f"최근 {SCORE_HOURS}시간", "dashboard.html"
    prices.attach(rows, ma_data())
    methods = {it.get("method") for it in items if it.get("method")}
    data = dashboard.build_data(items, rows, "claude" if methods == {"claude"} else "keyword", period)
    path = dashboard.write(HERE / "output" / name, data)
    print(f"대시보드: {path}  (뉴스 {len(items)}건)")
    return 0


def cmd_run(st: Store, a) -> int:
    cmd_collect(st, a)
    method, notes = score(st, a, since=iso(week_start(utc_now())) if a.this_week else None)
    for n in notes:
        print(n, file=sys.stderr)
    return cmd_dashboard(st, a)


def cmd_newsletter(st: Store, a) -> int:
    from dotenv_lite import read_env
    start, end = newsletter.week_range(utc_now().astimezone(KST), previous=not a.this_week)
    week = newsletter.kst_date(start)
    _, notes = score(st, a, since=iso(start))                  # 그 주에 점수 없는 기사부터 채움
    for n in notes:
        print(n, file=sys.stderr)
    items = news_items(st, 20000, iso(start), iso(min(end, utc_now())))
    d = newsletter.build(items, start, end)
    prices.attach(d["rows"], ma_data())
    preview = HERE / "output" / f"newsletter_{week}.html"
    preview.parent.mkdir(parents=True, exist_ok=True)
    preview.write_text(newsletter.render_html(d), encoding="utf-8")
    print(f"뉴스레터 {d['start']} ~ {d['end']} · 뉴스 {d['count']}건 · 미리보기 {preview}")
    if not a.send:
        return 0
    if d["count"] == 0:
        print("그 주에 수집된 뉴스가 없어 보내지 않습니다. (수집기를 주기적으로 실행하세요)", file=sys.stderr)
        return 0
    sent_log = HERE / "data" / "newsletter_sent.json"
    if newsletter.already_sent(sent_log, week) and not a.force:
        print(f"이미 보낸 주({week})입니다. 다시 보내려면 --force", file=sys.stderr)
        return 0
    try:
        cfg = newsletter.smtp_config(read_env(HERE / ".env"))
        newsletter.send(newsletter.make_message(d, cfg), cfg)
    except (newsletter.NewsletterError, OSError, smtplib.SMTPException) as e:
        print(f"❌ 발송 실패: {e}", file=sys.stderr)
        return 1
    newsletter.mark_sent(sent_log, week, utc_now())
    print(f"✅ 발송 완료 → {len(cfg['to'])}명")
    return 0


def cmd_serve(st: Store, a) -> int:
    out = HERE / "output"
    out.mkdir(exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out))
    srv = http.server.ThreadingHTTPServer((a.host, a.port), handler)
    print(f"http://{a.host}:{a.port}/dashboard.html  (끄려면 Ctrl+C)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="해외선물 경제뉴스 수집·감성 대시보드")
    ap.add_argument("command", choices=["collect", "list", "score", "dashboard", "run", "newsletter", "serve"])
    ap.add_argument("--send", action="store_true", help="newsletter: 메일 발송 (없으면 미리보기 파일만)")
    ap.add_argument("--this-week", action="store_true", help="newsletter: 지난주 대신 이번 주(지금까지) / run·dashboard: 48시간 대신 이번 주 기준 dashboard_week.html")
    ap.add_argument("--force", action="store_true", help="newsletter: 이미 보낸 주도 다시 발송")
    ap.add_argument("--db", type=Path, default=HERE / "data" / "news.db")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--keyword", action="store_true", help="Claude 인증이 있어도 키워드 점수만 사용")
    ap.add_argument("--rescore", action="store_true", help="score/run: 최근 키워드 점수를 지우고 다시 매김 (종목 추가 후)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    st = Store(a.db)
    try:
        return {"collect": cmd_collect, "list": cmd_list, "score": cmd_score, "dashboard": cmd_dashboard,
                "run": cmd_run, "newsletter": cmd_newsletter, "serve": cmd_serve}[a.command](st, a)
    finally:
        st.close()


if __name__ == "__main__":
    sys.exit(main())
