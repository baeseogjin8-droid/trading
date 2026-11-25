# fut_backtest — HKEX 해외선물 돌파 전략 백테스트 (조회 전용)

LS증권 해외선물 모의투자는 **HKEX만** 지원하므로, 지금 상장된 HKEX 선물을 대상으로 백테스트한다.

## 규칙 (2026-11-24 사용자 지정)
- 매수 진입: 종가 > 직전 20일 고가 / 매수 청산: 종가 < 직전 10일 저가
- 매도 진입: 종가 < 직전 20일 저가 / 매도 청산: 종가 > 직전 10일 고가
- 신호는 종가 기준, 체결은 다음날 시가
- 손절: 진입가 ∓ 1 ATR(20일 TR 단순평균, 신호일 값 고정), **장중 터치 즉시** (시가 갭이면 시가)
- 비용: 체결마다 1틱 슬리피지, 보유 중 월물 교체 시 2틱 추가. 수수료 미반영
- 1계약, 반대 신호 시 같은 시가에 스위칭

## 데이터
| 출처 | 내용 | 한계 |
|---|---|---|
| LS o3108 | 상장 중인 HKEX 월물 일봉 → 가장 가까운 월물로 시작, 만기 1개월 이내에 더 먼 월물 거래량이 3거래일 연속 많으면 교체(현재 월물 봉이 없으면 즉시), 교체일 가격차 백어드저스트 | 만기 지난 월물은 0개 → 최대 약 11개월. 원월물 초반은 거래 없는 날(시고저종 동일)이 많음 |
| Yahoo | ^HSI, ^HSCE (2010~), 3033.HK(항셍테크 ETF, 2020-08~) | 선물 아님, 롤 비용 없음. CNH·A50은 제외 |

## 실행
```
cd C:\trading\fut_backtest
..\fut_tg_bot\.venv\Scripts\python run.py            # 오늘 캐시 있으면 재사용
..\fut_tg_bot\.venv\Scripts\python run.py --refresh  # 다시 받기
..\fut_tg_bot\.venv\Scripts\python -m pytest -q      # 테스트
```
키는 `..\fut_tg_bot\.env`의 `APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE` (모의). 결과: `output/summary_*.csv`, `output/trades_*.csv`.
