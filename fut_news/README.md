# fut_news — 해외선물 경제뉴스 수집 · 감성 점수 · 확인용 대시보드

공개 RSS(Google News 검색, Yahoo Finance, Investing.com, 연합뉴스)에서 뉴스를 모아
종목별 감성 점수를 매기고, 확인용 대시보드(HTML 1장)로 보여줍니다.
**뉴스 판단은 참고용이며 매매 신호로 검증되지 않았습니다.**

## 실행
```powershell
cd C:\trading\fut_news
python news.py run            # 수집 → 점수 → output\dashboard.html (표준 라이브러리만으로 동작)
python news.py serve          # http://127.0.0.1:8765/dashboard.html
python news.py list           # 최신순 목록 (한국시간)
python news.py score          # 종목 표를 터미널에 출력
```
서버에서는 cron 등으로 `python news.py run` 을 10~30분마다 실행하면 됩니다.
DB는 `data/news.db`(SQLite) 하나, 14일 지난 기사는 자동 삭제.

## 저장 항목 (뉴스 1건)
| 항목 | 내용 |
|---|---|
| 고유번호 `id` | 정규화한 링크의 sha1 앞 16자리 |
| 제목 / 원문링크 / 출처 / 짧은 설명 | 설명은 HTML 제거 후 200자. Google News는 설명이 제목과 같아 비움 |
| 발행시각 `published_utc` | **UTC 저장**, 화면·목록은 한국시간(KST). 시간대 표기가 없는 피드는 UTC로 간주, 발행시각이 없으면 수집시각(`time_guessed=1`) |

중복: 같은 링크(추적 파라미터 제거 후) 또는 같은 제목(끝의 ' - 언론사' 제거, 글자·숫자만 비교)은 한 번만. 최신순 정렬.

## 감성 점수
- **Claude AI** (인증이 있으면 자동): 제목과 짧은 설명을 읽고 종목별 가격 방향 점수(−100~+100), 가격변동 기사 여부, 근거.
  모델 `claude-opus-5-5`(환경변수 `NEWS_MODEL`로 변경), effort `low`(`NEWS_EFFORT`). 한 번 실행에 최대 300건.
  거절 응답이나 오류가 나면 그 기사는 키워드 점수로 대신합니다. 서버 측 fallback(`fallbacks: "default"`)을 켜 두었습니다.
  - 인증: 환경변수 `ANTHROPIC_API_KEY` 설정, 그리고 `.venv\Scripts\python news.py run` 으로 실행 (anthropic SDK 필요).
- **키워드** (인증이 없을 때): 상승/하락 표현 수와 수치 언급으로 계산. 방향 단어가 없으면 '↑↓'·'+1.2%' 표시를 쓰고, '공급 우려'는 하락으로 세지 않는다('공급 과잉 우려'는 하락). 한 기사에 여러 종목이 반대로 움직이는 경우(예: 금 하락·달러 상승)를 구분하지 못합니다.

집계·대시보드·뉴스레터에서 빼는 제목 (`lexicon.is_noise`, DB에는 남김): 시세·차트·종목 정보 페이지,
시장과 무관한 'Dax'(인명·지명). 규칙을 고친 뒤에는 `--rescore` 로 다시 매긴다.

종목 표 (최근 48시간):
- Score = 관련 기사 점수의 가중평균 × 근거량. 가중치 = 최신성(반감기 12시간) × 가격변동 설명 기사 1.5배 × 보도량
- **조회수는 RSS에 없어서** 여러 매체가 비슷한 제목으로 다룬 정도(보도량)로 대신합니다.
- confidence = 근거량 × 의견 일치도 (방향이 있는 기사, 즉 점수가 0이 아닌 기사만으로 계산. 없으면 0), Action = Score ≥ +30 buy / ≤ −30 sell / 그 외·confidence < 30 hold
- Key-factor = 영향이 가장 큰 기사의 실제 제목, reason = 그 기사의 근거
- 표는 **주가지수 → 외환 → 채권 → 상품** 순 (20개 종목, 분류 제목 줄 표시).
  주가지수: 나스닥·S&P·유로스톡스50·니케이·중국(상하이종합)·빅스 / 외환: 달러인덱스·유로화·엔화·비트코인 /
  채권: 미국채 2·5·10년 / 상품: 골드·실버·오일·천연가스·옥수수·밀·대두
