"""LS증권 Open API 클라이언트 — programgarden-finance 라이브러리 래퍼.

LS증권 호출은 이 모듈 하나에서만 한다. (계획서 2장 원칙 5)
내부 구현은 사용자 지정 표준인 programgarden-finance(finance_guide.md)를 사용한다.

라이브러리가 담당하는 것
- 토큰 발급, 만료 전 갱신, 토큰 무효 응답(IGW00121~126) 시 강제 재발급
- 일시 오류(HTTP 408/425/429/5xx, IGW00201 호출 한도 초과) 대기 후 재시도
- TR별 초당 호출 제한(on_rate_limit="wait")

이 모듈이 더하는 것
- 일봉 조회(t8451) 연속 조회 + 중간 실패 감지 (라이브러리는 중간 실패 시 조용히 일부만 반환)
- t8451 호출 제한을 공식 문서 값(초당 1건)으로 고정 (라이브러리 기본값은 초당 3건)
- DRY_RUN=true일 때 주문 TR 차단 (계획서 2장 원칙 1)

공식 문서(openapi.ls-sec.co.kr, 2026-11-18 확인)
- t8451 (통합)주식챠트(일주월년) API용: /stock/chart, 초당 1건, qrycnt 최대 500(비압축),
  sujung=Y 수정주가, exchgubun K=KRX / N=NXT / U=통합, 연속 조회는 cts_date
"""
from __future__ import annotations

import logging
from typing import Any

from programgarden_finance import LS
from programgarden_finance.ls.korea_stock.chart.t8451.blocks import T8451InBlock
from programgarden_finance.ls.models import SetupOptions
from programgarden_finance.ls.status import RequestStatus

log = logging.getLogger(__name__)

T8451_PER_SEC = 1            # 공식 문서 초당 전송 건수
T8451_MAX_ROWS = 500         # 비압축 최대 요청 건수
DAILY_ROW_FIELDS = ("date", "open", "high", "low", "close", "jdiff_vol", "value")

# 조회 성공 코드. 주문 TR은 매수 "00040" / 매도 "00039"를 쓴다. (finance_guide.md 응답 코드 참조)
QUERY_SUCCESS_CODE = "00000"
ORDER_SUCCESS_CODES = {"buy": "00040", "sell": "00039"}
RATE_LIMIT_CODE = "IGW00201"

# 주문 TR. DRY_RUN=true이면 어떤 경우에도 호출하지 않는다.
ORDER_TRS = frozenset({
    "CSPAT00601", "CSPAT00701", "CSPAT00801",                # 국내주식 주문/정정/취소
    "CFOAT00100", "CFOAT00200", "CFOAT00300",                # 선물옵션
    "CCENT00100", "CCENT00200", "CCENT00300",                # 야간파생
    "CIDBT00100", "CIDBT00900", "CIDBT01000",                # 해외선물
    "COSAT00301", "COSAT00311", "COSMT00300", "COSAT00400",  # 해외주식
})


class LSAPIError(Exception):
    def __init__(self, message: str, status: int | None = None,
                 rsp_cd: str | None = None, rsp_msg: str | None = None):
        super().__init__(message)
        self.status, self.rsp_cd, self.rsp_msg = status, rsp_cd, rsp_msg


class LSAuthError(LSAPIError):
    pass


class DryRunBlocked(Exception):
    """DRY_RUN=true 상태에서 주문 TR을 호출하려 할 때."""


def ensure_order_allowed(tr_cd: str, dry_run: bool) -> None:
    """주문 TR 호출 전에 반드시 거친다. (5단계 실행에서 사용)"""
    if tr_cd in ORDER_TRS and dry_run:
        raise DryRunBlocked(f"DRY_RUN=true: 주문 TR {tr_cd} 호출이 차단되었습니다.")


