# 국내 주식 대시보드

개인용 국내 주식 대시보드입니다. 지금은 **4단계(매일 예측과 채점)**까지 있습니다. 예측 모델을 아직 실제 자료로 실험하지 않았으므로, 합격한 모델이 나오기 전에는 매일의 예측이 비어 있습니다. 미국 주식(미니스탁)은 잔고만 보여줍니다. 이 코드에는 주문 기능이 없고, 증권사에는 조회 주소만 부릅니다.

| 폴더 | 내용 |
| --- | --- |
| `docs/` | [기본설계서](docs/01_기본설계서.md), [상세설계서](docs/02_상세설계서.md), [화면 용어](docs/03_화면용어.md) |
| `src/stockdash/` | 수집 프로그램과 화면용 API. `model/`에 특징, 학습, 백테스트, 판정, 매일 예측 |
| `web/` | 화면 S1 종합 현황, S2 매수 신호, S4 보유 종목, S5 성적표, S7 종목·트렌드, S8 예측 모델 (React) |
| `db/` | PostgreSQL 스키마와 제약 시험 |
| `screens/` | [화면 설계 그림](screens/대시보드_화면.html) S1·S4·S7·S8, 용어 원본(`terms.json`) |
| `config/` | 개장·마감 시각(`market_hours.toml`), 수수료와 세금(`costs.toml`), 백테스트용 시기별 세율과 호가 단위(`market_rules.toml`). 코드에는 이 값이 없다 |
| `deploy/` | 서버에서 시각에 맞춰 돌리는 systemd 파일 |

## 1. 설치

Python 3.12 이상, PostgreSQL 16, Node.js 22가 필요합니다. 7년치 시세는 약 1.4GB이고, 모델 실험에는 메모리 8GB 이상을 권합니다. macOS에서는 LightGBM이 쓰는 `libomp`가 따로 필요합니다(`brew install libomp`).

```bash
cd stock-dashboard
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
createdb stockdash
(cd web && npm ci && npm run build)    # 화면 만들기
```

### 키 없이 먼저 보기

예시 자료로 화면을 볼 수 있습니다. 종목, 가격, 잔고, 모델 성적이 모두 가짜이고 화면 맨 위에 그렇게 적힙니다.

```bash
createdb stockdash_demo
export DATABASE_URL="dbname=stockdash_demo"
stockdash init-db && stockdash demo && stockdash web    # http://127.0.0.1:8000
unset DATABASE_URL
```

예시 자료는 빈 DB에만 들어가고, 예시 DB에서는 수집 명령이 실행되지 않습니다.

## 2. 키 넣기

