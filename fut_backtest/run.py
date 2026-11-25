"""HKEX 모의투자 가능 선물 — 돈치안(20/10) 돌파 + 1 ATR 손절 백테스트.

실행:  ..\\fut_tg_bot\\.venv\\Scripts\\python run.py            (오늘 캐시가 있으면 재사용)
       ..\\fut_tg_bot\\.venv\\Scripts\\python run.py --refresh  (다시 받기)
조회 전용 — 주문 코드 없음.
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import date
from pathlib import Path

import backtest as bt
import ls_data
import yahoo_data
from continuous import stitch

HERE = Path(__file__).resolve().parent
MIN_TRADE_RATIO = 0.8     # 거래 있는 날 비율이 이보다 낮으면 '데이터 품질 낮음'


def fmt_pf(x: float) -> str:
    return "∞" if x == float("inf") else f"{x:.2f}"


def ls_section(data: dict, before: str, writer) -> list[dict]:
    rows = []
    for base, p in sorted(data.items()):
        bars, rolls = stitch(p["contracts"], before)
        row = {"src": "LS선물", "code": base, "name": p["name"], "bars": len(bars)}
        if len(bars) < 40:
            row.update(note="데이터 부족 (거래 있는 날이 거의 없음)")
            rows.append(row)
            continue
        traded = sum(1 for b in bars if b.volume > 0) / len(bars)
        res = bt.run(bars, bt.Params(slip=p["tick"]))
        s = bt.summarize(res.trades)
        money = s.total_points / p["tick"] * p["tick_value"] if p["tick"] else 0.0
        row.update(period=f"{bars[0].date}~{bars[-1].date}", traded=traded, rolls=len(rolls), s=s,
                   money=f"{money:,.0f} {p['currency']}", next=res.next_action,
                   note="" if traded >= MIN_TRADE_RATIO else f"품질 낮음: 거래 있는 날 {traded:.0%}")
        rows.append(row)
        for t in res.trades:
            writer.writerow(["LS선물", base, t.side, t.entry_date, f"{t.entry_raw:.6g}", t.exit_date,
                             t.reason, f"{t.atr:.6g}", f"{t.points:.6g}", f"{t.r:.3f}", f"{t.pct:.3f}", t.rolls])
    return rows


def yahoo_section(ydata: dict, ls: dict, before: str, writer) -> list[dict]:
    rows = []
    for base, (ticker, desc) in yahoo_data.YAHOO_MAP.items():
        bars = yahoo_data.to_bars(ydata.get(base, []), before)
        row = {"src": "Yahoo", "code": f"{base}({ticker})", "name": desc, "bars": len(bars)}
        if len(bars) < 40:
            row.update(note="데이터 없음")
            rows.append(row)
            continue
        # 슬리피지: 선물 1틱을 이 시리즈 가격 비율로 환산 (지수 ≈ 선물이면 1포인트)
        slip = 1.0
        if base in ls and ls[base]["contracts"]:
            fut = max(ls[base]["contracts"].values(), key=lambda c: len(c["bars"]))["bars"]
            if fut:
                slip = ls[base]["tick"] * bars[-1].close / fut[-1]["close"]
        res = bt.run(bars, bt.Params(slip=slip))
        s = bt.summarize(res.trades)
        years = max(len(bars) / 250, 0.1)
        row.update(period=f"{bars[0].date}~{bars[-1].date}", s=s, per_year=s.total_r / years,
                   next=res.next_action, note="")
        rows.append(row)
        for t in res.trades:
            writer.writerow(["Yahoo", base, t.side, t.entry_date, f"{t.entry_raw:.6g}", t.exit_date,
                             t.reason, f"{t.atr:.6g}", f"{t.points:.6g}", f"{t.r:.3f}", f"{t.pct:.3f}", 0])
    return rows


def print_table(title: str, rows: list[dict], extra: str):
    print(f"\n■ {title}")
    hdr = f"{'종목':<14}{'기간':<19}{'거래':>4}{'승률':>6}{'총R':>7}{'평균R':>7}{'PF':>6}{'최대DD(R)':>10}{'손절':>5}{'미청산R':>8}  {extra:<16} 다음 거래일"
    print(hdr)
    print("-" * 120)
    for r in sorted(rows, key=lambda r: -(r["s"].total_r if "s" in r else -1e9)):
        if "s" not in r:
            print(f"{r['code']:<14}{'-':<19}  {r.get('note', '')}")
            continue
        s = r["s"]
        ex = r["money"] if "money" in r else f"{r['per_year']:+.1f}R/년"
        print(f"{r['code']:<14}{r['period']:<19}{s.trades:>4}{s.win_rate:>5.0f}%{s.total_r:>+7.1f}{s.avg_r:>+7.2f}"
              f"{fmt_pf(s.pf):>6}{s.max_dd_r:>10.1f}{s.stops:>5}{s.open_r:>+8.1f}  {ex:<16} {r['next']}"
              + (f"  ⚠ {r['note']}" if r["note"] else ""))


def save_summary(path: Path, rows: list[dict]):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["source", "code", "name", "period", "bars", "trades", "win_rate", "total_R", "avg_R",
                    "profit_factor", "max_dd_R", "stops", "longs", "shorts", "total_pct", "open_R",
                    "money_or_R_per_year", "next_action", "note"])
        for r in rows:
            s = r.get("s")
            if not s:
                w.writerow([r["src"], r["code"], r["name"], "", r["bars"]] + [""] * 13 + [r.get("note", "")])
                continue
            w.writerow([r["src"], r["code"], r["name"], r["period"], r["bars"], s.trades, f"{s.win_rate:.1f}",
                        f"{s.total_r:.2f}", f"{s.avg_r:.3f}", fmt_pf(s.pf), f"{s.max_dd_r:.2f}", s.stops,
                        s.longs, s.shorts, f"{s.total_pct:.2f}", f"{s.open_r:.2f}",
                        r.get("money", f"{r.get('per_year', 0):.2f}"), r["next"], r["note"]])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", type=Path, default=HERE.parent / "fut_tg_bot" / ".env")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    today = date.today()
    before = today.strftime("%Y%m%d")          # 오늘(장중 미완성) 봉 제외
    try:
        ls, cache = ls_data.load_or_fetch(a.env, HERE / "data", today, a.refresh)
    except ls_data.DataError as e:
        print(f"ERROR {e}")
        return 1
    try:
        yd = yahoo_data.load_or_fetch(HERE / "data", today, a.refresh)
    except Exception as e:
        print(f"WARN Yahoo 조회 실패 ({type(e).__name__}) — LS 결과만 표시")
        yd = {}
    out = HERE / "output"
    out.mkdir(exist_ok=True)
    stamp = f"{today:%Y%m%d}"
    with (out / f"trades_{stamp}.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["source", "code", "side", "entry_date", "entry_price", "exit_date", "reason",
                    "atr", "points", "R", "pct", "rolls"])
        ls_rows = ls_section(ls, before, w)
        y_rows = yahoo_section(yd, ls, before, w)
    print("돈치안 20/10 돌파 · 손절 1 ATR(20) · 다음날 시가 체결 · 1틱 슬리피지 · 수수료 미반영")
    print("R = 손익 ÷ 진입 시 ATR (손절 1번 ≈ -1R). PF = 이익 합 ÷ 손실 합.")
    print_table("LS 해외선물 연결선물 (HKEX, 모의투자 가능) — 약 11개월, 1계약 손익", ls_rows, "총손익(1계약)")
    print_table("Yahoo 기초지수 장기 (2010~, 선물 아님)", y_rows, "연평균")
    save_summary(out / f"summary_{stamp}.csv", ls_rows + y_rows)
    print(f"\n저장: {out / f'summary_{stamp}.csv'}\n      {out / f'trades_{stamp}.csv'}\n데이터 캐시: {cache}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