class LSClient:
    def __init__(self, appkey: str, appsecret: str, *, dry_run: bool = True,
                 paper_trading: bool = False, ls: Any | None = None):
        if not appkey or not appsecret:
            raise ValueError("LS_APPKEY / LS_APPSECRETKEY가 비어 있습니다. .env를 확인하세요.")
        self._appkey = appkey
        self._appsecret = appsecret
        self.dry_run = dry_run
        self.paper_trading = paper_trading
        self._ls = ls if ls is not None else LS()
        self._logged_in = False

    def __repr__(self) -> str:   # 키/토큰을 노출하지 않는다
        return f"LSClient(dry_run={self.dry_run}, paper_trading={self.paper_trading}, " \
               f"logged_in={self._logged_in})"

    # ------------------------------------------------------------ 로그인
    def login(self) -> None:
        if self._logged_in:
            return
        try:
            ok = self._ls.login(appkey=self._appkey, appsecretkey=self._appsecret,
                                paper_trading=self.paper_trading)
        except Exception as e:   # LoginException, AppKeyException 등
            raise LSAuthError(f"LS 로그인 실패: {type(e).__name__}") from None
        if not ok:
            raise LSAuthError("LS 로그인 실패 (토큰 발급 거부 — 앱키/시크릿키 확인)")
        self._logged_in = True
        log.info("LS 로그인 완료 (모의투자=%s)", self.paper_trading)

    # ------------------------------------------------------------ 일봉
    def daily_chart(self, code: str, sdate: str, edate: str, *, adjusted: bool = True,
                    exchange: str = "K", qrycnt: int = T8451_MAX_ROWS,
                    continuous: bool = True) -> list[dict]:
        """t8451 일봉을 받아 OutBlock1 레코드(dict) 목록으로 반환한다.

        sdate/edate: 'YYYYMMDD' (sdate 빈 값이면 edate부터 qrycnt건)
        exchange: 'K' KRX(기본) / 'N' NXT / 'U' 통합
        continuous: True면 연속 조회로 끝까지 받는다. 중간에 실패하면 LSAPIError.
        """
        self.login()
        body = T8451InBlock(shcode=code, gubun="2", qrycnt=qrycnt, sdate=sdate, edate=edate,
                            cts_date="", comp_yn="N", sujung="Y" if adjusted else "N",
                            exchgubun=exchange)
        options = SetupOptions(rate_limit_count=T8451_PER_SEC, rate_limit_seconds=1,
                               on_rate_limit="wait", rate_limit_key="t8451")
        tr = self._ls.korea_stock().chart().t8451(body=body, options=options)

        if continuous:
            failures: list[Any] = []

            def on_status(resp, status):
                if status == RequestStatus.FAIL:
                    failures.append(resp)

            pages = tr.occurs_req(callback=on_status, delay=1)
            if failures:
                bad = next((r for r in failures if r is not None), None)
                raise _to_error(f"t8451 {code} 연속 조회 중 실패 ({len(pages)}페이지 수신 후)", bad)
        else:
            pages = [tr.req()]

        if not pages:
            raise LSAPIError(f"t8451 {code} 응답 없음")
        first = pages[0]
        if _is_error(first):
            raise _to_error(f"t8451 {code} 조회 실패", first)

        rows: list[dict] = []
        for p in pages:
            for r in p.block1 or []:
                d = r.model_dump()
                rows.append({k: d[k] for k in DAILY_ROW_FIELDS})
        log.info("t8451 %s %d페이지 %d행 수신 (%s~%s, 수정주가=%s, 거래소=%s)",
                 code, len(pages), len(rows), sdate or "-", edate, adjusted, exchange)
        return rows


def _is_error(resp) -> bool:
    if resp is None or getattr(resp, "error_msg", None) is not None:
        return True
    status = getattr(resp, "status_code", None)
    if status is None or status >= 400:
        return True
    rsp_cd = str(getattr(resp, "rsp_cd", "") or "")
    return rsp_cd not in ("", QUERY_SUCCESS_CODE)


def _to_error(prefix: str, resp) -> LSAPIError:
    if resp is None:
        return LSAPIError(prefix)
    status = getattr(resp, "status_code", None)
    rsp_cd = getattr(resp, "rsp_cd", None)
    rsp_msg = getattr(resp, "rsp_msg", None)
    detail = getattr(resp, "error_msg", None) or f"HTTP {status} {rsp_cd} {rsp_msg}"
    return LSAPIError(f"{prefix}: {detail}", status, rsp_cd, rsp_msg)
