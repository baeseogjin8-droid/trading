"""명령줄 진입점: 설정 로드, 로깅 설정, 하위 명령 실행.

설정은 여기서 한 번 읽어 각 단계 모듈에 dict로 넘긴다. (모듈은 파일을 직접 읽지 않는다)
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
REQUIRED_SECTIONS = ("universe", "data", "strategy", "risk", "backtest", "pass_criteria")

log = logging.getLogger("ma_cross_bot")


# ---------------------------------------------------------------- 설정
class ConfigError(Exception):
    pass


def load_config(path: str | Path) -> dict:
    """config.yaml을 읽고 필수 항목을 검사한다. 상대 경로는 설정 파일 위치 기준으로 바꾼다."""
    path = Path(path)
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else PROJECT_DIR / path
    if not path.exists():
        raise ConfigError(f"설정 파일이 없습니다: {path}")

    with path.open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    missing = [k for k in REQUIRED_SECTIONS if k not in cfg]
    if missing:
        raise ConfigError(f"config.yaml에 필수 항목이 없습니다: {', '.join(missing)}")
    if not isinstance(cfg["universe"], list) or not cfg["universe"]:
        raise ConfigError("universe는 종목코드 목록이어야 합니다.")
    cfg["universe"] = [str(c).zfill(6) for c in cfg["universe"]]

    s = cfg["strategy"]
    if s.get("short_window", 0) >= s.get("long_window", 0):
        raise ConfigError("strategy.short_window는 long_window보다 작아야 합니다.")

    base = path.parent
    cfg["data"]["cache_dir"] = str(base / cfg["data"].get("cache_dir", "data/cache"))
    lg = cfg.setdefault("logging", {})
    lg["file"] = str(base / lg.get("file", "logs/ma_cross_bot.log"))
    lg.setdefault("level", "INFO")
    return cfg


@dataclass(frozen=True)
class Secrets:
    """`.env`에서 읽은 비밀값. repr/str에 값이 드러나지 않는다."""
    appkey: str = field(default="", repr=False)
    appsecret: str = field(default="", repr=False)
    dry_run: bool = True

    @property
    def has_keys(self) -> bool:
        return bool(self.appkey) and bool(self.appsecret)

    def __repr__(self) -> str:
        return f"Secrets(appkey={'set' if self.appkey else 'missing'}, " \
               f"appsecret={'set' if self.appsecret else 'missing'}, dry_run={self.dry_run})"

    __str__ = __repr__


def parse_dry_run(value: str | None) -> bool:
    """명시적으로 'false'일 때만 False. 그 외(미설정, 오타 포함)는 모두 True."""
    return not (value is not None and value.strip().lower() == "false")


def load_secrets(env_path: str | Path | None = None) -> Secrets:
    load_dotenv(env_path or PROJECT_DIR / ".env", override=False)
    key = os.getenv("LS_APPKEY", "").strip()
    secret = os.getenv("LS_APPSECRETKEY", "").strip()
    placeholders = {"발급받은앱키", "발급받은시크릿키"}
    return Secrets(
        appkey="" if key in placeholders else key,
        appsecret="" if secret in placeholders else secret,
        dry_run=parse_dry_run(os.getenv("DRY_RUN")),
    )


# ---------------------------------------------------------------- 로깅
class RedactFilter(logging.Filter):
    """로그 메시지에 비밀값이 들어가면 *** 로 가린다. (계획서 2장 원칙 3)"""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) >= 4]

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secrets:
            msg = record.getMessage()
            for s in self.secrets:
                msg = msg.replace(s, "***")
            record.msg, record.args = msg, None
        return True


def setup_logging(level: str, log_file: str, secrets: list[str] | None = None) -> None:
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    redact = RedactFilter(secrets or [])

    console = logging.StreamHandler()
    file = logging.FileHandler(log_file, encoding="utf-8")
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in (console, file):
        h.setFormatter(fmt)
        h.addFilter(redact)
        root.addHandler(h)
    root.setLevel(level.upper())
    # 외부 라이브러리의 상세 로그(요청 URL/헤더 등) 억제
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# ---------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MA20/MA55 골든크로스 자동매매 (조회/백테스트 전용)")
    parser.add_argument("--config", default="config.yaml", help="설정 파일 경로 (기본: config.yaml)")
    parser.add_argument("--log-level", help="로그 레벨 (config.yaml의 logging.level보다 우선)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="설정과 .env 로드 상태 확인 (키 값은 출력하지 않음)")
    ls = sub.add_parser("ls-test", help="LS 로그인과 t8451 최근 일봉 5개 조회 확인 (순서 2)")
    ls.add_argument("--code", help="종목코드 (기본: universe 첫 종목)")
    fe = sub.add_parser("fetch", help="일봉 수집·정제·캐시 후 품질 보고 출력 (순서 3)")
    fe.add_argument("--code", nargs="+", help="종목코드 (기본: config.yaml의 universe 전체)")
    sg = sub.add_parser("signal", help="캐시된 일봉으로 골든/데드크로스 신호 출력 (순서 4, 조회 없음)")
    sg.add_argument("--code", nargs="+", help="종목코드 (기본: config.yaml의 universe 전체)")
    sg.add_argument("--last", type=int, default=5, help="종목별 최근 신호 개수 (기본 5)")
    bt = sub.add_parser("backtest", help="캐시된 일봉으로 백테스트 (전체/학습/검증, 연도별, 단순 보유 비교) 후 산출물 저장 (순서 6~7)")
    bt.add_argument("--code", nargs="+", help="종목코드 (기본: config.yaml의 universe 전체)")
    bt.add_argument("--sample", action="store_true",
                    help="LS 데이터 대신 합성 샘플 데이터 사용 (흐름 확인용, 실제 시세 아님)")
    bt.add_argument("--out", default="output/backtest", help="산출물 폴더 (기본: output/backtest)")
    return parser


def cmd_check(cfg: dict, secrets: Secrets) -> int:
    log.info("종목: %s", ", ".join(cfg["universe"]))
    log.info("기간: %s ~ %s", cfg["data"]["start_date"], cfg["data"].get("end_date") or "오늘")
    s = cfg["strategy"]
    log.info("전략: MA%s / MA%s (%s), 매도=%s", s["short_window"], s["long_window"], s["ma_type"], s["exit_rule"])
    log.info("비밀값: %s", secrets)
    if not secrets.has_keys:
        log.warning(".env에 LS_APPKEY / LS_APPSECRETKEY가 설정되지 않았습니다.")
    if not secrets.dry_run:
        log.warning("DRY_RUN=false 입니다. 현재 범위에는 주문 기능이 없습니다.")
    return 0


def cmd_ls_test(cfg: dict, secrets: Secrets, code: str | None) -> int:
    """로그인(토큰 발급) → t8451 최근 일봉 5개 조회. 조회 전용."""
    from data.ls_client import LSAPIError, LSClient

    if not secrets.has_keys:
        log.error(".env에 LS_APPKEY / LS_APPSECRETKEY를 먼저 입력하세요.")
        return 1
    code = (code or cfg["universe"][0]).zfill(6)
    client = LSClient(secrets.appkey, secrets.appsecret, dry_run=secrets.dry_run)
    try:
        rows = client.daily_chart(code, "", date.today().strftime("%Y%m%d"),
                                  adjusted=cfg["data"].get("adjusted_price", True),
                                  qrycnt=5, continuous=False)
    except LSAPIError as e:
        log.error("LS 호출 실패: %s", e)
        return 1
    log.info("t8451 %s 최근 일봉 %d건 (거래대금 단위 확인용으로 종가×거래량도 표시)", code, len(rows))
    for r in rows:
        log.info("  %s 시%s 고%s 저%s 종%s 량%s 대금%s (종가×량=%s)", r["date"], r["open"], r["high"],
                 r["low"], r["close"], r["jdiff_vol"], r["value"], r["close"] * r["jdiff_vol"])
    return 0 if rows else 1


def cmd_fetch(cfg: dict, secrets: Secrets, codes: list[str] | None) -> int:
    """universe 종목 일봉을 캐시에 갱신하고 품질 보고를 출력한다. 조회 전용."""
    from data.fetch_daily import update_daily
    from data.ls_client import LSAPIError, LSClient

    if not secrets.has_keys:
        log.error(".env에 LS_APPKEY / LS_APPSECRETKEY를 먼저 입력하세요.")
        return 1
    d = cfg["data"]
    codes = [c.zfill(6) for c in (codes or cfg["universe"])]
    client = LSClient(secrets.appkey, secrets.appsecret, dry_run=secrets.dry_run)
    failed = []
    for code in codes:
        try:
            df, rep = update_daily(client, code, d["start_date"], d.get("end_date"),
                                   cache_dir=d["cache_dir"], adjusted=d.get("adjusted_price", True))
        except (LSAPIError, ValueError) as e:
            log.error("%s 수집 실패: %s", code, e)
            failed.append(code)
            continue
        for line in rep.summary().splitlines():
            (log.info if rep.ok else log.warning)(line)
    if failed:
        log.error("실패 종목: %s", ", ".join(failed))
    return 1 if failed else 0


def cmd_signal(cfg: dict, codes: list[str] | None, last: int) -> int:
    """캐시 파일만 읽어 신호를 계산한다. LS 호출 없음 (먼저 fetch 필요)."""
    from data.fetch_daily import load_cache
    from strategy.ma_cross import add_signals_from_config, extract_signals

    d, s = cfg["data"], cfg["strategy"]
    codes = [c.zfill(6) for c in (codes or cfg["universe"])]
    missing = []
    for code in codes:
        df = load_cache(d["cache_dir"], code, d.get("adjusted_price", True))
        if df is None or df.empty:
            log.warning("%s 캐시가 없습니다. 먼저 'python main.py fetch --code %s'를 실행하세요.", code, code)
            missing.append(code)
            continue
        out = add_signals_from_config(df, s)
        sigs = extract_signals(out, code)
        tail = out.iloc[-1]
        log.info("[%s] %s 종가 %.0f MA%d=%.1f MA%d=%.1f, 신호 총 %d건(매수 %d/매도 %d)",
                 code, tail["date"].strftime("%Y-%m-%d"), tail["close"], s["short_window"],
                 tail["ma_short"], s["long_window"], tail["ma_long"], len(sigs),
                 int(out["buy_signal"].sum()), int(out["sell_signal"].sum()))
        for g in sigs[-last:]:
            log.info("  %s %s 종가 %.0f (MA단기 %.1f / MA장기 %.1f)", g.date.strftime("%Y-%m-%d"),
                     "매수" if g.side == "buy" else "매도", g.close, g.ma_short, g.ma_long)
    return 1 if missing else 0


def cmd_backtest(cfg: dict, codes: list[str] | None, sample: bool, out: str) -> int:
    """캐시(또는 합성 샘플)만 읽어 백테스트한다. LS 호출 없음, 주문 없음."""
    from backtest.evaluate import evaluate, format_tables, save_evaluation
    from data.fetch_daily import load_cache

    d = cfg["data"]
    codes = [c.zfill(6) for c in (codes or cfg["universe"])]
    if sample:
        from backtest.sample import make_sample_ohlcv
        data = {c: make_sample_ohlcv(c, start=d["start_date"], seed=i + 1) for i, c in enumerate(codes)}
        title = f"[합성 샘플 데이터 — 실제 시세 아님] {', '.join(codes)}"
        log.warning("합성 샘플 데이터로 실행합니다. 결과는 실제 종목 성과가 아닙니다.")
    else:
        data = {}
        for c in codes:
            df = load_cache(d["cache_dir"], c, d.get("adjusted_price", True))
            if df is None or df.empty:
                log.error("%s 캐시가 없습니다. 'python main.py fetch --code %s' 먼저 실행하거나 --sample을 쓰세요.", c, c)
                return 1
            df = df[df["date"] >= d["start_date"]]
            if d.get("end_date"):
                df = df[df["date"] <= d["end_date"]]
            data[c] = df.reset_index(drop=True)
        title = f"백테스트 {', '.join(codes)}"
    s = cfg["strategy"]
    title += f" · MA{s['short_window']}/{s['long_window']} · 매도={s['exit_rule']}"

    ev = evaluate(data, cfg)
    out_dir = Path(out) if Path(out).is_absolute() else PROJECT_DIR / out
    save_evaluation(ev, out_dir, title)
    log.info(title)
    for line in (ev.report.summary() + "\n\n" + format_tables(ev)).splitlines():
        log.info(line)
    log.info("산출물: %s (summary.txt, periods.csv, yearly.csv, trades*.csv, equity.png 등)", out_dir)
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    try:
        cfg = load_config(args.config)
    except (ConfigError, yaml.YAMLError) as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 2
    secrets = load_secrets()
    setup_logging(args.log_level or cfg["logging"]["level"], cfg["logging"]["file"],
                  [secrets.appkey, secrets.appsecret])

    if args.command == "check":
        return cmd_check(cfg, secrets)
    if args.command == "ls-test":
        return cmd_ls_test(cfg, secrets, args.code)
    if args.command == "fetch":
        return cmd_fetch(cfg, secrets, args.code)
    if args.command == "signal":
        return cmd_signal(cfg, args.code, args.last)
    if args.command == "backtest":
        return cmd_backtest(cfg, args.code, args.sample, args.out)
    log.error("'%s' 명령은 아직 구현되지 않았습니다.", args.command)
    return 1


if __name__ == "__main__":
    sys.exit(main())
