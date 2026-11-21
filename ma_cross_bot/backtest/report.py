"""성과 지표, 통과 판정, 산출물(거래 내역 CSV, 성과표, 자산 곡선 차트). (계획서 5-4)

지표 정의:
  누적 수익률   = 최종 총자산 / 초기 자본 − 1
  연환산 수익률 = (1 + 누적)^(365.25 / 달력일수) − 1
  최대 낙폭     = max(1 − 총자산 / 직전 최고 총자산)   (일별 종가 기준)
  승률          = 순손익 > 0 인 청산 거래 비율
  손익비        = 평균 이익 / |평균 손실|              (이익 또는 손실 거래가 없으면 NaN)
  Profit factor = 총이익 / |총손실|
  평균 보유일   = 진입~청산 거래일 수 평균
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass
class Report:
    metrics: dict
    passed: bool
    failures: list[str] = field(default_factory=list)

    def summary(self) -> str:
        m = self.metrics
        pct = lambda v: "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.2%}"
        num = lambda v: "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.2f}"
        lines = [
            f"기간            {m['start']} ~ {m['end']} ({m['days']}거래일)",
            f"초기 자본       {m['initial_capital']:,.0f}원",
            f"최종 총자산     {m['final_equity']:,.0f}원",
            f"누적 수익률     {pct(m['total_return'])}",
            f"연환산 수익률   {pct(m['cagr'])}",
            f"최대 낙폭(MDD)  {pct(m['max_drawdown'])}",
            f"거래 횟수       {m['n_trades']}건 (미청산 {m['n_open']}건)",
            f"승률            {pct(m['win_rate'])}",
            f"손익비          {num(m['payoff_ratio'])}  (Profit factor {num(m['profit_factor'])})",
            f"평균 보유일     {num(m['avg_holding_days'])}거래일",
            f"총 비용         {m['total_costs']:,.0f}원",
            f"주문 {m['n_orders']}건, 거부 {m['n_rejections']}건",
            f"판정            {'통과' if self.passed else '미통과'}",
        ]
        lines += [f"  - {f}" for f in self.failures]
        return "\n".join(lines)


def max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    dd = 1 - equity / equity.cummax()
    return float(dd.max())


def drawdown_series(equity: pd.Series) -> pd.Series:
    return 1 - equity / equity.cummax()


def compute_metrics(result) -> dict:
    eq = result.equity["equity"]
    t = result.trades
    cap = result.initial_capital
    final = float(eq.iloc[-1]) if len(eq) else cap
    total = final / cap - 1
    cal_days = (eq.index[-1] - eq.index[0]).days if len(eq) > 1 else 0
    cagr = (1 + total) ** (365.25 / cal_days) - 1 if cal_days > 0 and total > -1 else float("nan")
    wins, losses = t.loc[t["pnl"] > 0, "pnl"], t.loc[t["pnl"] <= 0, "pnl"]
    n = len(t)
    return {
        "start": eq.index[0].strftime("%Y-%m-%d") if len(eq) else None,
        "end": eq.index[-1].strftime("%Y-%m-%d") if len(eq) else None,
        "days": len(eq),
        "initial_capital": cap,
        "final_equity": final,
        "total_return": total,
        "cagr": cagr,
        "max_drawdown": max_drawdown(eq),
        "n_trades": n,
        "n_open": len(result.open_positions),
        "win_rate": len(wins) / n if n else float("nan"),
        "payoff_ratio": wins.mean() / abs(losses.mean()) if len(wins) and len(losses) and losses.mean() != 0
        else float("nan"),
        "profit_factor": wins.sum() / abs(losses.sum()) if len(wins) and losses.sum() != 0 else float("nan"),
        "avg_holding_days": float(t["holding_days"].mean()) if n else float("nan"),
        "total_costs": float(t["costs"].sum()) if n else 0.0,
        "n_orders": len(result.orders),
        "n_rejections": len(result.rejections),
    }


def evaluate_pass(metrics: dict, criteria: dict) -> tuple[bool, list[str]]:
    fails = []
    mdd_lim = criteria.get("max_drawdown")
    if mdd_lim is not None and metrics["max_drawdown"] > mdd_lim:
        fails.append(f"최대 낙폭 {metrics['max_drawdown']:.2%} > 한도 {mdd_lim:.2%}")
    min_tr = criteria.get("min_trades")
    if min_tr is not None and metrics["n_trades"] < min_tr:
        fails.append(f"거래 횟수 {metrics['n_trades']}건 < 최소 {min_tr}건")
    return not fails, fails


def make_report(result) -> Report:
    m = compute_metrics(result)
    ok, fails = evaluate_pass(m, result.config.get("pass_criteria", {}))
    return Report(m, ok, fails)


def plot_equity(result, path: str | Path, title: str = "") -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _set_korean_font(plt)

    eq = result.equity["equity"]
    dd = drawdown_series(eq)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 1]})
    ax1.plot(eq.index, eq.values, color="#2563eb", lw=1.4, label="총자산")
    ax1.axhline(result.initial_capital, color="#9ca3af", lw=0.8, ls="--", label="초기 자본")
    t = result.trades
    if len(t):
        ax1.scatter(t["exit_date"], eq.reindex(t["exit_date"]).values, s=14, zorder=3,
                    c=np.where(t["pnl"] > 0, "#16a34a", "#dc2626"), label="청산(녹=이익, 적=손실)")
    ax1.set_ylabel("원")
    ax1.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax1.legend(loc="upper left", fontsize=8, frameon=False)
    ax1.set_title(title or "자산 곡선")
    ax1.grid(alpha=0.25)
    ax2.fill_between(dd.index, -dd.values * 100, 0, color="#dc2626", alpha=0.35, lw=0)
    ax2.set_ylabel("낙폭 %")
    ax2.grid(alpha=0.25)
    fig.tight_layout()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def _set_korean_font(plt) -> None:
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    for cand in ("Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR"):
        if cand in names:
            plt.rcParams["font.family"] = cand
            break
    plt.rcParams["axes.unicode_minus"] = False


def save_outputs(result, report: Report, out_dir: str | Path, title: str = "") -> dict[str, Path]:
    """거래 내역/주문/거부/자산 곡선 CSV, 성과표 텍스트, 차트 PNG를 out_dir에 저장."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "trades": out / "trades.csv", "open_positions": out / "open_positions.csv",
        "equity": out / "equity.csv", "orders": out / "orders.csv",
        "rejections": out / "rejections.csv", "summary": out / "summary.txt", "chart": out / "equity.png",
    }
    enc = "utf-8-sig"       # 엑셀에서 한글이 깨지지 않게
    result.trades.to_csv(paths["trades"], index=False, encoding=enc)
    result.open_positions.to_csv(paths["open_positions"], index=False, encoding=enc)
    result.equity.to_csv(paths["equity"], encoding=enc)
    result.orders.to_csv(paths["orders"], index=False, encoding=enc)
    result.rejections.to_csv(paths["rejections"], index=False, encoding=enc)
    paths["summary"].write_text((title + "\n\n" if title else "") + report.summary() + "\n", encoding="utf-8")
    plot_equity(result, paths["chart"], title)
    return paths
