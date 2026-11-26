# 계획서 — 해외선물 모의투자 텔레그램 봇 (PLAN_1123_fut_tg_bot)

작성일: 2026-11-23 · 상태: **구현·테스트 완료 (실키 확인만 남음)**

## 요청 요약
1. 텔레그램으로 자동매매 상태를 받는다 (알림)
2. `/status` 명령 → 계좌 + 자동화 상태 응답
3. 텔레그램으로 수동 매수/매도
4. 에러·잔고·수익률을 LOG 파일에 기록
5. LOG는 핵심만, 1주일 보관 후 자동 삭제

> 용어: **모의투자** = 가짜 돈으로 실제처럼 주문해 보는 연습 계좌. **텔레그램 봇** = 텔레그램 안에서 명령을 받고 답을 보내는 자동 프로그램.

---

## 1단계. 자료 타당성 검증

| 자료 | 확인 방법 | 결과 | 근거 |
|---|---|---|---|
| 해외선물 모의투자 로그인 (`APPKEY_FUTURE_FAKE`, `paper_trading=True`) | 예제 `run_CIDBQ03000.py`, 기존 `hk_futures_paper/hk_paper.py` 대조 | ✅ | 예제·기존 코드 모두 같은 방식 |
| 실행 환경 (programgarden-finance) | 설치 확인 | ⚠️ | 시스템 Python 3.12에는 **미설치**. `ma_cross_bot/.venv`에만 3.0.0 + pytest 있음 (기존 hk 테스트 26개 이 환경에서 통과). → 새 프로젝트용 `.venv` 별도 생성 필요 |
| `/status` 계좌 조회 TR | 라이브러리 blocks.py | ✅ | `CIDBQ03000`(예수금·평가자산·평가손익·주문가능금액, USD 합계 `TOT(USD)`), `CIDBQ01500`(보유 포지션: 방향·수량·매입가·현재가·평가손익) |
| 조회 성공 판정 코드 | blocks.py 설명 | ⚠️ | CIDBQ03000 정상 예시가 `"00136"` → `rsp_cd == "00000"` 으로 판정하면 **정상을 실패로 오판**. 기존 hk 코드처럼 `error_msg`·HTTP 상태로 판정 |
| 주문 TR `CIDBT00100` 매수/매도 코드 | blocks.py | ✅ | `BnsTpCode` `'1'=매도`, `'2'=매수` (예제 run_CIDBT00100은 `'1'`=매도 주문임에 주의) |
| 주문 성공 판정 | blocks.py + 가이드 | ⚠️ | 가이드의 `00040/00039`는 **국내주식 전용**. 해외선물은 `'00000'`로 설명됨. 코드 한 개에 의존하지 않고 `error_msg 없음 + HTTP<400 + 주문번호(OvrsFutsOrdNo) 있음`으로 판정 (기존 `is_order_accepted`와 동일) |
| 주문 유형 (시장가/지정가) | blocks.py, 기존 코드 주석 | ⚠️ | 시장가 `'1'`/지정가 `'2'` 둘 다 정의됨. HKEX 모의투자는 지정가만 된다는 기존 주석(예제 85 근거)이 있음 → **지정가 기본** 권장 |
| 체결(주문이 실제로 거래됨) 알림 방법 | 예제 목록 | ✅ | 조회 방식 `CIDBQ01800`(주문내역) 주기 확인 또는 실시간 `TC1~TC3`. 1차는 단순한 **주기 조회** 권장 |
| 수익률 계산식 | 요구사항 | ❓ | 요청에 정의 없음. 아래 질문 2 참고 |
| 텔레그램 봇 토큰·채팅 ID | — | ❓ | 아직 없음(정상). 봇 생성은 사용자가 @BotFather에서 직접 → `.env`에 입력. 텔레그램 라이브러리도 미설치 → 이미 있는 `requests`로 Bot API(getUpdates/sendMessage) 직접 호출 권장(추가 설치 최소화) |
| 텔레그램 주문의 안전성 | 설계 검토 | ⚠️ | 봇 주소를 아는 **아무나** 명령을 보낼 수 있음 → 등록된 `TELEGRAM_CHAT_ID` 외 명령은 무시해야 함. 주문은 "확인 단계"(hk_paper의 `yes`와 같은 역할) 필요 |
| LOG 1주일 보관 | 파이썬 표준 `TimedRotatingFileHandler` | ⚠️ | 날짜별 파일 + 7개 보관 가능. 단 **프로그램이 켜져 있을 때만** 지움 → 시작할 때도 7일 지난 파일을 직접 정리하도록 추가 |
| 기존 코드와의 관계 | git status, 폴더 확인 | ✅ | `hk_futures_paper`(HKEX 스크리닝+1계약 매수)는 건드리지 않음. `ma_cross_bot/main.py`의 커밋 안 된 변경도 건드리지 않음 |

