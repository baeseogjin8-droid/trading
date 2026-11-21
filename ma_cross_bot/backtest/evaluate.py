"""다종목 검증: 학습/검증 분할, 연도별 성과표, 단순 보유(buy and hold) 비교. (계획서 5-4, 순서 7)

- 구간 분할: 전체 거래일(종목 합집합) 앞 train_ratio를 학습, 나머지를 검증 구간으로 둔다.
  각 구간은 초기 자본으로 따로 시작하는 독립 백테스트다. 이동평균은 구간 이전 데이터로
  워밍업한다. 구간 끝에 남은 보유는 미청산으로 종가 평가한다.
- 단순 보유: 구간 첫 거래일 시가에 종목별로 자본을 똑같이 나눠 매수(슬리피지·수수료 반영)하고
  끝까지 들고 간다. 종목 첫 봉이 구간 첫날보다 늦으면 그 종목 첫 봉 시가에 산다. 매도 비용은
  반영하지 않는다(평가액 기준).
- 최종 판정: 전체 구간이 pass_criteria(최대 낙폭, 최소 거래 횟수)를 모두 만족하고,
  검증 구간이 최대 낙폭 한도를 만족해야 통과. 검증 구간은 기간이 짧아 최소 거래 횟수는 보지 않는다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from backtest.engine import BacktestResult, Costs, run_backtest
from backtest.report import Report, compute_metrics, drawdown_series, evaluate_pass, make_report, max_drawdown


@dataclass
class Evaluation:
    full: BacktestResult
    train: BacktestResult
    test: BacktestResult
    split_date: pd.Timestamp                 # 검증 구간 첫날
    bh: dict[str, pd.Series]                 # 구간별 단순 보유 자산 곡선
    periods: pd.DataFrame                    # 구간별 성과표
    yearly: pd.DataFrame                     # 연도별 성과표 (전체 구간 백테스트 기준)
    report: Report                           # 전체 구간 리포트 (+ 최종 판정 반영)

    @property
    def passed(self) -> bool:
        return self.report.passed


# ---------------------------------------------------------------- 단순 보유
def buy_and_hold(data: dict[str, pd.DataFrame], config: dict, start=None, end=None) -> pd.Series:
    """동일 비중 단순 보유 자산 곡선 (일별 종가 평가)."""
    costs = Costs.from_config(config.get("backtest", {}))
    capital = float(config.get("backtest", {}).get("initial_capital", 10_000_000))
    frames = {}
    for code, df in sorted(data.items()):
        d = df.set_index("date")
        if start is not None:
            d = d[d.index >= pd.Timestamp(start)]
        if end is not None:
            d = d[d.index <= pd.Timestamp(end)]
        d = d[d["volume"] > 0] if not d.empty else d
        if not d.empty:
            frames[code] = d
    if not frames:
        raise ValueError("단순 보유를 계산할 데이터가 없습니다.")
    dates = sorted(set().union(*(d.index for d in frames.values())))
    alloc = capital / len(frames)
    cash = capital
    shares = {}
    for code, d in frames.items():
        px = float(d["open"].iloc[0]) * (1 + costs.slippage_pct)
        qty = math.floor(alloc / (px * (1 + costs.commission_rate)))
        shares[code] = (qty, d.index[0])
        cash -= qty * px * (1 + costs.commission_rate)
    closes = pd.DataFrame({c: d["close"] for c, d in frames.items()}).reindex(dates).ffill()
    held = pd.DataFrame({c: np.where(closes.index >= since, qty, 0) for c, (qty, since) in shares.items()},
                        index=dates)
    # 매수 전 날짜의 미배정 현금은 그대로 보유한 것으로 본다
    unspent = pd.Series(cash, index=dates)
    for c, (qty, since) in shares.items():
        px = float(frames[c]["open"].iloc[0]) * (1 + costs.slippage_pct)
        unspent[unspent.index < since] += qty * px * (1 + costs.commission_rate)
    return (closes.fillna(0) * held).sum(axis=1) + unspent


def _ret(eq: pd.Series, base: float) -> float:
    return float(eq.iloc[-1]) / base - 1 if len(eq) else float("nan")


def _cagr(eq: pd.Series, base: float) -> float:
    days = (eq.index[-1] - eq.index[0]).days if len(eq) > 1 else 0
    r = _ret(eq, base)
    return (1 + r) ** (365.25 / days) - 1 if days > 0 and r > -1 else float("nan")


# ---------------------------------------------------------------- 표
def period_row(name: str, res: BacktestResult, bh: pd.Series) -> dict:
    m = compute_metrics(res)
    cap = res.initial_capital
    return {"구간": name, "시작": m["start"], "끝": m["end"], "거래일": m["days"],
            "누적수익률": m["total_return"], "연환산": m["cagr"], "MDD": m["max_drawdown"],
            "거래수": m["n_trades"], "미청산": m["n_open"], "승률": m["win_rate"], "손익비": m["payoff_ratio"],
            "평균보유일": m["avg_holding_days"],
            "BH누적수익률": _ret(bh, cap), "BH연환산": _cagr(bh, cap), "BH_MDD": max_drawdown(bh),
            "초과수익률": m["total_return"] - _ret(bh, cap)}


def yearly_table(res: BacktestResult, bh: pd.Series) -> pd.DataFrame:
    """연도별: 전년 말(첫해는 초기 자본) 대비 수익률, 연중 MDD, 청산 거래 수/승률, 단순 보유 수익률."""
    eq = res.equity["equity"]
    t = res.trades
    rows = []
    prev, prev_bh = res.initial_capital, res.initial_capital
    for y, e in eq.groupby(eq.index.year):
        b = bh[bh.index.year == y]
        ty = t[pd.to_datetime(t["exit_date"]).dt.year == y] if len(t) else t
        # 연중 낙폭은 전년 말 값도 기준점에 포함
        e0 = pd.concat([pd.Series([prev]), e.reset_index(drop=True)])
        rows.append({"연도": int(y), "수익률": float(e.iloc[-1]) / prev - 1, "MDD": max_drawdown(e0),
                     "청산거래": len(ty), "승률": (ty["pnl"] > 0).mean() if len(ty) else float("nan"),
                     "손익": float(ty["pnl"].sum()) if len(ty) else 0.0,
                     "BH수익률": float(b.iloc[-1]) / prev_bh - 1 if len(b) else float("nan"),
                     "연말평가액": float(e.iloc[-1])})
        prev = float(e.iloc[-1])
        if len(b):
            prev_bh = float(b.iloc[-1])
    df = pd.DataFrame(rows)
    if not df.empty:
        df["초과수익률"] = df["수익률"] - df["BH수익률"]
    return df


# ---------------------------------------------------------------- 실행
def split_date(data: dict[str, pd.DataFrame], train_ratio: float) -> pd.Timestamp:
    if not 0 < train_ratio < 1:
        raise ValueError("train_ratio는 0과 1 사이여야 합니다.")
    dates = sorted(set().union(*(pd.DatetimeIndex(df["date"]) for df in data.values() if not df.empty)))
    k = int(len(dates) * train_ratio)
    if k < 1 or k >= len(dates):
        raise ValueError("데이터가 너무 짧아 학습/검증 구간을 나눌 수 없습니다.")
    return dates[k]


def evaluate(data: dict[str, pd.DataFrame], config: dict) -> Evaluation:
    ratio = float(config.get("backtest", {}).get("train_ratio", 0.7))
    sd = split_date(data, ratio)
    train_end = sd - pd.Timedelta(days=1)

    full = run_backtest(data, config)
    train = run_backtest(data, config, end=train_end)
    test = run_backtest(data, config, start=sd)
    bh = {"전체": buy_and_hold(data, config), "학습": buy_and_hold(data, config, end=train_end),
          "검증": buy_and_hold(data, config, start=sd)}

    periods = pd.DataFrame([period_row("전체", full, bh["전체"]), period_row("학습", train, bh["학습"]),
                            period_row("검증", test, bh["검증"])])
    rep = make_report(full)
    crit = config.get("pass_criteria", {})
    ok_test, fails_test = evaluate_pass(compute_metrics(test), {"max_drawdown": crit.get("max_drawdown")})
    rep.failures += [f"[검증 구간] {f}" for f in fails_test]
    rep.passed = rep.passed and ok_test
    return Evaluation(full, train, test, sd, bh, periods, yearly_table(full, bh["전체"]), rep)


# ---------------------------------------------------------------- 출력
def format_tables(ev: Evaluation) -> str:
    p = ev.periods
    pct = lambda v: "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:+.1%}"
    lines = ["[구간별 성과]  (학습/검증은 각각 초기 자본으로 새로 시작)",
             f"{'구간':<4} {'기간':<23} {'수익률':>8} {'연환산':>8} {'MDD':>7} {'거래':>4} {'승률':>6}"
             f" | {'BH수익률':>8} {'BH MDD':>7} {'초과':>8}"]
    for r in p.to_dict("records"):
        lines.append(f"{r['구간']:<4} {r['시작']}~{r['끝']} {pct(r['누적수익률']):>8} {pct(r['연환산']):>8}"
                     f" {r['MDD']:>7.1%} {r['거래수']:>4} {'n/a' if math.isnan(r['승률']) else format(r['승률'], '.0%'):>6}"
                     f" | {pct(r['BH누적수익률']):>8} {r['BH_MDD']:>7.1%} {pct(r['초과수익률']):>8}")
    lines += ["", "[연도별 성과]  (전체 구간 백테스트 기준, 수익률은 평가액 기준 / 실현손익은 그해 청산 거래 합)",
              f"{'연도':<5} {'수익률':>8} {'MDD':>7} {'청산':>4} {'승률':>6} {'실현손익(원)':>10} | {'BH수익률':>8} {'초과':>8}"]
    for r in ev.yearly.to_dict("records"):
        wr = "n/a" if math.isnan(r["승률"]) else f"{r['승률']:.0%}"
        lines.append(f"{r['연도']:<5} {pct(r['수익률']):>8} {r['MDD']:>7.1%} {r['청산거래']:>4} {wr:>6}"
                     f" {r['손익']:>12,.0f} | {pct(r['BH수익률']):>8} {pct(r['초과수익률']):>8}")
    return "\n".join(lines)


def save_evaluation(ev: Evaluation, out_dir: str | Path, title: str = "") -> dict[str, Path]:
    from backtest.report import save_outputs
    out = Path(out_dir)
    paths = save_outputs(ev.full, ev.report, out, title)       # 전체 구간 거래 내역/차트 등
    enc = "utf-8-sig"
    paths["periods"] = out / "periods.csv"
    paths["yearly"] = out / "yearly.csv"
    ev.periods.to_csv(paths["periods"], index=False, encoding=enc)
    ev.yearly.to_csv(paths["yearly"], index=False, encoding=enc)
    for name, res in (("train", ev.train), ("test", ev.test)):
        p = out / f"trades_{name}.csv"
        res.trades.to_csv(p, index=False, encoding=enc)
        paths[f"trades_{name}"] = p
    text = (title + "\n\n" if title else "") + ev.report.summary() + "\n\n" + format_tables(ev) + "\n"
    paths["summary"].write_text(text, encoding="utf-8")
    plot_evaluation(ev, paths["chart"], title)
    return paths


def plot_evaluation(ev: Evaluation, path, title: str = "") -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from backtest.report import _set_korean_font
    _set_korean_font(plt)

    eq, bh = ev.full.equity["equity"], ev.bh["전체"]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    ax1.plot(eq.index, eq.values, color="#2563eb", lw=1.4, label="전략 총자산")
    ax1.plot(bh.index, bh.values, color="#f59e0b", lw=1.1, alpha=0.9, label="단순 보유(동일 비중)")
    ax1.axhline(ev.full.initial_capital, color="#9ca3af", lw=0.8, ls="--", label="초기 자본")
    for ax in (ax1, ax2):
        ax.axvline(ev.split_date, color="#6b7280", lw=1, ls=":")
        ax.grid(alpha=0.25)
    ax1.text(ev.split_date, 0.97, "  검증 구간 →", va="top", fontsize=8, color="#4b5563",
             transform=ax1.get_xaxis_transform())
    ax1.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax1.set_ylabel("원")
    ax1.legend(loc="best", fontsize=8, framealpha=0.85)
    ax1.set_title(title or "자산 곡선")
    ax2.fill_between(eq.index, -drawdown_series(eq).values * 100, 0, color="#2563eb", alpha=0.3, lw=0, label="전략")
    ax2.plot(bh.index, -drawdown_series(bh).values * 100, color="#f59e0b", lw=0.8, label="단순 보유")
    ax2.set_ylabel("낙폭 %")
    ax2.legend(loc="lower left", fontsize=7, frameon=False)
    fig.tight_layout()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path
