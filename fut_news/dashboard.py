"""확인용 대시보드 (정적 HTML 1개, 데이터 내장, 외부 라이브러리 없음).

- 종목 표 (Score, Action, confidence, 20/55일선·3/5일선 교차, 10일 추세선(고점·저점), reason, Key-factor). 행을 누르면 관련 뉴스(가격변동 기사 표시).
- 최신 뉴스 목록 (종목별 점수·출처·시각·짧은 설명). 기본은 방향이 있는 기사만, 버튼으로 방향 없는 기사도 표시.
  표의 종목과 무관한 기사는 넣지 않고 건수만 표시한다.
- 시각은 UTC로 내장하고 브라우저에서 한국시간(Asia/Seoul)으로 바꿔 보여준다.
"""
from __future__ import annotations

import json
from pathlib import Path

import lexicon
from store import iso, utc_now


def build_data(items: list[dict], rows: list[dict], method: str, period: str = "최근 48시간") -> dict:
    related = [it for it in items if it.get("instruments")]
    return {"generated_utc": iso(utc_now()), "method": method, "period": period, "rows": rows,
            "total": len(items), "unrelated": len(items) - len(related),
            "news": [{"id": it["id"], "title": it["title"], "link": it["link"], "source": it["source"],
                      "published_utc": it["published_utc"], "summary": it.get("summary", ""),
                      "score": it.get("sentiment"), "price_move": bool(it.get("price_move")),
                      "reason": it.get("reason") or "",
                      "inst": [[lexicon.NAMES.get(c, c), s] for c, s in it["instruments"].items()],
                      "directed": any(it["instruments"].values())} for it in related]}