## 확인이 필요한 질문 (🛑)
1. 만들 위치 — 새 폴더 `C:\trading\fut_tg_bot\` (권장) / 기존 `hk_futures_paper` 안
2. 수익률 정의 — 봇 시작 시점 평가자산 대비 (권장) / 평가손익 ÷ 예수금
3. 정기 상태 알림 주기 — 1시간 (권장) / 30분 / 이벤트(체결·에러)만
4. 텔레그램 주문 방식 — 지정가 + 확인 단계 (권장) / 시장가 + 확인 단계

### 사용자 답변 (2026-11-23)
1. 위치: **새 폴더 `C:\trading\fut_tg_bot\`** (기존 코드 수정 없음)
2. 수익률: **오늘 시작 자산 대비** = 현재 평가자산 ÷ 그날 첫 조회 평가자산 − 1 (날짜 기준: 한국시간 0시)
3. 정기 알림: **1시간마다** (주문·체결·에러는 즉시)
4. 주문: **지정가 + 확인 단계** (현재가 ±2틱, `/yes` 보내야 전송)

---

## 2단계. UI 도면 (상태: ✅ 승인 2026-11-23)

추가 결정: `/sell`은 **청산·신규매도 둘 다 허용**, **최대 1계약**.

### 화면 1. 터미널 — 봇 실행
```
PS C:\trading\fut_tg_bot> .venv\Scripts\python main.py
2026-11-23 09:00:01 START 해외선물 모의투자 봇 시작 (DRY_RUN=true)
2026-11-23 09:00:02 LOGIN 모의투자 로그인 성공
2026-11-23 09:00:03 TELEGRAM 연결 확인, 명령 대기 중 (끄려면 Ctrl+C)
```
- 사용자 입력: 실행 명령 1줄. 보이는 것: 시작·로그인·연결 3줄. 키 값은 절대 안 보임.

오류 화면 (키 없음 / 텔레그램 토큰 없음)
```
2026-11-23 09:00:01 ERROR .env에 해외선물 모의투자 키(APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE)를 입력하세요.
2026-11-23 09:00:01 ERROR .env에 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID를 입력하세요.
→ 프로그램 종료 (주문 없음)
```

### 화면 2. 텔레그램 — 시작 알림
```
🤖 [모의] 봇 시작 09:00
모드: DRY_RUN (주문 실제 전송 안 함)
명령: /status /buy /sell /help
```

### 화면 3. 텔레그램 — `/status` (정상)
```
나 ▶ /status

🤖 📊 계좌 상태 [모의] 11-23 14:05
━━━━━━━━━━━━
평가자산   $50,320.00
예수금     $50,000.00
주문가능   $41,200.00
평가손익   +$320.00
오늘 수익률 +0.64%  (시작 $50,000.00)
━━━━━━━━━━━━
보유 포지션 1개
 HSIZ26 매수 1계약 @25,400 → 25,464  +$320.00
미체결 주문 0건
━━━━━━━━━━━━
⚙ 자동화: 실행 중 2시간 5분 · DRY_RUN
마지막 조회 14:05:12 · 오늘 에러 0건
```
- 사용자 입력: `/status`. 보이는 것: 돈(USD), 오늘 수익률, 보유 포지션, 미체결, 봇 상태.

빈 데이터 (보유 없음)
```
🤖 📊 계좌 상태 [모의] 11-23 14:05
평가자산 $50,000.00 · 오늘 수익률 0.00%
보유 포지션 없음 · 미체결 주문 0건
⚙ 자동화: 실행 중 · DRY_RUN
```

오류 (LS 조회 실패)
```
🤖 ⚠️ 계좌 조회 실패 (CIDBQ03000: HTTP 500)
잠시 후 /status 로 다시 시도하세요. 봇은 계속 실행 중입니다.
```

### 화면 4. 텔레그램 — 수동 매수 (확인 단계)
```
나 ▶ /buy HSIZ26 1

🤖 📝 주문 확인 [모의]
종목  HSIZ26 (Hang Seng Dec26)
방향  매수 신규 1계약
가격  지정가 25,466 (현재가 25,462 +2틱)
60초 안에 /yes 를 보내면 전송, /no 는 취소

