"""LS증권 **실계좌** 해외선물 계좌번호·잔고·보유 조회 (조회 전용 — 주문 코드 없음).

실행 (PowerShell):
  cd C:\\trading\\fut_real_view
  ..\\fut_tg_bot\\.venv\\Scripts\\python real_view.py                 # 계좌번호 가림
  ..\\fut_tg_bot\\.venv\\Scripts\\python real_view.py --show-account  # 계좌번호 전체 표시

- 키: 이 폴더 .env 의 APPKEY_FUTURE_REAL / APPSECRET_FUTURE_REAL (LS Open API '실투자' 앱키). 값은 출력하지 않는다.
- 로그인: paper_trading=False (실서버).
- 사용 TR: CIDBQ01500(미결제잔고 + 계좌번호), CIDBQ03000(통화별 예수금·평가), CIDBQ05300(예탁자산). 모두 조회 TR.
  2026-12-03 실계좌 확인: 원화 증거금만 있으면 CIDBQ03000은 '조회내역이 없습니다', CIDBQ05300에만 KRW 행이 나온다.
- 모의 키를 실수로 넣으면(다른 폴더의 APPKEY_FUTURE_FAKE 와 같으면) 실행하지 않는다.
- 성공 판정: error_msg 없음 + HTTP < 400 (rsp_cd 하나로 판정하지 않음).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
MOCK_ENV_FILES = (HERE.parent / "fut_tg_bot" / ".env", HERE.parent / "hk_futures_paper" / ".env")
MOCK_KEY_VARS = ("APPKEY_FUTURE_FAKE",)
PLACEHOLDER_HINTS = ("발급", "your", "xxx")


class ViewError(Exception):
    pass


def mask(acct: str, show: bool = False) -> str:
    a = str(acct or "").strip()
    if show or len(a) <= 4:
        return a
    return "*" * (len(a) - 4) + a[-4:]


def load_keys(env_path: Path, mock_files=MOCK_ENV_FILES) -> tuple[str, str]:
    vals = dotenv_values(env_path, encoding="utf-8-sig") if Path(env_path).exists() else {}
    key = (vals.get("APPKEY_FUTURE_REAL") or "").strip()
    sec = (vals.get("APPSECRET_FUTURE_REAL") or "").strip()
    if not key or not sec or any(h in (key + sec).lower() for h in PLACEHOLDER_HINTS):
        raise ViewError(f"{env_path} 에 실투자 키(APPKEY_FUTURE_REAL / APPSECRET_FUTURE_REAL)를 입력하세요.")
    for f in mock_files:
        f = Path(f)
        if f.exists():
            for k, v in dotenv_values(f, encoding="utf-8-sig").items():
                if k in MOCK_KEY_VARS and v and v.strip() == key:
                    raise ViewError(f"입력한 키가 모의투자 키({f.parent.name}/.env:{k})와 같습니다. "
                                    f"실투자용 앱키를 넣으세요.")
    return key, sec


def _check(resp, what: str):
    if resp is None:
        raise ViewError(f"{what}: 응답 없음")
    err = getattr(resp, "error_msg", None)
    status = getattr(resp, "status_code", None)
    if err or (status is not None and status >= 400):
        raise ViewError(f"{what}: {err or getattr(resp, 'rsp_msg', '') or f'HTTP {status}'}")
    return resp


def fetch(key: str, sec: str) -> dict:
    """실서버 로그인 후 계좌번호·보유·통화별 잔고. 조회 TR만 호출한다."""
    from programgarden_finance import LS, CIDBQ01500, CIDBQ03000, CIDBQ05300
    ls = LS.get_instance()
    try:
        ok = ls.login(appkey=key, appsecretkey=sec, paper_trading=False)
    except Exception as e:
        raise ViewError(f"로그인 오류: {type(e).__name__}") from None
    if not ok:
        raise ViewError("로그인 실패 (실투자 앱키·시크릿 확인, 해외선물 Open API 신청 여부 확인)")
    acc = ls.overseas_futureoption().accno()
    pos = _check(acc.CIDBQ01500(body=CIDBQ01500.CIDBQ01500InBlock1(
        RecCnt=1, AcntTpCode="1", FcmAcntNo="", QryDt="", BalTpCode="1")).req(), "CIDBQ01500 보유")
    bal = _check(acc.CIDBQ03000(body=CIDBQ03000.CIDBQ03000InBlock1(
        RecCnt=1, AcntTpCode="1", TrdDt="")).req(), "CIDBQ03000 잔고")
    dep = _check(acc.CIDBQ05300(body=CIDBQ05300.CIDBQ05300InBlock1(
        RecCnt=1, OvrsAcntTpCode="1", FcmAcntNo="", CrcyCode="ALL")).req(), "CIDBQ05300 예탁자산")
    b1 = getattr(pos, "block1", None)
    return {
        "account": str(getattr(b1, "AcntNo", "") or "").strip(),
        "positions": [{
            "symbol": str(r.IsuCodeVal or "").strip(), "name": str(r.IsuNm or "").strip(),
            "side": "매수" if str(r.BnsTpCode).strip() == "2" else "매도", "qty": float(r.BalQty or 0),
            "avg": float(r.PchsPrc or 0), "now": float(r.OvrsDrvtNowPrc or 0),
            "pnl": float(r.AbrdFutsEvalPnlAmt or 0)} for r in (pos.block2 or []) if float(r.BalQty or 0) > 0],
        "balances": [{
            "cur": str(r.CrcyObjCode or "").strip(), "deposit": float(r.OvrsFutsDps or 0),
            "asset": float(r.EvalAssetAmt or 0), "orderable": float(r.AbrdFutsOrdAbleAmt or 0),
            "eval_pnl": float(r.AbrdFutsEvalPnlAmt or 0), "realized": float(r.AbrdFutsLqdtPnlAmt or 0),
            "margin": float(getattr(r, "AbrdFutsCsgnMgn", 0) or 0)} for r in (bal.block2 or [])],
        "deposits": [{
            "cur": str(r.CrcyCode or "").strip(), "deposit": float(r.OvrsFutsDps or 0),
            "orderable": float(r.AbrdFutsOrdAbleAmt or 0), "withdrawable": float(r.AbrdFutsWthdwAbleAmt or 0),
            "eval_pnl": float(r.AbrdFutsEvalPnlAmt or 0), "margin": float(r.AbrdFutsCsgnMgn or 0)}
            for r in (getattr(dep, "block2", None) or [])],
    }


def n(v: float) -> str:
    s = f"{v:,.4f}".rstrip("0").rstrip(".")
    return s or "0"


def report(d: dict, show_account: bool = False) -> str:
    line = "━" * 40
    out = ["📒 LS증권 실계좌 해외선물 (조회 전용)", line,
           f"계좌번호  {mask(d['account'], show_account) or '(응답에 없음)'}", line]
    bals = [b for b in d["balances"] if b["deposit"] or b["asset"] or b["orderable"]] or d["balances"]
    if bals:
        out.append(f"{'통화':<8}{'예수금':>16}{'평가자산':>16}{'주문가능':>16}{'평가손익':>14}{'청산손익':>14}{'증거금':>14}")
        for b in bals:
            out.append(f"{b['cur']:<8}{n(b['deposit']):>16}{n(b['asset']):>16}{n(b['orderable']):>16}"
                       f"{n(b['eval_pnl']):>14}{n(b['realized']):>14}{n(b['margin']):>14}")
    else:
        out.append("통화별 잔고(CIDBQ03000) 없음")
    deps = d.get("deposits") or []
    if deps:
        out.append("예탁자산 (CIDBQ05300)")
        for b in deps:
            out.append(f" {b['cur']}  예수금 {n(b['deposit'])} · 주문가능 {n(b['orderable'])} · "
                       f"인출가능 {n(b['withdrawable'])} · 평가손익 {n(b['eval_pnl'])} · 증거금 {n(b['margin'])}")
    out.append(line)
    if d["positions"]:
        out.append(f"보유 포지션 {len(d['positions'])}개")
        for p in d["positions"]:
            out.append(f" {p['symbol']} {p['name']}  {p['side']} {p['qty']:g}계약 @{n(p['avg'])} → {n(p['now'])}"
                       f"  평가손익 {n(p['pnl'])}")
    else:
        out.append("보유 포지션 없음")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LS 실계좌 해외선물 계좌번호·잔고 조회 (주문 없음)")
    ap.add_argument("--show-account", action="store_true", help="계좌번호 전체 표시 (기본: 끝 4자리만)")
    ap.add_argument("--env", type=Path, default=HERE / ".env")
    a = ap.parse_args(argv)
    try:
        key, sec = load_keys(a.env)
        print(report(fetch(key, sec), a.show_account))
    except ViewError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
