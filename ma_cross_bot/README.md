# ma_cross_bot

국내주식 **20일 이동평균이 55일 이동평균을 위로 돌파(골든크로스)하면 매수**하는 전략을
LS증권 Open API 일봉으로 백테스트하는 프로그램입니다.

- 현재 범위: **조회와 백테스트 전용**입니다. 실제 주문 기능은 없습니다. (`DRY_RUN=true`가 기본값이고, true이면 주문 TR이 차단됩니다.)
- 계획서: [`../PLAN_1117.md`](../PLAN_1117.md)
- 백테스트 결과는 미래 수익을 보장하지 않습니다. 투자 판단과 손익은 사용자 본인 책임입니다.

---

## 1. 빠른 시작 (LS 키 없이 5분)

Windows PowerShell 기준입니다. Python 3.11 이상이 필요합니다.

```powershell
cd C:\trading\ma_cross_bot
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

.venv\Scripts\python.exe main.py --help
.venv\Scripts\python.exe main.py backtest --sample      # 합성 데이터로 전체 흐름 확인
```

`--sample`은 **실제 시세가 아닌 합성 데이터**로 돌립니다. 결과가 `output\backtest\`에 생기는지,
흐름이 끝까지 도는지 확인하는 용도입니다. 수익률 숫자에는 의미가 없습니다.

> 콘솔 한글이 깨지면 먼저 `chcp 65001`을 실행하세요. 로그 파일(`logs\ma_cross_bot.log`)은 항상 UTF-8입니다.

---

## 2. 실제 데이터로 실행하기

### 2-1. LS증권 키 넣기

1. LS증권 Open API에서 앱키와 시크릿키를 발급받습니다.
2. `.env.example`을 `.env`로 복사하고 값을 채웁니다.

   ```
   LS_APPKEY=발급받은앱키
   LS_APPSECRETKEY=발급받은시크릿키
   DRY_RUN=true
   ```

3. `.env`는 git에서 제외됩니다. 키는 코드, 채팅, 로그 어디에도 적지 마세요. 로그에 키 값이 들어가면 `***`로 가려집니다.
4. 설정 확인: `.venv\Scripts\python.exe main.py check`를 실행하면 키 값 대신 `set`/`missing`만 표시됩니다.

### 2-2. 순서대로 실행

| 단계 | 명령 | 하는 일 | LS 호출 |
|---|---|---|---|
| ① | `main.py check` | 설정과 `.env` 로드 상태 확인 | 없음 |
| ② | `main.py ls-test [--code 005930]` | 로그인 후 최근 일봉 5개 조회 (연결 확인) | 있음 |
| ③ | `main.py fetch [--code 005930 000660]` | 일봉 수집 → 정제 → 캐시 저장, 품질 보고 | 있음 |
| ④ | `main.py signal [--code ...] [--last 5]` | 캐시로 골든/데드크로스 신호 출력 | 없음 |
| ⑤ | `main.py backtest [--code ...] [--out 폴더]` | 백테스트와 리포트 저장 | 없음 |

`--code`를 생략하면 `config.yaml`의 `universe` 전체를 사용합니다. 모든 명령 앞에 `.venv\Scripts\python.exe`를 붙여 실행합니다.

**처음 한 번은 ②를 꼭 확인하세요.** ②의 출력은 날짜별로 `대금…(종가×량=…)` 두 값을 함께 보여줍니다.
두 값의 비율로 LS 거래대금(`value`)의 단위를 확정하고, `config.yaml`의 `risk.trading_value_unit`에 넣으세요.
(예: 대금 70,000 / 종가×량 70,000,000,000 → 단위 1,000,000). 이 값이 틀리면 최소 거래대금 필터가 잘못 동작합니다.

### 2-3. 캐시

- 일봉은 `data\cache\{종목코드}_adj.csv`(수정주가) 또는 `_raw.csv`에 저장됩니다.
- 다시 `fetch`하면 마지막 저장일 이후만 받습니다. 겹치는 날 종가가 달라졌으면(수정주가 소급 변경) 전체를 다시 받습니다.
- 장 마감(15:30) 전에 실행하면 오늘의 미완성 봉은 버립니다.
- 처음부터 다시 받으려면 해당 종목의 `.csv`와 `.meta.json`을 지우세요.

---

## 3. 설정 (`config.yaml`)

모든 수치는 예시입니다. 실제 사용 전에 직접 확정하세요. **(확인 필요)**가 붙은 항목은 아직 검증되지 않은 값입니다.

| 항목 | 기본값 | 설명 |
|---|---|---|
| `universe` | `["005930", "000660"]` | 대상 종목코드 6자리 |
| `data.start_date` / `end_date` | `2018-01-01` / `null` | 수집·백테스트 기간 (`null`이면 오늘) |
| `data.adjusted_price` | `true` | 수정주가 사용 |
| `strategy.short_window` / `long_window` | 20 / 55 | 이동평균 기간 |
| `strategy.ma_type` | `sma` | `sma`(단순) 또는 `ema`(지수) |
| `strategy.exit_rule` | `dead_cross` | 매도 규칙: `dead_cross`(데드크로스만, **손절 없음**), `stop_loss_only`(손절만), `both`(둘 다) |
| `risk.position_pct` | 0.10 | 1회 매수에 쓰는 총자산 비중 |
| `risk.max_positions` | 5 | 최대 동시 보유 종목 수 |
| `risk.stop_loss_pct` | 0.08 | 손절률. `exit_rule`이 `stop_loss_only`/`both`일 때만 적용 |
| `risk.daily_loss_limit_pct` | 0.03 | 당일 총자산이 전일 대비 이만큼 떨어지면 그날 신규 매수 중단 |
| `risk.min_trading_value` | 10억 원 | 신호일 거래대금이 이보다 작으면 매수 안 함 |
| `risk.trading_value_unit` | 1,000,000 | LS 거래대금 단위(원). **(확인 필요)** 2-2 참고 |
| `risk.priority` | `trading_value_desc` | 동시 신호 처리 순서: `trading_value_desc`, `signal_strength_desc`, `code_asc` |
| `backtest.initial_capital` | 1천만 원 | 초기 자본 |
| `backtest.commission_rate` | 0.00015 | 매수·매도 수수료율 **(확인 필요)** |
| `backtest.sell_tax_rate` | 0.0018 | 매도 거래세율 **(확인 필요)** |
| `backtest.slippage_pct` | 0.001 | 체결가 불리 가정 (매수 +, 매도 −) |
| `backtest.train_ratio` | 0.7 | 앞 70%는 학습, 뒤 30%는 검증 구간 |
| `pass_criteria.max_drawdown` | 0.25 | 최대 낙폭 한도 |
| `pass_criteria.min_trades` | 30 | 최소 거래 횟수 |

다른 설정 파일 사용: `main.py --config my.yaml backtest`

---

## 4. 백테스트 규칙

**신호**
- 매수: 전날 MA20 ≤ MA55이고 당일 MA20 > MA55
- 데드크로스 매도: 전날 MA20 ≥ MA55이고 당일 MA20 < MA55
- 이동평균이 계산되지 않는 초기 구간에는 신호가 없습니다.

**체결**
- 신호는 T일 확정 종가로 계산하고, 주문은 **T+1일 시가**에 체결된다고 가정합니다. 미래 데이터는 쓰지 않습니다.
- 다음 날 거래가 없으면(거래정지 등) 다음 거래 가능일까지 체결을 미룹니다.

**매수 수량과 거부 조건**
- 수량 = `총자산 × position_pct ÷ 신호일 종가`를 내림한 값입니다.
- 다음 경우에는 매수하지 않고 사유를 `rejections.csv`에 남깁니다.
  - 0주
  - 현금 부족
  - 최대 보유 종목 수 초과
  - 이미 보유 중
  - 거래정지 또는 관리종목
  - 최소 거래대금 미달
  - 일일 손실 한도 초과

**손절과 비용**
- 손절: 종가가 `진입가 × (1 − stop_loss_pct)` 이하이면 다음 날 시가에 매도합니다.
- 비용: 매수에 수수료와 슬리피지, 매도에 수수료·거래세·슬리피지를 반영합니다.

**검증 방법**
- 전체 기간, 학습 구간, 검증 구간을 각각 초기 자본으로 따로 백테스트합니다. 검증 구간의 이동평균은 그 이전 데이터로 미리 계산해 둡니다.
- 단순 보유 비교: 첫 거래일 시가에 종목별로 같은 금액을 사서 끝까지 보유합니다.
- 판정: 전체 기간이 최대 낙폭과 최소 거래 횟수 기준을 넘고, 검증 구간도 최대 낙폭 한도 안이어야 **통과**입니다.

---

## 5. 산출물 (`output\backtest\`)

| 파일 | 내용 |
|---|---|
| `summary.txt` | 성과 요약, 판정, 구간별 표, 연도별 표 |
| `equity.png` | 전략과 단순 보유 자산 곡선, 낙폭, 검증 구간 시작선 |
| `periods.csv` | 전체/학습/검증 구간 성과와 단순 보유 비교 |
| `yearly.csv` | 연도별 수익률, 최대 낙폭, 거래 수, 승률, 단순 보유 대비 |
| `trades.csv` | 전체 기간 거래 내역 (진입·청산 일자와 가격, 수량, 사유, 비용, 손익, 보유일) |
| `trades_train.csv`, `trades_test.csv` | 학습·검증 구간 거래 내역 |
| `orders.csv`, `rejections.csv` | 리스크 단계가 만든 주문 명세와 거부 사유 |
| `equity.csv`, `open_positions.csv` | 일별 현금·평가액, 기간 끝 미청산 보유 |

CSV는 엑셀에서 바로 열 수 있게 UTF-8(BOM)으로 저장됩니다.

**지표 정의**
- 누적 수익률 = 최종 총자산 ÷ 초기 자본 − 1
- 최대 낙폭 = 직전 최고 총자산 대비 최대 하락률
- 손익비 = 평균 이익 ÷ 평균 손실
- Profit factor = 총이익 ÷ 총손실
- 평균 보유일은 거래일 기준

---

## 6. 구조

```
ma_cross_bot/
├── main.py              명령줄 진입점 (설정·로깅·하위 명령)
├── config.yaml          전략/리스크/백테스트 파라미터
├── .env                 LS 키 (git 제외) ← .env.example 복사
├── data/
│   ├── ls_client.py     LS Open API 호출은 여기 한 곳에서만 (programgarden-finance 래퍼, t8451 일봉)
│   ├── fetch_daily.py   일봉 수집·정제·캐시·품질 보고
│   └── cache/           종목별 일봉 CSV
├── strategy/ma_cross.py 이동평균, 골든/데드크로스 신호 (순수 함수)
├── risk/manager.py      신호 → 주문 명세, 한도 검사, 손절
├── backtest/
│   ├── engine.py        일자별 이벤트 방식 백테스트 엔진
│   ├── evaluate.py      학습/검증 분할, 연도별 표, 단순 보유 비교, 판정
│   ├── report.py        성과 지표, 차트, 파일 저장
│   └── sample.py        테스트·데모용 합성 데이터
└── tests/               단위 테스트 (네트워크 없이 실행)
```

**LS API 사양** (공식 포털에서 2026-11-18 확인)
- 일봉은 `t8451`을 씁니다. KRX(`exchgubun=K`), 수정주가 `sujung=Y`, 한 번에 최대 500건, `cts_date` 연속 조회, **초당 1건**입니다.
- 토큰 갱신과 호출 제한 대기는 `programgarden-finance` 라이브러리가 처리합니다.

---

## 7. 테스트

```powershell
.venv\Scripts\python.exe -m pytest -q
```

네트워크나 LS 키 없이 실행됩니다. 다음 항목을 확인합니다.
- 전략: 교차 검출, 미래 데이터 미사용
- 리스크: 수량, 한도, 손절, 필터
- 백테스트: 손계산 시나리오 일치, 비용 반영, 결정성
- 검증: 구간 분할, 단순 보유 손계산
- 데이터: 정제, 캐시 증분
- LS 클라이언트: 모의 응답

---

## 8. 남은 확인 사항

- [ ] `ls-test`로 거래대금 단위 확정 → `risk.trading_value_unit`
- [ ] 현행 수수료율과 매도 거래세율 → `backtest.commission_rate`, `sell_tax_rate`
- [ ] 매도 규칙 확정 (`exit_rule`, 현재 기본값은 손절 없음)
- [ ] 대상 종목, 기간, 자본, 비중, 통과 기준 확정 (계획서 10장)
- [ ] 관리종목 정보는 아직 수집하지 않습니다. 현재 필터는 거래정지(거래량 0)와 최소 거래대금만 실제로 동작합니다.
- [ ] 실제 주문(계획서 5단계)은 범위 밖입니다. 계획서 9장의 사전 조건을 모두 충족한 뒤 별도로 진행합니다.