나 ▶ /yes

🤖 ✅ 주문 접수  주문번호 0000123
HSIZ26 매수 1계약 @25,466
(체결되면 따로 알려드립니다)

🤖 🎯 체결  HSIZ26 매수 1계약 @25,466
```
DRY_RUN일 때 마지막 줄 대신: `🧪 [DRY_RUN] 실제로 전송하지 않았습니다. 주문 내용만 기록.`

`/sell`도 같은 모양. 보유 상태에 따라 방향 문구를 구분해 보여줌:
- 매수 보유 중 → `매도 1계약 (보유 매수 청산)`
- 보유 없음 → `매도 신규 1계약 (⚠ 하락에 거는 공매도 포지션)`

주문 오류 화면
```
나 ▶ /buy HSIZ26
🤖 ❓ 형식: /buy 종목코드 수량   예) /buy HSIZ26 1

나 ▶ /yes        (60초 지남)
🤖 ⌛ 확인 시간이 지나 주문을 취소했습니다. 다시 /buy 해주세요.

🤖 ❌ 주문 거부 [rsp_cd 01234] 주문가능금액 부족
🤖 ⚠️ 응답 없음 — 주문이 들어갔을 수 있습니다. /status 로 미체결을 먼저 확인하세요.
```
- 등록 안 된 사람이 보낸 명령은 **답도 안 하고 무시** (로그에만 `CMD 거부` 1줄).
- 수량 상한(기본 1계약, 설정 가능)을 넘으면 거절.

### 화면 5. 텔레그램 — 1시간 정기 알림 / 에러 알림
```
🤖 ⏰ 정기 보고 15:00 [모의]
평가자산 $50,410.00 · 오늘 +0.82% · 포지션 1개 · 에러 0건

🤖 🚨 에러 15:12  CIDBQ01500 조회 실패 (3회 연속). 1분 후 재시도합니다.
```

### 화면 6. LOG 파일 — `logs/bot_20261123.log` (핵심만, 한 줄 = 한 사건)
```
2026-11-23 09:00:01 START   mode=DRY_RUN
2026-11-23 09:00:02 LOGIN   ok
2026-11-23 09:00:03 BAL     asset=50000.00 dps=50000.00 pnl=0.00 ret=+0.00%
2026-11-23 10:00:00 BAL     asset=50120.00 dps=50000.00 pnl=120.00 ret=+0.24% pos=0
2026-11-23 14:01:10 CMD     /buy HSIZ26 1
2026-11-23 14:01:15 ORDER   BUY HSIZ26 1 @25466 LIMIT -> accepted no=0000123
2026-11-23 14:01:40 FILL    BUY HSIZ26 1 @25466
2026-11-23 15:12:00 ERROR   CIDBQ01500 HTTP 500 (3회 연속)
2026-11-23 23:59:59 STOP    Ctrl+C
```
- 파일은 날짜별 1개, **7일 지난 파일은 자동 삭제** (켤 때 + 자정마다).
- 키·토큰·계좌번호·채팅 ID는 기록 안 함.

---

## 3단계. 구조 설계

### 폴더 구조 (`C:\trading\fut_tg_bot\`, 모두 새 파일)
```
fut_tg_bot/
├─ main.py           실행 시작점: 설정→로그→로그인→봇 루프. Ctrl+C로 종료
├─ config.py         .env 읽기(Settings), DRY_RUN 기본 true, 모의키≠실거래키 검사
├─ botlog.py         로그 설정: 날짜별 파일, 7일 지난 파일 삭제, 키·토큰 가림
├─ ls_api.py         ★ LS 호출은 여기만 (login, 잔고, 포지션, 현재가, 주문내역, 주문전송)
├─ telegram_api.py   ★ 텔레그램 호출은 여기만 (get_updates, send_message) — requests 사용
├─ status.py         계좌 요약 + 오늘 수익률 계산 + /status·정기보고 메시지 만들기
├─ orders.py         주문 준비→확인(60초)→전송, 지정가(±2틱), 1계약 한도, 청산/신규 구분, 성공 판정
├─ commands.py       명령 해석 (/status /buy /sell /yes /no /help), 등록된 채팅만 허용
├─ bot.py            한 줄로 도는 루프: 텔레그램 확인 → 명령 처리 → 체결 확인 → 정기보고
├─ data/day_start.json   오늘 시작 자산 기록 {date, asset}
├─ logs/bot_YYYYMMDD.log
├─ tests/            모듈별 테스트 + 통합 테스트 (LS·텔레그램은 가짜 객체)
├─ .env.example  requirements.txt  pytest.ini  .gitignore  README.md
```

### 모듈별 입력 → 출력
| 모듈 | 입력 | 출력 |
|---|---|---|
| config | `.env` | `Settings`(키, 토큰, 채팅ID, DRY_RUN, 최대 1계약, 틱 수 2, 확인 60초, 보고 60분) / 오류 시 중단 |
| botlog | 로그 폴더, 가릴 값 목록 | 설정된 logger (`START/LOGIN/BAL/CMD/ORDER/FILL/ERROR/STOP` 한 줄 기록) |
| ls_api | Settings, 요청값 | 단순 데이터: `Balance`, `Position[]`, `Quote`, `OrderRow[]`, `OrderResult` |
| telegram_api | 토큰 | 새 메시지 목록 / 보내기 성공 여부 |
| status | Balance, Position[], 미체결 수, day_start 파일 | 수익률, `/status` 문장, 정기보고 문장, BAL 로그 줄 |
| orders | 명령(종목, 방향, 수량), 현재가·포지션·미체결 | `PendingOrder`(확인 문장) → `/yes` 시 전송 결과 문장 |
| commands | 텔레그램 메시지 | 보낼 답장 (등록 안 된 채팅이면 없음) |
| bot | 위 모듈 전부 | 주기 작업 실행, 체결·에러 알림 |

### 데이터 흐름도
```
 텔레그램 ──get_updates──▶ telegram_api ─▶ commands ─┬─ /status ─▶ status ◀── ls_api(CIDBQ03000·01500·01800)
   ▲                                                 └─ /buy·/sell·/yes ─▶ orders ◀─ ls_api(o3105·CIDBQ01500·01800)
   │                                                                          │ /yes + DRY_RUN=false
   │                                                                          ▼
   │                                                                ls_api(CIDBT00100 주문)
   │                                   bot 루프 (5초마다)                     │
   │                                    ├ 미체결 있으면 15초마다 체결 확인 (CIDBQ01800) → FILL
   │                                    └ 매 정시 정기보고 (status) → BAL
   └────────────── send_message ◀──── 모든 답장·알림 ──────▶ botlog → logs/bot_YYYYMMDD.log
