"""LS증권 해외선물 조회는 이 파일에서만 한다 (programgarden-finance, 조회 전용·주문 없음).

- 로그인: 해외선물 모의투자 키 APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE, paper_trading=True
  (키는 fut_tg_bot/.env에서 읽고 화면·파일에 쓰지 않는다)
- o3101(gubun='1') 마스터 → ExchCd == 'HKEX' (LS 모의투자는 HKEX만 지원, programgarden README)
- o3108(gubun='0') 일봉. 2026-11-24 확인: 만기 지난 월물은 0개 → 지금 상장된 월물만 받는다.
- 성공 판정: error_msg 없음 (rsp_cd 하나로 판정하지 않음). 속도 제한은 라이브러리가 처리.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from dotenv import dotenv_values

MONTH_CODES = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}


class DataError(Exception):
    pass


def expiry_ym(row: dict) -> int:
    y = int(str(row.get("LstngYr", "0")).strip() or 0)
    y = y + 2000 if y < 100 else y
    m = str(row.get("LstngM", "")).strip().upper()
    m = MONTH_CODES.get(m, int(m) if m.isdigit() else 0)
    return y * 100 + m


def login(env_path: Path):
    from programgarden_finance import LS
    env = dotenv_values(env_path) if env_path.exists() else {}
    key = (env.get("APPKEY_FUTURE_FAKE") or "").strip()
    sec = (env.get("APPSECRET_FUTURE_FAKE") or "").strip()
    if not key or not sec:
        raise DataError(f"{env_path}에 해외선물 모의투자 키(APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE)가 없습니다.")
    ls = LS.get_instance()
    try:
        ok = ls.login(appkey=key, appsecretkey=sec, paper_trading=True)
    except Exception as e:
        raise DataError(f"로그인 오류: {type(e).__name__}") from None
    if not ok:
        raise DataError("로그인 실패 (모의투자 키 확인)")
    return ls


def _check(resp, what: str):
    if resp is None or getattr(resp, "error_msg", None):
        raise DataError(f"{what} 실패: {getattr(resp, 'error_msg', '응답 없음')}")
    return resp


def fetch_hkex(env_path: Path, today: date) -> dict:
    """{base_code: {"name", "tick", "tick_value", "currency", "contracts": {sym: {"expiry", "bars"}}}}"""
    from programgarden_finance import o3101, o3108
    ls = login(env_path)
    fo = ls.overseas_futureoption()
    m = _check(fo.market().o3101(body=o3101.O3101InBlock(gubun="1")).req(), "o3101 마스터")
    rows = [b.model_dump() for b in (m.block or []) if str(b.ExchCd).strip() == "HKEX"]
    if not rows:
        raise DataError("o3101 마스터에 HKEX 종목이 없습니다.")
    out: dict = {}
    for r in rows:
        sym, base = r["Symbol"].strip(), r["BscGdsCd"].strip()
        resp = _check(fo.chart().o3108(o3108.O3108InBlock(
            shcode=sym, gubun="0", qrycnt=500, sdate="20200101",
            edate=today.strftime("%Y%m%d"), cts_date="")).req(), f"o3108 {sym} 일봉")
        bars = sorted(({k: getattr(b, k) for k in ("date", "open", "high", "low", "close", "volume")}
                       for b in (resp.block1 or [])), key=lambda x: x["date"])
        p = out.setdefault(base, {
            "name": r["BscGdsNm"].strip() or r["SymbolNm"].split("(")[0].strip(),
            "tick": float(r["UntPrc"] or 0), "tick_value": float(r["MnChgAmt"] or 0),
            "currency": r["CrncyCd"].strip(), "contracts": {}})
        p["contracts"][sym] = {"expiry": expiry_ym(r), "bars": bars}
    return out


def load_or_fetch(env_path: Path, cache_dir: Path, today: date, refresh: bool = False) -> tuple[dict, Path]:
    cache = cache_dir / f"ls_hkex_{today:%Y%m%d}.json"
    if cache.exists() and not refresh:
        return json.loads(cache.read_text(encoding="utf-8")), cache
    data = fetch_hkex(env_path, today)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data, cache