- 종목 추가·키워드 수정: `lexicon.py` 의 `INSTRUMENTS`와 `GROUPS` (시세 티커는 `prices.py` 의 `SYMBOLS`).
  종목을 추가한 뒤에는 `python news.py score --rescore` 로 최근 키워드 점수를 다시 매긴다.
- 유럽 대표 지수는 유로스톡스50(^STOXX50E, 지수 시세). 'DAX·CAC 40·FTSE 100·유럽 증시' 기사도 이 행에 묶는다.
- 미국채(2년물 ZT=F, 5년물 ZF=F, 10년물 ZN=F)는 **선물 가격 방향**으로 점수를 매긴다. 기사가 금리(수익률)로 쓰였으면
  부호를 뒤집는다 (금리 상승 = 국채 가격 하락).

## 이동평균 교차 (`prices.py`) — 20/55일선(중기), 3/5일선(단기)
- 같은 일봉 종가로 두 쌍을 계산 (`PAIRS`). 20/55는 최근 5봉, 3/5는 교차가 잦아 최근 3봉 안의 교차만 강조.
- Yahoo Finance 일봉 **종가** 기준. 연속 선물(NQ=F, ES=F, 6E=F, 6J=F, ZS=F, SI=F, NG=F, GC=F, CL=F, ZC=F, ZW=F),
  지수(^STOXX50E, ^N225, 상하이종합 000001.SS, DX-Y.NYB, ^VIX; CSI 300은 Yahoo 일봉 이력이 없어 대신 사용), 비트코인(BTC-USD). 엔화는 엔 선물이라 USD/JPY와 방향이 반대.
- 장이 끝나지 않은 오늘 봉은 빼고 계산. 종가가 비어 있는 날은 건너뜀.
- 최근 5봉 안에 교차가 있으면 `▲ 20/55 상향돌파 (날짜)` / `▼ 20/55 하향돌파 (날짜, n봉 전)`, 없으면 `20>55 (+1.23%)` 처럼 현재 위치와 간격.
- 결과는 `data/prices.json` 에 1시간 캐시. 연속 선물은 월물 교체일에 가격이 튈 수 있음 (LS 실계좌는 HKEX·LME만 조회돼 외부 시세 사용).

## 대시보드 (`output/dashboard.html`)
종목 표(행을 누르면 관련 뉴스, 가격변동 기사 표시)와 최신 뉴스 목록(점수·출처·한국시간·설명·근거).
뉴스 목록은 기본으로 **방향이 있는 기사만** 보여주고, 버튼으로 방향 없는 기사도 펼친다. 20개 종목과 무관한 기사는 건수만 표시.
외부 라이브러리 없이 HTML 파일 하나로 열립니다.

## 주간 뉴스레터
```powershell
python news.py newsletter               # 지난주(한국시간 월~일) → output\newsletter_YYYY-MM-DD.html 미리보기
python news.py newsletter --this-week   # 이번 주 지금까지
python news.py newsletter --send        # 메일 발송 (같은 주는 한 번만, --force로 재발송)
```
내용: 주간 종목별 판단(반감기 72시간), 가격 변동을 설명한 주요 뉴스, 많이 보도된 뉴스, 종목별 주요 뉴스. HTML + 텍스트.
설정은 `.env`(`.env.example` 참고): 네이버 SMTP(smtp.naver.com:465), 아이디, 애플리케이션 비밀번호, 받는 주소.
네이버 메일 환경설정에서 'POP3/SMTP 사용'을 켜야 합니다.
**한 주치 뉴스가 모이려면 수집(`run`)을 주기적으로 돌려야 합니다** (RSS는 최근 기사만 보여줌).

## 테스트
```powershell
.venv\Scripts\python -m pytest -q
```