```
- 한 줄로만 도는 구조(스레드 없음): 동시에 두 주문이 처리되는 일이 구조적으로 없음.
- LS 요청 속도 제한은 라이브러리가 처리하므로 직접 조절하지 않음.

### 주문 규칙 (orders.py)
| 상황 | 동작 |
|---|---|
| 수량 > 1 | 거절 |
| 주문 후 예상 보유(보유 + 미체결)가 ±1계약 초과 | 거절 (예: 매수 1 보유 중 /buy 1) |
| 매수 1 보유 중 /sell 1 | "보유 매수 청산"으로 표시 후 매도 주문 |
| 보유 없음 /sell 1 | "신규 매도(공매도 포지션)" 경고 표시 후 매도 주문 |
| 가격 | 매수 = 현재가 + 2틱, 매도 = 현재가 − 2틱 (호가단위 `UntPrc`에 맞춤). 현재가 없으면 거절 |
| 확인 | 60초 안에 `/yes`. 한 번에 확인 대기 주문 1개만. `/yes` 처리 즉시 대기 주문 삭제(중복 전송 방지) |
| 성공 판정 | error_msg 없음 + HTTP<400 + 주문번호 있음 (응답 코드 한 개로 판정 안 함) |
| 응답 없음 | "주문이 들어갔을 수 있음" 알림 + 그 종목 새 주문은 다음 조회로 확인될 때까지 막음 |
| DRY_RUN=true | 전송하지 않고 내용만 답장·기록 |

### 구조 검증
| 체크 항목 | 결과 | 설명 |
|---|---|---|
| 승인된 화면이 모두 구조에 대응 | ✅ | 화면1 main/config/botlog, 화면2·5 bot, 화면3 status, 화면4 orders+commands, 화면6 botlog |
| 모듈마다 역할 하나, 입출력 분명 | ✅ | 위 표 |
| 외부 호출이 한 곳에 | ✅ | LS는 `ls_api.py`, 텔레그램은 `telegram_api.py`만 |
| 모듈별 따로 테스트 가능 | ✅ | status·orders·commands는 가짜 ls_api/telegram을 넣어 테스트, botlog는 임시 폴더 |
| 기존 코드와 충돌 | ✅ | 새 폴더, 새 venv. `hk_futures_paper`·`ma_cross_bot` 수정 없음. 같은 변수명 `APPKEY_FUTURE_FAKE` 사용(같은 모의키 재사용 가능) |

---

## 4단계. 문제될 사항

| 분류 | 위험 | 가능성 | 영향 | 대응 |
|---|---|---|---|---|
| 돈·주문 | 텔레그램 봇에 남이 명령 | 중간 | 원치 않는 주문 | `TELEGRAM_CHAT_ID` 일치하는 메시지만 처리, 나머지 무시·기록 |
| 돈·주문 | 봇 재시작 시 예전 `/yes`가 다시 읽혀 주문 | 중간 | 중복 주문 | 시작할 때 쌓인 메시지 전부 건너뜀, 60초 지난 메시지 무시, 확인 대기는 메모리에만 |
| 돈·주문 | 실거래 키를 넣어 실제 돈 주문 | 낮음 | 큼 | 모의키 변수만 읽음 + `paper_trading=True` 고정 + 다른 프로젝트 실거래 키와 같으면 중단 + DRY_RUN 기본 true |
| 돈·주문 | 중복 주문(빠르게 /yes 두 번, 응답 지연) | 중간 | 2계약 보유 | 대기 주문 즉시 삭제, 전송 전 보유+미체결 재조회, 1계약 한도 |
| 돈·주문 | 매도가 "청산"이 아니라 별도 포지션으로 쌓임 (`FutsOrdTpCode`는 '1'=신규만 있음) | 낮음 | 보유 표시 혼란 | ❓ 모의투자에서 매수1→매도1 후 CIDBQ01500 보유 0 되는지 8단계에서 확인 |
| 돈·주문 | 수수료 미반영 수익률 | 높음 | 수익률 약간 과대 | LS 평가자산 그대로 사용(수수료는 LS 반영분만). 화면에 "LS 평가 기준" 명시 |
| API | 조회 성공 코드가 TR마다 다름(`00136` 등) | 높음 | 정상을 실패로 오판 | error_msg·HTTP 상태로 판정 |
| API | 토큰 만료 | 중간 | 조회 실패 | 라이브러리 자동 갱신. 3회 연속 실패 시 텔레그램 알림, 복구 시 "복구" 알림 |
| API | 요청 한도 초과(IGW00201) | 낮음 | 지연 | 라이브러리 자동 대기, 체결 확인은 미체결 있을 때만 15초 간격 |
| API | `CIDBQ01800` 조회 날짜(OrdDt)가 한국 날짜인지 해외 거래일인지 불명 | 중간 | 자정 넘어 체결 놓침 | ❓ 오늘+어제 두 날짜 조회로 보완, 8단계 실조회로 확인 |
| API | 텔레그램 서버 끊김 | 중간 | 알림 누락 | 실패는 로그에만 남기고 재시도, 봇은 계속 실행 |
| 데이터 | 금액 단위/통화 (USD 합계 `TOT(USD)` 행) | 중간 | 잘못된 금액 | `TOT(USD)` 행 우선 사용, 없으면 첫 행 + 통화 표시 |
| 데이터 | 낮에 켜면 "오늘 시작 자산"이 실제 시작이 아님 | 높음 | 수익률 기준 차이 | 그날 첫 조회값을 기준으로 저장, /status에 기준값·시각 표시 |
| 데이터 | 장 마감·휴장으로 현재가 없음 | 중간 | 주문 불가 | 현재가 0이면 주문 거절 + 안내(전일 종가로 대체 안 함) |
| 보안 | 로그·화면에 키/토큰/계좌번호 노출 | 낮음 | 큼 | 로그 필터로 가림, 계좌번호 미기록, `.env`는 git 제외 |
| 환경 | 시스템 파이썬에 라이브러리 없음 | 확정 | 실행 불가 | `fut_tg_bot/.venv` 생성, `programgarden-finance==3.0.0` 버전 고정 |
| 환경 | 로그 회전이 Windows에서 파일 잠금으로 실패 | 낮음 | 7일 삭제 누락 | 날짜별 파일명 직접 사용 + 시작 시·자정 정리 함수 |
| 기존 코드 | 영향 | 없음 | — | 기존 파일 수정 없음. `ma_cross_bot/main.py`의 커밋 안 된 변경도 그대로 둠 |

**상태: 1~4단계 완료, 구현 승인 대기 🛑**

---

## 5단계. 작업별 세부 단계

### 작업 1. 프로젝트 뼈대
- 할 일: `fut_tg_bot/` 생성, `requirements.txt`(programgarden-finance==3.0.0, python-dotenv, requests, pytest), `pytest.ini`, `.gitignore`(.env, logs, data, .venv), `.env.example`, `.venv`
- 입력/출력: 없음 / 실행 가능한 빈 프로젝트
- 완료 기준: `.venv\Scripts\python -m pytest` 실행됨, `import programgarden_finance` 성공
- 테스트: 설치 확인 명령 · 수정하는 기존 파일: 없음

### 작업 2. config.py
- 할 일: `load_settings(env_path)` → `Settings`, `ConfigError`. 모의키·텔레그램 토큰/채팅ID 필수, `DRY_RUN` 기본 true(“false”일 때만 false), 실거래 키(`APPKEY`, `LS_APPKEY`, `APPKEY_FUTURE`, `APPKEY_REAL` 및 `ma_cross_bot/.env`, `hk_futures_paper/.env`의 같은 변수)와 같으면 중단, `secrets()`(로그 가림용)
- 완료 기준: 키 없음/자리표시 값/실거래 키 같음 → ConfigError, 정상 → Settings
- 테스트: `tests/test_config.py` · 수정하는 기존 파일: 없음

### 작업 3. botlog.py
- 할 일: `setup_logging(log_dir, secrets)` — 날짜별 `bot_YYYYMMDD.log`(자정에 새 파일), `cleanup_old_logs(log_dir, today, keep_days=7)`, 비밀값 가림 필터, 형식 `날짜 시간 종류 내용`
- 완료 기준: 8일 전 파일 삭제·7일 이내 유지, 비밀값이 `***`로 기록, 날짜 바뀌면 새 파일
- 테스트: `tests/test_botlog.py` · 수정하는 기존 파일: 없음

### 작업 4. ls_api.py
- 할 일: `LsApi` 클래스 — `login()`, `balance()`(CIDBQ03000, `TOT(USD)` 행 우선), `positions()`(CIDBQ01500 BalTpCode=1, QryDt=""), `quote(symbol)`(o3105 TrdP·UntPrc·SymbolNm), `orders(dates)`(CIDBQ01800), `send_order(symbol, side, qty, price)`(CIDBT00100 지정가). 결과는 `Balance/Position/Quote/OrderRow/OrderResult` dataclass. 실패는 `ApiError`(error_msg·HTTP로 판정)
- 완료 기준: 가짜 응답 객체로 변환·실패 판정·주문 필드(BnsTpCode 2=매수/1=매도, 지정가 '2') 확인
- 테스트: `tests/test_ls_api.py` · 수정하는 기존 파일: 없음

### 작업 5. telegram_api.py
- 할 일: `TelegramApi(token, session)` — `skip_old()`(쌓인 메시지 건너뛰기), `get_updates(timeout)` → `[Message(chat_id, text, date)]`, `send(chat_id, text)`. 실패 시 예외 없이 False/빈 목록 + 로그(토큰 미기록)
- 완료 기준: 가짜 session으로 offset 증가, 네트워크 오류 처리 확인
- 테스트: `tests/test_telegram_api.py` · 수정하는 기존 파일: 없음

### 작업 6. status.py
- 할 일: `DayStart`(data/day_start.json, 날짜 바뀌면 새 기준), `day_return(asset, base)`, `format_status(...)`, `format_report(...)`, `bal_log_line(...)`
- 완료 기준: 화면 3(정상·빈 데이터)·화면 5 문장과 일치, 수익률 계산 확인
- 테스트: `tests/test_status.py` · 수정하는 기존 파일: 없음

### 작업 7. orders.py
- 할 일: `limit_price`, `OrderDesk.prepare(side, symbol, qty, now)` → 확인 문장(청산/신규매도 구분, 한도 검사), `confirm(now)`(60초, DRY_RUN, 성공 판정, 응답 없음 시 종목 잠금), `cancel()`, `is_accepted(result)`
- 완료 기준: 4단계 주문 규칙 표의 모든 줄이 테스트로 확인
- 테스트: `tests/test_orders.py` · 수정하는 기존 파일: 없음

### 작업 8. commands.py
- 할 일: `handle(msg, ctx)` — 채팅ID 확인, 60초 지난 메시지 무시, `/status /buy /sell /yes /no /help` 분기, 형식 오류 안내, CMD 로그
- 완료 기준: 화면 4의 오류 문장 포함, 등록 안 된 채팅은 답 없음
- 테스트: `tests/test_commands.py` · 수정하는 기존 파일: 없음

### 작업 9. bot.py + main.py
- 할 일: `Bot.tick(now)` — 메시지 처리, 미체결 있을 때 15초마다 체결 확인(FILL 알림), 매 정시 정기보고, 조회 3회 연속 실패 알림/복구 알림, 자정 로그 정리. `main.py [run|check]` (`check` = 로그인+잔고 조회+텔레그램 테스트 메시지, 주문 없음)
- 완료 기준: 가짜 시간으로 정기보고·체결 알림 발생, Ctrl+C 시 STOP 기록
- 테스트: `tests/test_bot.py` · 수정하는 기존 파일: 없음

### 7단계 통합 / 8단계 E2E
- 통합: `tests/test_integration.py` — 가짜 LS + 가짜 텔레그램으로 시작→/status→/buy→/yes→체결→정기보고→로그 파일 내용까지 한 번에
- E2E: 실제 `python main.py`를 키 없이 실행(오류 화면), 가짜 서버 주입 실행으로 화면 비교, 실키는 사용자가 `.env` 입력 후 `python main.py check`

---

## 6단계. 단계별 테스트 결과 (2026-11-23)
| 작업 | 테스트 파일 | 결과 | 비고 |
|---|---|---|---|
| 1 뼈대 | 설치 확인 | ✅ | pip 23.2가 한글 주석 requirements를 cp949로 읽다 실패 → 주석을 영어로 바꿔 해결 |
| 2 config | tests/test_config.py | ✅ 12/12 | |
| 3 botlog | tests/test_botlog.py | ✅ 4/4 | |
| 4 ls_api | tests/test_ls_api.py | ✅ 17/17 | |
| 5 telegram_api | tests/test_telegram_api.py | ✅ 6/6 | 첫 실행 ❌ 3개 실패(인자 이름 `timeout` 충돌) → `http_timeout`으로 수정 후 통과 |
| 6 status | tests/test_status.py | ✅ 11/11 | |
| 7 orders | tests/test_orders.py | ✅ 23/23 | 도면의 25,466은 계산 실수였음 (25,462 + 2틱 = 25,464). 코드가 맞음 |
| 8 commands | tests/test_commands.py | ✅ 15/15 | |
| 9 bot | tests/test_bot.py | ✅ 9/9 | |

## 7단계. 통합 테스트
`tests/test_integration.py` ✅ 5/5 — main → 로그인 → 텔레그램 확인 → 루프 → 로그 파일. 모의주문 흐름 / DRY_RUN(전송 0건) / 키 없음 / 다른 봇 토큰 / check 모드.
전체: **✅ 102 통과 / ❌ 0 실패 / 건너뜀 0**

## 8단계. E2E
- 실제 `python main.py`를 키 없이 실행(PowerShell) → 도면의 오류 화면과 같음, exit=2, 로그 기록 ✅
- 실제 main을 가짜 LS·텔레그램 서버로 11 tick 실행 → 시작, /help, /status, 형식 오류, 주문 확인, 접수, 체결, 정기보고, 한도 거절, 청산 표시, /no, 종료 모두 도면과 일치 ✅
- 실제 LS·텔레그램 호출: **아직 안 함** (키·토큰 없음). 사용자가 `.env` 입력 후 `main.py check` 실행 필요

## 9단계. 기존 코드 영향
기존 파일 수정 없음 (새 폴더 `fut_tg_bot/`와 이 계획서만 추가). 기존 테스트 다시 실행: hk_futures_paper ✅ 26/26, ma_cross_bot ✅ 72/72.

---

# 완료 보고서 — fut_tg_bot

## 한 줄 요약
텔레그램으로 해외선물 모의투자 계좌 상태를 물어보고(`/status`), 버튼 대신 명령어로 1계약씩 사고팔 수 있으며, 중요한 일은 알림과 7일짜리 로그 파일로 남는 봇을 만들었습니다.

## 만든 것
- `main.py` — 프로그램을 켜는 곳 (`check`는 연결 확인만)
- `config.py` — 비밀 설정(.env)을 읽고, 실거래 키가 섞이지 않았는지 검사
- `botlog.py` — 날짜별 로그, 7일 지나면 삭제, 비밀값 가림
- `ls_api.py` — LS증권과 대화하는 유일한 창구
- `telegram_api.py` — 텔레그램과 대화하는 유일한 창구
- `status.py` — /status·정기보고 문장, 오늘 수익률 계산
- `orders.py` — 주문 확인 → 전송 → 체결 확인, 1계약 한도
- `commands.py` — 명령어 해석, 내 채팅만 허용
- `bot.py` — 계속 돌면서 메시지·체결·정기보고 처리
- `tests/` — 테스트 102개

## 사용 방법
1. `.env.example`을 `.env`로 복사하고 모의투자 키, 텔레그램 토큰, 채팅 ID 입력
2. `cd C:\trading\fut_tg_bot` 후 `.venv\Scripts\python main.py check` → 텔레그램에 "✅ 연결 확인" 도착
3. `.venv\Scripts\python main.py` → 텔레그램에서 `/status`, `/buy HSIZ26 1` → `/yes`

## 테스트 결과
| 종류 | 결과 | 쉬운 설명 |
|---|---|---|
| 단계별 테스트 | ✅ 97/97 | 부품 하나하나가 잘 작동하는지 |
| 통합 테스트 | ✅ 5/5 | 부품을 조립했을 때 잘 맞는지 |
| E2E 테스트 | ✅ (가짜 서버) | 실제로 켜서 써봤을 때 도면대로 나오는지 |

## 기존 코드에 바뀐 점
기존 코드는 건드리지 않았습니다.

## 아직 남은 일 / 주의할 점
- 실제 LS·텔레그램 연결은 아직 확인하지 않았습니다 → `.env` 입력 후 `main.py check`
- 모의계좌에서 확인할 것: 매수 1 → 매도 1 하면 보유가 0이 되는지(청산 처리), 자정 근처 주문이 주문내역 조회에 잡히는지
- `DRY_RUN=true`가 기본입니다. 모의 주문을 실제로 넣으려면 `false`로 바꾸세요
- /status의 미체결 수는 "이 봇이 낸 주문" 기준입니다 (HTS에서 낸 주문은 보유·한도 계산에는 반영되지만 미체결 개수 표시에는 빠짐)
- 체결 알림은 봇이 켜져 있는 동안 낸 주문만 추적합니다 (재시작하면 이전 주문 추적은 사라짐)

## 용어 풀이
- 모의투자: 가짜 돈으로 실제처럼 주문해 보는 연습 계좌
- 지정가: "이 가격 이하로만 사겠다"처럼 가격을 정해서 내는 주문
- 틱: 가격이 움직이는 최소 단위 (호가 단위)
- 청산: 갖고 있던 포지션을 반대 주문으로 정리하는 것
- 신규 매도(공매도 포지션): 가진 것 없이 먼저 팔아서, 값이 내리면 이익을 보는 포지션
- 체결: 주문이 실제로 거래된 것 / 미체결: 아직 거래되지 않은 주문
- DRY_RUN: 연습 모드 — 주문을 보내지 않고 기록만
- 평가자산: 지금 시세로 계산한 계좌 전체 가치

---

## 추가 (2026-11-23) — `.env` 형식 점검 기능
- 실키 `check` 1차 실행에서 `.env` 형식 문제로 설정 오류(exit=2). LS·텔레그램 호출 없음.
- `config.diagnose_env()` 추가: 설정 오류 시 `ENVCHECK` 줄로 **줄 번호·변수 이름·값 길이·문제만** 표시 (값은 표시 안 함). 메모장 BOM 저장 파일도 읽도록 `utf-8-sig` 적용.
- 테스트 4개 추가 → 전체 ✅ 106/106. (중간에 테스트 표식 문자열이 정상 문구와 겹쳐 1개 실패 → 표식 변경 후 통과)

## 추가 (2026-11-24) — 실키 연결 확인 완료
- 도구 추가: `fix_env.py`(.env 형식 자동 수정, 값 미표시, 원본 .env.bak), `find_chat_id.py`(getUpdates로 내 채팅 ID 찾아 저장, 끝 3자리만 표시). 테스트 5개 추가 → 전체 ✅ 112/112.
- `main.py check` 실키 결과 ✅ exit=0: 모의투자 로그인 성공, @Ehrhart_bot 토큰 확인, 잔고 조회(평가자산 $100,000.00, 포지션 0), 텔레그램 테스트 메시지 전송 성공. 주문 없음.
- 사용자 확인: LS 키는 해외선물 모의투자용.
- 남은 확인: 봇 실행(DRY_RUN=true) 후 /status 실응답, 모의 주문(DRY_RUN=false)으로 매수1→매도1 청산 처리, CIDBQ01800 조회 날짜 기준.
