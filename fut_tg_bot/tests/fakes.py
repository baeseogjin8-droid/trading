"""테스트용 가짜 LS 객체 (네트워크 없음). 실제 라이브러리 체인 ls.overseas_futureoption().accno().TR(body=).req() 흉내."""
from __future__ import annotations

from types import SimpleNamespace as NS


def resp(block=None, block2=None, status=200, rsp_cd="00000", rsp_msg="정상", error_msg=None):
    return NS(block=block, block2=block2, status_code=status, rsp_cd=rsp_cd, rsp_msg=rsp_msg, error_msg=error_msg)


def bal_row(asset=50000.0, dps=50000.0, able=41200.0, pnl=0.0, lq=0.0, cur="TOT(USD)"):
    return NS(CrcyObjCode=cur, EvalAssetAmt=asset, OvrsFutsDps=dps, AbrdFutsOrdAbleAmt=able,
              AbrdFutsEvalPnlAmt=pnl, AbrdFutsLqdtPnlAmt=lq)


def pos_row(sym="HSIZ26", side="2", qty=1, avg=25400, now=25464, pnl=320.0, name="Hang Seng Dec26"):
    return NS(IsuCodeVal=sym, IsuNm=name, BnsTpCode=side, BalQty=qty, PchsPrc=avg, OvrsDrvtNowPrc=now,
              AbrdFutsEvalPnlAmt=pnl)


def ord_row(no="0000123", sym="HSIZ26", side="2", qty=1, price=25466, exec_qty=0, exec_price=0.0,
            unfilled=1, canc=0, rjt=0, status="접수"):
    return NS(OvrsFutsOrdNo=no, IsuCodeVal=sym, BnsTpCode=side, OrdQty=qty, OvrsDrvtOrdPrc=price, ExecQty=exec_qty,
              AbrdFutsExecPrc=exec_price, UnercQty=unfilled, CancQty=canc, RjtQty=rjt, TpCodeNm=status)


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def req(self):
        r = self.fn()
        if isinstance(r, Exception):
            raise r
        return r


class FakeLS:
    """responses: TR이름 → 응답 또는 (body→응답) 함수. calls에 (TR, body) 기록."""

    def __init__(self, **responses):
        self.responses = responses
        self.calls = []
        self.login_ok = True

    def login(self, appkey, appsecretkey, paper_trading):
        self.calls.append(("login", paper_trading))
        return self.login_ok

    def overseas_futureoption(self):
        return self

    def accno(self):
        return self

    def market(self):
        return self

    def order(self):
        return self

    def __getattr__(self, name):
        if name.startswith(("CIDB", "o3")):
            def tr(body):
                self.calls.append((name, body))
                r = self.responses.get(name)
                return _Req(lambda: r(body) if callable(r) else r)
            return tr
        raise AttributeError(name)
