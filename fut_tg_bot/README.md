# fut_tg_bot — 해외선물 모의투자 텔레그램 봇 (NSNDbot / @Ehrhart_bot)

텔레그램으로 계좌 상태를 받고, 수동으로 매수/매도(지정가, 최대 1계약)를 하는 봇입니다.
LS증권 **해외선물 모의투자** 전용입니다. 계획서: `C:\trading\PLAN_1123_fut_tg_bot.md`

## 처음 한 번 준비
1. 텔레그램에서 @BotFather → NSNDbot(@Ehrhart_bot)의 토큰 확인
2. 텔레그램에서 @Ehrhart_bot 에게 아무 메시지(예: `/start`)를 먼저 보낸다
3. 내 채팅 ID 확인: 브라우저에서 `https://api.telegram.org/bot<토큰>/getUpdates` 를 열어 `"chat":{"id":숫자` 의 숫자
4. `.env.example` 을 `.env` 로 복사하고 값 입력 (**채팅에 붙여넣지 말 것**)

## 실행 (PowerShell)
```powershell
cd C:\trading\fut_tg_bot
.venv\Scripts\python main.py check   # 연결 확인만 (주문 없음)
.venv\Scripts\python main.py         # 봇 실행, 끄려면 Ctrl+C
.venv\Scripts\python -m pytest -q    # 테스트
```

## 텔레그램 명령
| 명령 | 하는 일 |
|---|---|
| `/status` | 평가자산·예수금·주문가능·평가손익·오늘 수익률·보유·미체결·봇 상태 |
| `/buy 종목 수량` | 지정가 매수 준비 (현재가 +2틱) → `/yes` 로 전송 |
| `/sell 종목 수량` | 지정가 매도 준비 (현재가 −2틱). 매수 보유 중이면 청산, 없으면 신규 매도 |
| `/yes` / `/no` | 60초 안에 전송 / 취소 |
| `/exit 종목 손절% 익절%` | 손절·익절 자동 청산 설정 (예: `/exit HMHZ26 5 10`) |
| `/exit` / `/exit 종목 off` | 설정 보기 / 해제 |
| `/help` | 명령 목록 |

자동 알림: 봇 시작·종료, 주문 접수/거부, 체결, 손절·익절 도달, 매 정시 정기 보고, LS 조회 3회 연속 실패(🚨)와 복구(✅).

## 손절·익절 (`exits.py`)
- 기준가는 LS 보유 **평균가**. 매수 보유: 현재가 ≤ 평균가×(1−손절%) → 손절, ≥ 평균가×(1+익절%) → 익절. 매도 보유는 반대.
- 15초마다 현재가 확인. 닿으면 **`/yes` 확인 없이** 보유 전량을 청산 지정가로 보냄 (매도 청산 −2틱, 매수 청산 +2틱).
  `DRY_RUN=true`면 기록·알림만 하고 보내지 않음.
- 보유가 없으면 주문하지 않음 (신규 포지션이 생기지 않음). 청산 미체결이 있으면 다시 보내지 않음.
- 거부되면 60초마다 다시 시도 (거부 알림은 처음 한 번만). 지정가가 안 맞아 미체결로 남으면 자동 정정하지 않음.
- 설정은 `data/exits.json`에 저장돼 재시작해도 유지. 보유가 3회 연속 0이면 자동 해제. 보유 전에 걸어 두면 보유가 생길 때부터 감시.
- 봇이 꺼져 있거나 PC가 절전이면 감시하지 않음.

## 안전장치
- `DRY_RUN=true`(기본)에서는 주문을 **보내지 않고** 기록만 합니다. 모의 주문을 넣으려면 `.env`에서 `DRY_RUN=false`.
- 모의투자 키 변수만 읽고 `paper_trading=True` 고정. 다른 폴더 `.env`의 실거래 키와 같으면 실행 중단.
- 등록된 `TELEGRAM_CHAT_ID` 외의 명령은 무시. 켜기 전에 쌓인 메시지·60초 지난 메시지는 실행하지 않음.
- 최대 1계약 (주문 1건 + 보유·미체결 합계). 전송 직전 보유·미체결 재조회. 응답 없으면 30초간 그 종목 주문 막음.

## 로그
`logs/bot_YYYYMMDD.log` — 한 줄 = 한 사건 (`START LOGIN TELEGRAM BAL CMD ORDER FILL EXIT ERROR STOP`).
최근 7일(오늘 포함)만 보관, 켤 때와 자정에 자동 삭제. 키·토큰·채팅ID는 `***` 로 가립니다.

## 파일
| 파일 | 역할 |
|---|---|
| `main.py` | 실행 시작점 (`run` / `check`) |
| `config.py` | `.env` 읽기, 안전장치 |
| `botlog.py` | 로그 (날짜별, 7일 보관, 비밀값 가림) |
| `ls_api.py` | LS 호출 전부 (CIDBQ03000, CIDBQ01500, o3105, CIDBQ01800, CIDBT00100) |
| `telegram_api.py` | 텔레그램 호출 전부 |
| `status.py` | 상태 문장, 오늘 수익률 (`data/day_start.json`) |
| `orders.py` | 주문 준비·확인·전송·체결 추적, 자동 청산 전송(`close_now`) |
| `exits.py` | 손절·익절 규칙 저장·감시 |
| `commands.py` | 명령 해석 |
| `bot.py` | 루프 (알림·정기보고·체결 확인) |
