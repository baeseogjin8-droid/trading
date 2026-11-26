"""LS증권 해외선물 호출은 이 파일에서만 한다 (programgarden-finance, 로컬 예제 호출 패턴).

TR (필드는 programgarden-finance 3.0.0 blocks.py 기준)
- CIDBQ03000 예수금/잔고: OvrsFutsDps, EvalAssetAmt, AbrdFutsOrdAbleAmt, AbrdFutsEvalPnlAmt, AbrdFutsLqdtPnlAmt
- CIDBQ01500 미결제잔고: IsuCodeVal, IsuNm, BnsTpCode('1'매도/'2'매수), BalQty, PchsPrc, OvrsDrvtNowPrc, AbrdFutsEvalPnlAmt
- o3105 현재가: TrdP(최근 체결가), UntPrc(호가단위), SymbolNm
- CIDBQ01800 주문내역: OvrsFutsOrdNo, OrdQty, ExecQty, AbrdFutsExecPrc, UnercQty, CancQty, RjtQty
- CIDBT00100 신규주문: BnsTpCode '2'=매수/'1'=매도, AbrdFutsOrdPtnCode '2'=지정가

성공 판정: error_msg 없음 + HTTP < 400. rsp_cd 하나로 판정하지 않는다
(TR마다 정상 코드가 다름 — 예: CIDBQ03000 정상 예시 '00136').
요청 속도 제한은 라이브러리가 처리하므로 여기서 따로 조절하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

BUY, SELL = "BUY", "SELL"
SIDE_TO_CODE = {BUY: "2", SELL: "1"}
CODE_TO_SIDE = {"2": BUY, "1": SELL}


class ApiError(Exception):
    def __init__(self, what: str, detail: str = ""):
        super().__init__(f"{what}: {detail}" if detail else what)
        self.what, self.detail = what, detail


@dataclass
class Balance:
    asset: float          # 평가자산
    deposit: float        # 해외선물 예수금
    orderable: float      # 주문가능금액
    eval_pnl: float       # 평가손익 (보유 포지션)
    realized_pnl: float   # 청산손익
    currency: str = "USD"


@dataclass
class Position:
    symbol: str
    name: str
    side: str             # BUY(매수 보유) / SELL(매도 보유)
    qty: float
    avg_price: float
    now_price: float
    pnl: float

    @property
    def signed_qty(self) -> float:
        return self.qty if self.side == BUY else -self.qty


@dataclass
class Quote:
    symbol: str
    name: str
    last: float           # 최근 체결가 (0이면 거래 없음)
    tick: float           # 호가 단위


@dataclass
class OrderRow:
    order_no: str
    symbol: str
    side: str
    qty: int
    price: float
    exec_qty: int
    exec_price: float
    unfilled: int
    cancelled: int = 0
    rejected: int = 0
    status: str = ""

    @property
    def open_qty_signed(self) -> int:
        """아직 체결 안 된 수량 (매수 +, 매도 -)."""
        q = max(self.unfilled, 0)
        return q if self.side == BUY else -q


@dataclass
class OrderResult:
    accepted: bool
    order_no: str = ""
    http_status: int | None = None
    rsp_cd: str = ""
    rsp_msg: str = ""
    no_response: bool = False


def _check(resp, what: str):
    if resp is None:
        raise ApiError(what, "응답 없음")
    err = getattr(resp, "error_msg", None)
    status = getattr(resp, "status_code", None)
    if err or status is None or status >= 400:
        detail = f"HTTP {status}" if status else "응답 없음"
        msg = err or getattr(resp, "rsp_msg", "") or ""
        raise ApiError(what, f"{detail} {msg}".strip())
    return resp


def is_order_accepted(resp) -> bool:
    if resp is None or getattr(resp, "error_msg", None):
        return False
    status = getattr(resp, "status_code", None)
    if status is None or status >= 400:
        return False
    b2 = getattr(resp, "block2", None)
    return bool(b2 and str(getattr(b2, "OvrsFutsOrdNo", "") or "").strip())


class LsApi:
    def __init__(self, ls=None):
        self.ls = ls

    # ------------------------------------------------------------ 로그인
    def login(self, appkey: str, appsecret: str) -> None:
        from programgarden_finance import LS
        self.ls = self.ls or LS.get_instance()
        try:
            ok = self.ls.login(appkey=appkey, appsecretkey=appsecret, paper_trading=True)  # 모의투자 고정
        except Exception as e:
            raise ApiError("로그인", type(e).__name__) from None
        if not ok:
            raise ApiError("로그인", "실패 (모의투자 키 확인)")

    def _fo(self):
        return self.ls.overseas_futureoption()

    # ------------------------------------------------------------ 조회
    def balance(self) -> Balance:
        from programgarden_finance import CIDBQ03000
        resp = _check(self._fo().accno().CIDBQ03000(body=CIDBQ03000.CIDBQ03000InBlock1(
            RecCnt=1, AcntTpCode="1", TrdDt="")).req(), "CIDBQ03000 잔고")
        rows = list(resp.block2 or [])
        if not rows:
            raise ApiError("CIDBQ03000 잔고", "데이터 없음")
        row = next((r for r in rows if "TOT" in str(r.CrcyObjCode).upper()), rows[0])
        cur = str(row.CrcyObjCode).strip()
        cur = cur[cur.find("(") + 1:cur.find(")")] if "(" in cur else (cur or "USD")
        return Balance(asset=float(row.EvalAssetAmt or 0), deposit=float(row.OvrsFutsDps or 0),
                       orderable=float(row.AbrdFutsOrdAbleAmt or 0), eval_pnl=float(row.AbrdFutsEvalPnlAmt or 0),
                       realized_pnl=float(row.AbrdFutsLqdtPnlAmt or 0), currency=cur)

    def positions(self) -> list[Position]:
        from programgarden_finance import CIDBQ01500
        resp = _check(self._fo().accno().CIDBQ01500(body=CIDBQ01500.CIDBQ01500InBlock1(
            RecCnt=1, AcntTpCode="1", FcmAcntNo="", QryDt="", BalTpCode="1")).req(), "CIDBQ01500 보유")
        out = []
        for r in resp.block2 or []:
            qty = float(r.BalQty or 0)
            sym = str(r.IsuCodeVal or "").strip()
            if qty <= 0 or not sym:
                continue
            out.append(Position(symbol=sym, name=str(r.IsuNm or "").strip(),
                                side=CODE_TO_SIDE.get(str(r.BnsTpCode).strip(), BUY), qty=qty,
                                avg_price=float(r.PchsPrc or 0), now_price=float(r.OvrsDrvtNowPrc or 0),
                                pnl=float(r.AbrdFutsEvalPnlAmt or 0)))
        return out

    def quote(self, symbol: str) -> Quote:
        from programgarden_finance import o3105
        resp = _check(self._fo().market().o3105(body=o3105.O3105InBlock(symbol=symbol)).req(),
                      f"o3105 {symbol} 현재가")
        b = resp.block
        if b is None:
            raise ApiError(f"o3105 {symbol} 현재가", "종목 없음")
        # 최근 체결가만 사용. 전일 종가(CloseP)로 대신하지 않는다.
        return Quote(symbol=symbol, name=str(b.SymbolNm or "").strip(),
                     last=float(b.TrdP or 0), tick=float(b.UntPrc or 0))

    def orders(self, symbol: str, dates: list[str]) -> list[OrderRow]:
        """해당 종목의 주문내역 (여러 날짜 합침, 주문번호 중복 제거)."""
        from programgarden_finance import CIDBQ01800
        seen: dict[str, OrderRow] = {}
        for d in dates:
            resp = _check(self._fo().accno().CIDBQ01800(body=CIDBQ01800.CIDBQ01800InBlock1(
                RecCnt=1, IsuCodeVal=symbol, OrdDt=d, ThdayTpCode="", OrdStatCode="0", BnsTpCode="0",
                QryTpCode="1", OrdPtnCode="00", OvrsDrvtFnoTpCode="F")).req(), f"CIDBQ01800 {symbol} 주문내역")
            for r in resp.block2 or []:
                no = str(r.OvrsFutsOrdNo or "").strip()
                if not no or str(r.IsuCodeVal).strip() != symbol:
                    continue
                seen[no] = OrderRow(order_no=no, symbol=symbol,
                                    side=CODE_TO_SIDE.get(str(r.BnsTpCode).strip(), BUY),
                                    qty=int(r.OrdQty or 0), price=float(r.OvrsDrvtOrdPrc or 0),
                                    exec_qty=int(r.ExecQty or 0), exec_price=float(r.AbrdFutsExecPrc or 0),
                                    unfilled=int(r.UnercQty or 0), cancelled=int(r.CancQty or 0),
                                    rejected=int(r.RjtQty or 0), status=str(r.TpCodeNm or "").strip())
        return list(seen.values())

    # ------------------------------------------------------------ 주문
    def build_order(self, symbol: str, side: str, qty: int, price: float, ord_date: str):
        from programgarden_finance import CIDBT00100
        return CIDBT00100.CIDBT00100InBlock1(
            OrdDt=ord_date, IsuCodeVal=symbol,
            FutsOrdTpCode="1",                 # 신규 (CIDBT00100은 '1'만 허용)
            BnsTpCode=SIDE_TO_CODE[side],      # '2' 매수 / '1' 매도
            AbrdFutsOrdPtnCode="2",            # 지정가
            OvrsDrvtOrdPrc=price, CndiOrdPrc=0, OrdQty=qty)

    def send_order(self, symbol: str, side: str, qty: int, price: float, ord_date: str) -> OrderResult:
        body = self.build_order(symbol, side, qty, price, ord_date)
        try:
            resp = self._fo().order().CIDBT00100(body=body).req()
        except Exception:
            return OrderResult(False, no_response=True)
        status = getattr(resp, "status_code", None) if resp is not None else None
        res = OrderResult(accepted=is_order_accepted(resp), http_status=status,
                          rsp_cd=str(getattr(resp, "rsp_cd", "") or ""),
                          rsp_msg=str(getattr(resp, "rsp_msg", "") or ""),
                          no_response=(resp is None or status is None))
        if res.accepted:
            res.order_no = str(resp.block2.OvrsFutsOrdNo).strip()
        return res
