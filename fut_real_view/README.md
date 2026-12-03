# fut_real_view — LS증권 실계좌 해외선물 조회 (조회 전용)

LS증권 **실계좌**의 해외선물 계좌번호, 통화별 예수금·평가자산·주문가능금액·손익, 보유 포지션을 보여줍니다.
**주문 기능은 없습니다** (조회 TR `CIDBQ01500`, `CIDBQ03000`만 호출, 테스트로 확인).

## 준비 (처음 한 번)
1. LS증권 Open API 포털에서 **실투자** 앱키·시크릿 발급 (해외선물 계좌가 연결돼 있어야 함). 모의투자 키와는 다른 키입니다.
2. `.env.example` 을 `.env` 로 복사하고 `APPKEY_FUTURE_REAL`, `APPSECRET_FUTURE_REAL` 입력.
   **채팅에 붙여넣지 마세요.** `.env`는 git에서 제외됩니다.
3. 모의 키(fut_tg_bot, hk_futures_paper 의 `APPKEY_FUTURE_FAKE`)와 같은 값이면 실행하지 않습니다.

## 실행 (PowerShell)
```powershell
cd C:\trading\fut_real_view
..\fut_tg_bot\.venv\Scripts\python real_view.py                 # 계좌번호 끝 4자리만
..\fut_tg_bot\.venv\Scripts\python real_view.py --show-account  # 계좌번호 전체
..\fut_tg_bot\.venv\Scripts\python -m pytest -q                 # 테스트 (네트워크 없음)
```

- 장 시간 외에는 LS가 잔고를 비워서 돌려줄 때가 있습니다 (모의에서 확인됨).
- 실서버(`paper_trading=False`)로 로그인합니다. 조회만 하므로 계좌에 변화는 없습니다.