| 이름 | 어디서 | 메모 |
| --- | --- | --- |
| `DATA_GO_KR_KEY` | [공공데이터포털 주식시세정보](https://www.data.go.kr/data/15094808/openapi.do) 활용신청 | 인코딩된 키, 원래 키 모두 됩니다 |
| `DART_KEY` | [OpenDART](https://opendart.fss.or.kr) 인증키 신청 | |
| `KIS_APP_KEY`, `KIS_APP_SECRET` | 한국투자증권 KIS Developers | 수집에는 **실전 앱키**를 권합니다. 휴장일과 예탁원 일정은 모의 앱키로 안 될 수 있습니다 |
| `KIS_ACCOUNT` | 한국투자증권 계좌번호 | `12345678-01` 모양. 잔고 화면에 필요합니다 |
| `KIS_US_ACCOUNT` | 미니스탁을 쓰는 한국투자증권 계좌번호 | 선택. `12345678-01` 모양. 넣으면 미국 주식 잔고를 읽습니다. 국내 계좌와 같으면 같은 번호를 적습니다 |
| `KIS_US_APP_KEY`, `KIS_US_APP_SECRET` | 한국투자증권 KIS Developers | 선택. 미니스탁 계좌가 국내 계좌와 달라 앱키를 따로 받았거나, 위의 `KIS_APP_KEY`가 모의투자용일 때만 넣습니다 |
| `DATABASE_URL` | 직접 | 기본값 `dbname=stockdash` |
| `MAIL_HOST`, `MAIL_PORT`, `MAIL_USER`, `MAIL_PASSWORD`, `MAIL_TO` | 쓰는 메일의 SMTP 설정 | 선택. 예측 해시를 나에게 보낼 때만 씁니다. 포트는 465(기본)나 587, `MAIL_TO`가 없으면 `MAIL_USER`에게 보냅니다. 앱 비밀번호를 쓰세요 |

이 저장소는 **공개**입니다. 키를 저장소 안의 파일에 적지 마세요. 저장소 밖에 권한 600인 파일로 두고 읽습니다.

```bash
install -m 600 /dev/null ~/.config/stockdash.env    # 여기에 이름=값 을 한 줄씩 적는다
set -a; . ~/.config/stockdash.env; set +a
```

## 3. 처음 한 번

```bash
stockdash init-db     # 표 만들기. 앞 단계 때 만든 DB에서 다시 실행하면 새 표만 더해집니다
stockdash doctor      # 키와 접속을 출처마다 실제로 한 번씩 확인
stockdash backfill    # 2020년부터 받기
```

- `doctor`가 받은 응답은 `~/.local/state/stockdash/samples/`에 저장됩니다. 0단계가 끝났다는 증거입니다.
- `backfill`은 끊기거나 하루 호출 한도에 닿으면 멈춥니다. 다시 실행하면 남은 날부터 이어 받습니다.

## 4. 매일

| 시각 | 명령 | 하는 일 |
| --- | --- | --- |
| 06:30 | `stockdash morning` | 토큰 새로 받기, 거래일 달력 |
| 07:30 | `stockdash prep` | 거래정지·관리종목·투자경고, 공시 |
| 07:50 | `stockdash lock` | 오늘 예측을 잠그고 해시를 메일로 보내기 |
| 13:30 | `stockdash official` | 어제 공식 시세, 권리 변동, 증권사 종가와 비교 |
| 13:50 | `stockdash score` | 어제 예측을 공식 시세로 다시 계산해 비교, 5거래일 지난 예측 채점 |
| 20:30 | `stockdash evening` | 오늘 시세(종목마다 1건, 약 5분), 지수, 공시, 시장 요약, 마감 잔고 |
| 21:00 | `stockdash predict` | 다음 거래일 예측 저장. 합격한 모델이 없으면 아무것도 하지 않는다 |
| 늘 | `stockdash watch` | 장중 10초마다 잔고와 현재가. 미국 주식 잔고는 국내 장이 닫힌 동안 10분마다 |
| 늘 | `stockdash web` | 화면 |

여러 번 실행해도 같은 자료가 두 번 쌓이지 않습니다. 서버에서는 `deploy/`의 파일로 예약합니다.

```bash
stockdash status                 # 오늘 작업 결과와 확인할 것
stockdash universe               # 예측 대상 종목 수와 빠진 이유
stockdash corp-action 123450 2026-12-29 confirm --note "공시 20261228000123"
stockdash verify                 # 1단계를 끝내도 되는지
```

`verify`는 **두 출처의 종가 10거래일 일치**와 **예탁원 일정으로 확인된 권리 변동 10건**을 봅니다. 증권사 시세가 하루씩 쌓이므로 10거래일이 지나야 통과합니다.

## 5. 화면

`stockdash watch`와 `stockdash web`을 각각 켜 두고 `http://127.0.0.1:8000`을 엽니다.

- 화면은 DB만 읽습니다. 웹 서버는 증권사 키를 쓰지 않고 증권사에 접속하지 않습니다.
- 수익률은 `watch`를 켠 뒤의 마감 기록부터 셉니다. 과거 수익률은 채우지 않습니다.
- 사고판 금액으로 설명되지 않는 현금 변화가 있으면 수익률을 비우고 "모르는 돈"으로 알립니다. 입출금이면 적어 주세요.

```bash
stockdash cash-flow 2027-01-14 입금 1000000 --note "추가 입금"   # 입금, 출금, 배당, 이자
stockdash check-app 5,045,000    # 장 마감 뒤 증권사 앱의 총평가금액과 1원까지 같은지
```

입출금 기록은 지울 수 없습니다. 잘못 적었으면 같은 날 반대로 한 번 더 적습니다. `check-app`이 같다고 나오면 2단계가 끝났다는 증거입니다.

### 미국 주식 (미니스탁)

`KIS_US_ACCOUNT`를 넣고 `stockdash init-db`를 한 번 더 실행한 뒤 `stockdash doctor`에서 "한투 미국 주식"이 ✓인지 봅니다. 그다음 `watch`를 다시 켜면 보유 종목 화면 아래와 종합 현황에 나옵니다.

- **조회만 합니다.** 총평가금액, 수익률, 예측, 주문 한도에는 넣지 않습니다. 예측 모델은 국내 시세로만 학습합니다.
- 손익은 환율까지 계산한 원화와, 환율을 뺀 달러 수익률을 함께 보여줍니다. 세금과 수수료는 빼지 않습니다.
- 손익 추이는 연결한 날부터 쌓입니다.
- 수량 × 현재가가 증권사가 준 평가금액과 1% 넘게 다르면 저장하지 않고 알립니다. 단위를 잘못 읽은 금액을 보여주지 않기 위해서입니다.
- 서버에서는 `deploy/us.conf`의 설명대로 넣습니다.

**휴대폰에서 보기.** 웹 서버는 이 컴퓨터에서만 열립니다. 인터넷에 직접 열지 말고 VPN의 주소 전달 기능(예: `tailscale serve 8000`)을 쓰세요. 그때 쓰는 이름을 `STOCKDASH_HOSTS`에 적어야 열립니다. **아직 로그인이 없으므로** 그 VPN에 들어온 기기는 모두 잔고를 볼 수 있습니다.

화면을 고칠 때는 `stockdash web`을 켜 둔 채 `web/`에서 `npm run dev`를 실행합니다.

## 6. 예측 모델

`backfill`이 끝난 뒤 순서대로 합니다. 결과를 보고 조건을 바꾸지 못하게 순서를 코드로 막아 두었습니다.

```bash
stockdash trials check       # 미래 정보, 가짜 정답, 재현, 매매 규칙 점검
stockdash trials register    # 실험 6개의 번호 받기. 점검을 통과해야 된다
stockdash trials run         # 6개를 실행하고 판정. 끊기면 다시 실행해 이어 간다
stockdash trials show        # 결과. 화면은 http://127.0.0.1:8000/#/model
stockdash train              # 합격한 방법으로 쓸 모델 학습. 합격한 실험이 없으면 거부한다
```

- **`run`은 2026년 하반기의 정답이 모두 나온 뒤에만 됩니다.** 2027년 1월 둘째 주의 공식 시세까지 필요합니다. 그 전에는 며칠까지 필요한지 알려주고 멈춥니다.
- 처음 `run`할 때 자료를 고정합니다. 나중에 정정된 시세가 들어와도 여섯 실험은 같은 자료를 씁니다.
- 성적은 여섯 개가 모두 끝난 뒤에 한꺼번에 나옵니다.
- **합격한 실험이 없을 수 있습니다.** 그때는 조건을 낮추거나 실험을 더하지 않고, 조회 화면만 씁니다.
- `train`은 1월과 7월 첫 거래일 전에 한 번씩 합니다. 새 모델이 기술 점검에 떨어지면 모델을 바꾸지 않습니다.
- 학습한 파일은 `~/.local/state/stockdash/`의 `trials/`와 `models/`에 생깁니다. 저장소에 올리지 마세요.

### 매일 예측 (관찰)

`train`까지 끝나면 `predict`, `lock`, `score`가 매일 돌면서 기록을 쌓습니다. **주문은 하지 않습니다.** 화면은 매수 신호(`#/signals`)와 성적표(`#/scorecard`)입니다.

- 21:00에 실패했으면 다음 날 **07:50 전까지** `stockdash predict`를 다시 실행하면 됩니다. 그 뒤에는 그날 예측을 만들 수 없습니다.
- 저장한 예측은 고칠 수 없습니다. 대상 종목 전부를 저장하고 틀린 것도 전부 채점합니다.
- 메일에는 날짜, 버전, 행 수, 해시만 들어갑니다. 서버에서는 `deploy/mail.conf`의 설명대로 넣습니다.
- 모의투자로 넘어가는 조건은 40거래일 이상, 신호 30건 이상, 그리고 최근 40거래일 동안 저장이 하루도 빠지지 않고 다시 계산한 신호가 모두 같은 것입니다. 하루 빠지면 40거래일을 다시 채워야 합니다.

## 7. 시험

```bash
createdb stockdash_test
TEST_DATABASE_URL="dbname=stockdash_test" pytest
```

`TEST_DATABASE_URL`이 없으면 DB 시험은 건너뜁니다. 시험은 가짜 서버로 돌고 외부에 접속하지 않습니다.

## 8. 아직 확인하지 못한 것

**실제 API는 아직 한 번도 불러 보지 않았습니다.** 개발 환경에 키가 없고 네트워크도 막혀 있어, 응답 모양은 [한국투자증권 공식 예제](https://github.com/koreainvestment/open-trading-api)와 공개 문서를 보고 맞췄습니다. `doctor`가 실패하면 그 줄부터 고쳐야 합니다. 특히 다음을 봐 주세요.

| 항목 | 지금 가정 | 틀리면 |
| --- | --- | --- |
| 공공데이터 V3 응답 | 이전 버전과 필드가 같다 | `doctor`가 V2 주소도 시험하고 어느 쪽이 되는지 알려준다 |
| 한투 일봉의 전일 대비 | 권리락일에는 기준가와의 차이다 | `compare`는 통과해도 권리락일 저녁의 조정이 틀린다. 권리락 표시와 맞지 않으면 알림을 남긴다 |
| 무상·유상증자 비율의 단위 | 배수와 % 둘 다 계산해 가격과 맞는 쪽 | 맞는 쪽이 없으면 확인되지 않은 채로 남는다 |
| 한투 잔고의 현금(`prvs_rcdl_excc_amt`) | 이틀 뒤 결제까지 끝난 현금이고, 주식과 더하면 총평가금액이다 | 화면에 "잔고 합계가 달라요"가 뜬다 |
| 한투 현재가의 기준가(`inter2_sdpr`) | 권리락일에는 어제 종가가 아니라 그날의 기준가다 | 권리락일의 오늘 등락이 틀린다 |
| 미니스탁 잔고 | 체결기준현재잔고(`CTRP6504R`)의 구분 `02`로 나오고, `ccld_qty_smtl1`이 소수점까지 온 수량이다 | `doctor`가 실패하거나 0종목이라고 나온다. 틀린 금액은 저장하지 않는다 |
| 미니스탁 계좌 | `KIS_US_ACCOUNT`에 적은 번호와 앱키로 읽힌다 | `doctor`가 실패한다. 그 계좌로 앱키를 따로 받아 `KIS_US_APP_KEY`에 넣는다 |
| 합병·분할 | 자동으로 확인하지 않는다 | `corp-action` 명령으로 사람이 확인한다 |

알림은 아직 `alert_log` 표에만 쌓입니다. 휴대폰으로 보내는 기능은 5단계에서 만듭니다. 지금 메일로 나가는 것은 예측 해시뿐이고, 실제 메일 서버로는 아직 보내 보지 않았습니다.