def render(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.replace("__DATA__", blob)


def write(path: Path, data: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(data), encoding="utf-8")
    return path


TEMPLATE = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>해외선물 뉴스 감성 대시보드</title>
<style>
:root{--bg:#0d1117;--line:#30363d;--text:#e6edf3;--muted:#8b949e;--pos:#2fbf71;--neg:#f0565c;--neu:#9aa4b2;--link:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Malgun Gothic",sans-serif}
header{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:baseline;padding:12px 20px;border-bottom:1px solid var(--line)}
header h1{font-size:17px;margin:0}header .meta{color:var(--muted);font-size:12px}
main{max-width:1200px;margin:0 auto;padding:6px 20px 40px}
h2{font-size:14px;margin:20px 0 8px;color:var(--muted);font-weight:600}
table{width:100%;border-collapse:collapse}th,td{padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top;text-align:left}
th{font-size:12px;color:var(--muted);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr.group td{padding:14px 8px 4px;font-size:12px;font-weight:700;color:var(--link);border-bottom:1px solid var(--line);letter-spacing:.02em}
tr.inst{cursor:pointer}tr.inst:hover{background:#ffffff08}
.act{display:inline-block;min-width:44px;text-align:center;border-radius:5px;padding:1px 6px;font-size:12px;font-weight:600}
.buy{background:#2fbf7126;color:var(--pos)}.sell{background:#f0565c26;color:var(--neg)}.hold{background:#9aa4b21f;color:var(--neu)}
.pos{color:var(--pos)}.neg{color:var(--neg)}.neu{color:var(--neu)}
.bar{height:5px;background:var(--line);border-radius:3px;width:60px;display:inline-block;vertical-align:middle;margin-left:6px}
.bar i{display:block;height:100%;border-radius:3px;background:var(--link)}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
.sub{color:var(--muted);font-size:12px}.tag{font-size:11px;border:1px solid var(--line);border-radius:4px;padding:0 4px;color:var(--muted);margin-left:4px}
tr.detail td{background:#ffffff05;padding:4px 8px 10px 22px}tr.detail ul{margin:0;padding-left:16px}tr.detail li{margin:3px 0}
.newsItem{padding:8px 0;border-bottom:1px solid var(--line)}.newsItem .t{font-weight:500}
.bar2{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin:0 0 4px}
.bar2 button{background:transparent;color:var(--link);border:1px solid var(--line);border-radius:6px;padding:4px 10px;font:inherit;font-size:12px;cursor:pointer}.bar2 button:hover{background:#ffffff0d}
.chip{font-size:12px;margin-right:8px;white-space:nowrap}
.empty{color:var(--muted);padding:10px 0}
</style></head><body>
<header><h1>해외선물 뉴스 감성 대시보드</h1><div class="meta" id="meta"></div></header>
<main>
  <h2>종목별 판단 <span class="sub">— 행을 누르면 관련 뉴스</span></h2>
  <table id="inst"><thead><tr><th>종목</th><th class="num">Score</th><th>Action</th><th>confidence</th><th>20/55일선 <span class="sub">(일봉 종가)</span></th><th>3/5일선 <span class="sub">(단기)</span></th><th>10일 추세선 <span class="sub">(고점·저점)</span></th><th>reason</th><th>Key-factor</th></tr></thead><tbody></tbody></table>
  <h2>가격 방향이 있는 최신 뉴스</h2><div class="bar2"><span class="sub" id="newsInfo"></span><button id="newsBtn" type="button"></button></div><div id="news"></div>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const KST = s => new Date(s).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}) + ' KST';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tone = s => s == null ? 'neu' : s >= 15 ? 'pos' : s <= -15 ? 'neg' : 'neu';
const sgn = s => s == null ? '–' : (s > 0 ? '+' : '') + s;
const safeUrl = u => /^https?:\/\//i.test(u) ? u : '#';
const link = (u, t) => `<a href="${esc(safeUrl(u))}" target="_blank" rel="noopener">${esc(t)}</a>`;
// 20/55·3/5일선: 최근 교차가 있으면 색으로 강조, 없으면 현재 위/아래와 간격
const maCell = (m, lab) => {
  if (!m) return '<span class="sub">–</span>';
  const tip = `${m.symbol} ${m.date} 종가 ${m.close} · MA${m.short} ${m.ma_s.toFixed(4)} · MA${m.long} ${m.ma_l.toFixed(4)}`;
  const cls = m.recent ? (m.recent.type === 'golden' ? 'pos' : 'neg') : 'sub';
  const w = m.recent && m.recent.bars_ago === 0 ? ' style="font-weight:700"' : '';
  return `<span class="${cls}"${w} title="${esc(tip)}">${esc(lab)}</span>`;
};
// 10일 추세선: 고가·저가 직선이 둘 다 오르면 상승(초록), 둘 다 내리면 하락(빨강), 엇갈리면 횡보
const trendCell = (t, lab) => {
  if (!t) return '<span class="sub">–</span>';
  const cls = {up: 'pos', down: 'neg'}[t.state] || 'sub';
  const tip = `${t.from} ~ ${t.date} (${t.bars}봉) 고가 추세선 ${t.hi_pct.toFixed(2)}% · 저가 추세선 ${t.lo_pct.toFixed(2)}%`;
  return `<span class="${cls}" title="${esc(tip)}">${esc(lab)}</span>`;
};

document.getElementById('meta').textContent =
  `생성 ${KST(D.generated_utc)} · 점수 방식 ${D.method === 'claude' ? 'Claude AI' : '키워드(규칙)'} · 뉴스 ${D.total}건 · ${D.period} 기준`;

const tb = document.querySelector('#inst tbody');
let lastGroup = null;
D.rows.forEach(r => {
  if (r.group !== lastGroup) {           // 분류 제목 줄 (주가지수 / 외환 / 채권 / 상품)
    lastGroup = r.group;
    const gh = document.createElement('tr'); gh.className = 'group';
    gh.innerHTML = `<td colspan="9">${esc(r.group)}</td>`;
    tb.append(gh);
  }
  const tr = document.createElement('tr'); tr.className = 'inst';
  tr.innerHTML = `<td><b>${esc(r.name)}</b> <span class="sub">${esc(r.code)}</span></td>
    <td class="num ${tone(r.score)}">${sgn(r.score)}</td>
    <td><span class="act ${esc(r.action)}">${esc(r.action)}</span></td>
    <td class="num">${r.confidence}<span class="bar"><i style="width:${Number(r.confidence) || 0}%"></i></span></td>
    <td>${maCell(r.ma, r.ma_label)}</td>
    <td>${maCell(r.ma_s, r.ma_s_label)}</td>
    <td>${trendCell(r.trend, r.trend_label)}</td>
    <td>${esc(r.reason)}</td>
    <td>${r.key_factor ? link(r.key_link, r.key_factor) : '<span class="sub">–</span>'}</td>`;
  const dt = document.createElement('tr'); dt.className = 'detail'; dt.hidden = true;
  dt.innerHTML = `<td colspan="9">${r.news.length ? '<ul>' + r.news.map(n =>
     `<li><span class="${tone(n.score)}">${sgn(n.score)}</span> ${link(n.link, n.title)}
      ${n.price_move ? '<span class="tag">가격변동</span>' : ''} <span class="sub">${esc(n.source)} · ${KST(n.published_utc)}</span></li>`).join('') + '</ul>'
     : `<span class="sub">${esc(D.period)} 관련 뉴스 없음</span>`}</td>`;
  tr.onclick = () => { dt.hidden = !dt.hidden; };
  tb.append(tr, dt);
});

// 뉴스 목록: 기본은 방향이 있는 기사만
const directed = D.news.filter(n => n.directed), neutral = D.news.length - directed.length;
const btn = document.getElementById('newsBtn');
let showAll = false;
const drawNews = () => {
  const list = showAll ? D.news : directed;
  document.getElementById('newsInfo').textContent =
    `방향 있는 기사 ${directed.length}건 · 방향 없는 기사 ${neutral}건${showAll ? ' 함께 표시' : ' 접음'} · 종목과 무관한 기사 ${D.unrelated}건 제외`;
  btn.textContent = showAll ? '방향 있는 기사만 보기' : `방향 없는 기사 ${neutral}건도 보기`;
  btn.hidden = neutral === 0;
  document.getElementById('news').innerHTML = list.length ? list.map(n => `
  <div class="newsItem"><div class="t">${n.inst.map(([name, s]) => `<span class="chip ${tone(s)}">${esc(name)} ${sgn(s)}</span>`).join('')}
   ${link(n.link, n.title)}${n.price_move ? '<span class="tag">가격변동</span>' : ''}</div>
   <div class="sub">${esc(n.source)} · ${KST(n.published_utc)}${n.summary ? ' · ' + esc(n.summary) : ''}${n.reason ? ' · 근거: ' + esc(n.reason) : ''}</div></div>`).join('')
  : '<div class="empty">뉴스 없음</div>';
};
btn.onclick = () => { showAll = !showAll; drawNews(); };
drawNews();
</script></body></html>
"""
