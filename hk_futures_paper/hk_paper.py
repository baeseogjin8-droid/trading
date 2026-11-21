"""HKEX 선물 모의투자: 스크리닝 → 1계약 지정가 매수 (사용자 yes 확인 후 전송).

programgarden-finance와 로컬 예제(src/finance/example/overseas_futureoption)를 따른다.
- 로그인: 해외선물 모의투자 키 APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE, paper_trading=True
- 마스터 o3101(gubun='1') → HKEX 필터, 일봉 o3108(gubun='0'), 현재가 o3105, 주문 CIDBT00100
- 주문: 지정가(HKEX 모의투자 제약, 예제 85), 매수(BnsTpCode='2'), 1계약

안전장치
- 모의투자 키 변수만 읽는다. 실거래 키 변수(APPKEY, LS_APPKEY 등)와 값이 같으면 중단.
- 주문 내용을 보여주고 터미널에서 정확히 'yes'를 입력해야만 전송한다. (--yes 옵션 없음)
- 키 값은 화면/로그에 일부라도 출력하지 않는다.
※ LS는 실거래와 모의투자를 '앱키'로 구분한다. 모의투자 키를 넣었는지는 사용자가 확인해야 한다.

사용:
  python hk_paper.py screen          # 스크리닝 결과만 출력 (주문 없음)
  python hk_paper.py order           # 스크리닝 → 주문 내용 출력 → yes 입력 시 1계약 전송
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

import screener as sc

HERE = Path(__file__).resolve().parent
LIVE_KEY_VARS = ("APPKEY", "LS_APPKEY", "APPKEY_FUTURE", "APPKEY_REAL")
LIVE_ENV_FILES = (HERE.parent / "ma_cross_bot" / ".env",)
log = logging.getLogger("hk_paper")


class Abort(Exception):
    pass


# ---------------------------------------------------------------- 로그인
def paper_keys() -> tuple[str, str]:
    load_dotenv(HERE / ".env", override=False)
    key = os.getenv("APPKEY_FUTURE_FAKE", "").strip()
    secret = os.getenv("APPSECRET_FUTURE_FAKE", "").strip()
    if not key or not secret or "발급" in key:
        raise Abort(".env에 해외선물 모의투자 키(APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE)를 입력하세요.")
    live_values = {v: os.getenv(v, "").strip() for v in LIVE_KEY_VARS}
    for env_file in LIVE_ENV_FILES:      # 다른 프로젝트의 실거래 키 (환경변수로 내보내지 않고 값만 비교)
        if env_file.exists():
            for k, val in dotenv_values(env_file).items():
                if k in LIVE_KEY_VARS and val:
                    live_values[f"{env_file.parent.name}/.env:{k}"] = val.strip()
    for where, val in live_values.items():
        if val and val == key:
            raise Abort(f"모의투자 키가 실거래 키({where})와 같습니다. 모의투자 전용 키인지 확인하세요.")
    return key, secret


def login():
    from programgarden_finance import LS
    key, secret = paper_keys()
    ls = LS.get_instance()
    try:
        ok = ls.login(appkey=key, appsecretkey=secret, paper_trading=True)
    except Exception as e:
        raise Abort(f"로그인 실패: {type(e).__name__}") from None
    if not ok:
        raise Abort("로그인 실패 (모의투자 키 확인)")
    log.info("해외선물 모의투자 로그인 완료")
    return ls


def _check(resp, what: str):
    if resp is None or getattr(resp, "error_msg", None) or (getattr(resp, "status_code", 200) or 500) >= 400:
        raise Abort(f"{what} 실패: {getattr(resp, 'error_msg', None) or getattr(resp, 'rsp_msg', '')}")
    return resp


# ---------------------------------------------------------------- 조회
def fetch_master(ls) -> list[dict]:
    from programgarden_finance import o3101
    resp = _check(ls.overseas_futureoption().market().해외선물마스터조회(
        body=o3101.O3101InBlock(gubun="1")).req(), "o3101 마스터 조회")
    return [b.model_dump() for b in (resp.block or [])]


def fetch_daily(ls, symbol: str, days: int = 200) -> list[dict]:
    from programgarden_finance import o3108
    today = date.today()
    resp = _check(ls.overseas_futureoption().chart().o3108(o3108.O3108InBlock(
        shcode=symbol, gubun="0", qrycnt=500,   # 200일 범위를 한 번에 (MA55 계산에 충분)
        sdate=(today - timedelta(days=days)).strftime("%Y%m%d"),
        edate=today.strftime("%Y%m%d"), cts_date="")).req(), f"o3108 {symbol} 일봉")
    rows = [{"date": b.date, "close": b.close, "volume": b.volume} for b in (resp.block1 or [])]
    # 미완성 봉 방지: 오늘 날짜 봉은 제외 (장중 실행 시 진행 중인 봉)
    return [r for r in rows if str(r["date"]) < today.strftime("%Y%m%d")]


def fetch_quote(ls, symbol: str) -> tuple[float, float, str]:
    from programgarden_finance import o3105
    resp = _check(ls.overseas_futureoption().market().o3105(
        body=o3105.O3105InBlock(symbol=symbol)).req(), f"o3105 {symbol} 현재가")
    b = resp.block
    last = float(b.TrdP or 0)   # 최근 체결가만 사용. CloseP(전일종가)로 대체하지 않는다.
    return last, float(b.UntPrc or 0), f"{b.DlStrtTm}-{b.DlEndTm}"


def existing_exposure(ls, symbol: str) -> list[str]:
    """이미 보유 중이거나 오늘 낸 주문이 있으면 그 내용을 돌려준다. 조회 실패 시 Abort (안전하게 중단)."""
    from programgarden_finance import CIDBQ01500, CIDBQ01800
    today = datetime.now().strftime("%Y%m%d")
    found = []
    pos = _check(ls.overseas_futureoption().accno().CIDBQ01500(body=CIDBQ01500.CIDBQ01500InBlock1(
        RecCnt=1, AcntTpCode="1", FcmAcntNo="", QryDt=today, BalTpCode="1")).req(), "CIDBQ01500 미결제잔고 조회")
    for r in pos.block2 or []:
        if str(r.IsuCodeVal).strip() == symbol and float(r.BalQty or 0) > 0:
            found.append(f"보유 {r.BalQty:g}계약")
    orders = _check(ls.overseas_futureoption().accno().CIDBQ01800(body=CIDBQ01800.CIDBQ01800InBlock1(
        RecCnt=1, IsuCodeVal=symbol, OrdDt=today, ThdayTpCode="", OrdStatCode="0", BnsTpCode="0",
        QryTpCode="1", OrdPtnCode="00", OvrsDrvtFnoTpCode="F")).req(), "CIDBQ01800 주문내역 조회")
    for r in orders.block2 or []:
        if str(r.IsuCodeVal).strip() == symbol and str(r.TpCodeNm).strip() != "취소":
            found.append(f"오늘 주문 {r.OvrsFutsOrdNo} ({r.BnsTpNm} {r.TpCodeNm})")
    return found


# ---------------------------------------------------------------- 실행
def run_screen(ls, min_avg_volume: float, top_n: int):
    contracts = sc.nearest_per_product(sc.hkex_contracts(fetch_master(ls), date.today()))
    log.info("HKEX 후보 월물 %d개 일봉 조회 (초당 1건, 약 %d초)", len(contracts), len(contracts))
    metrics = []
    for c in contracts:
        try:
            metrics.append(sc.compute_metrics(c, fetch_daily(ls, c.symbol), today=date.today()))
        except Abort as e:
            m = sc.Metrics(c.symbol, c.name, c.base_code, 0)
            m.reasons.append(str(e))
            metrics.append(m)
    reps, chosen = sc.screen(metrics, min_avg_volume, top_n)
    print_table(reps, chosen)
    save_csv(reps)
    return reps, chosen


def print_table(reps, chosen):
    print(f"\n{'종목':10} {'20일평균량':>10} {'종가':>12} {'MA20':>12} {'MA55':>12} {'20일수익률':>9}  판정")
    for m in reps:
        f = lambda v: f"{v:,.2f}" if v is not None else "-"
        mark = "★선택" if m is chosen else ("통과" if m.liquid and m.trend_up else ", ".join(m.reasons))
        ret = f"{m.ret * 100:+.2f}%" if m.ret is not None else "-"
        print(f"{m.symbol:10} {m.avg_volume:>10,.0f} {f(m.close):>12} {f(m.ma_short):>12} "
              f"{f(m.ma_long):>12} {ret:>9}  {mark}  {m.name}")


def save_csv(reps):
    out = HERE / "output"
    out.mkdir(exist_ok=True)
    p = out / f"screen_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "name", "avg_volume20", "close", "ma20", "ma55", "ret20", "liquid", "trend_up", "reasons"])
        for m in reps:
            w.writerow([m.symbol, m.name, round(m.avg_volume), m.close, m.ma_short, m.ma_long, m.ret,
                        m.liquid, m.trend_up, "; ".join(m.reasons)])
    log.info("스크리닝 결과 저장: %s", p)


def build_order(symbol: str, price: float):
    from programgarden_finance import CIDBT00100
    return CIDBT00100.CIDBT00100InBlock1(
        OrdDt=datetime.now().strftime("%Y%m%d"), IsuCodeVal=symbol,
        FutsOrdTpCode="1",        # 신규
        BnsTpCode="2",            # 매수
        AbrdFutsOrdPtnCode="2",   # 지정가 (HKEX 모의투자 제약)
        OvrsDrvtOrdPrc=price, CndiOrdPrc=0, OrdQty=1)


def is_order_accepted(resp) -> bool:
    if resp is None or getattr(resp, "error_msg", None) is not None:
        return False
    if (getattr(resp, "status_code", None) or 500) >= 400:
        return False
    b2 = getattr(resp, "block2", None)
    return bool(b2 and str(getattr(b2, "OvrsFutsOrdNo", "")).strip())


def run_order(ls, chosen, ticks: int, ask=input) -> int:
    # 1계약만: 이미 보유/주문이 있으면 새 주문을 내지 않는다 (재실행·응답 지연 시 중복 방지)
    exposure = existing_exposure(ls, chosen.symbol)
    if exposure:
        print(f"{chosen.symbol}에 이미 {', '.join(exposure)}이(가) 있어 새 주문을 보내지 않습니다.")
        return 1
    last, tick, hours = fetch_quote(ls, chosen.symbol)
    if last <= 0:
        raise Abort(f"{chosen.symbol} 최근 체결가가 없습니다(장 시작 전/거래 없음). 장중에 다시 실행하세요.")
    price = sc.limit_price(last, tick, ticks, buy=True)
    body = build_order(chosen.symbol, price)
    print("\n=== 모의투자 주문 (전송 전 확인) ===")
    print(f"  종목      : {chosen.symbol} {chosen.name}")
    print(f"  방향/수량 : 매수 1계약 (신규)")
    print(f"  주문유형  : 지정가 {price} (최근 체결가 {last} + {ticks}틱, 틱={tick})")
    print(f"  거래시간  : {hours}")
    print("  ※ 모의투자 키로 로그인한 상태입니다. 실거래 키가 아닌지 다시 확인하세요.")
    if ask("전송하려면 yes 입력: ").strip() != "yes":
        print("취소했습니다. 주문을 보내지 않았습니다.")
        return 1
    resp = ls.overseas_futureoption().order().CIDBT00100(body=body).req()
    print(f"응답: HTTP {getattr(resp, 'status_code', None)} [{resp.rsp_cd}] {resp.rsp_msg}")
    if is_order_accepted(resp):
        print(f"주문 접수: 주문번호 {resp.block2.OvrsFutsOrdNo} (체결 여부는 모의투자 HTS/CIDBQ01800으로 확인)")
        return 0
    if getattr(resp, "status_code", None) is None:
        print("응답을 받지 못했습니다. 주문이 실제로 들어갔을 수 있으니 HTS 주문내역을 먼저 확인하세요. "
              "(다시 실행해도 오늘 주문이 있으면 자동으로 막습니다)")
    else:
        print("주문이 접수되지 않았습니다. 위 응답 코드를 확인하세요.")
    return 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="HKEX 선물 모의투자 스크리닝 + 1계약 지정가 매수")
    p.add_argument("command", choices=["screen", "order"])
    p.add_argument("--min-avg-volume", type=float, default=1000, help="20일 평균 거래량 하한 (계약)")
    p.add_argument("--top-n", type=int, default=5, help="거래량 상위 몇 개 상품까지 볼지")
    p.add_argument("--ticks", type=int, default=2, help="매수 지정가 = 최근 체결가 + n틱")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        ls = login()
        _, chosen = run_screen(ls, a.min_avg_volume, a.top_n)
        if chosen is None:
            print("\n조건을 만족하는 상품이 없습니다. 주문하지 않습니다.")
            return 0
        print(f"\n선택: {chosen.symbol} {chosen.name} (20일 수익률 {chosen.ret * 100:+.2f}%)")
        if a.command == "screen":
            return 0
        return run_order(ls, chosen, a.ticks)
    except Abort as e:
        log.error("%s", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
