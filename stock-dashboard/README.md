# 국내 주식 대시보드

개인용 국내 주식 대시보드입니다. 지금은 **1단계(데이터 수집)**까지 있습니다. 이 코드에는 주문 기능이 없고, 증권사에는 조회 주소만 부릅니다.

| 폴더 | 내용 |
| --- | --- |
| `docs/` | [기본설계서](docs/01_기본설계서.md), [상세설계서](docs/02_상세설계서.md), [화면 용어](docs/03_화면용어.md) |
| `src/stockdash/` | 수집 프로그램 |
| `db/` | PostgreSQL 스키마와 제약 시험 |
| `screens/` | [화면](screens/대시보드_화면.html) S1·S4·S7·S8, 용어 원본(`terms.json`) |
| `config/market_hours.toml` | 개장·마감 시각. 코드에는 시각이 없다 |
| `deploy/` | 서버에서 시각에 맞춰 돌리는 systemd 파일 |

## 1. 설치

Python 3.12 이상과 PostgreSQL 16이 필요합니다. 7년치 시세는 약 1.4GB입니다.

```bash
cd stock-dashboard
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
createdb stockdash
```

## 2. 키 넣기

| 이름 | 어디서 | 메모 |
| --- | --- | --- |
| `DATA_GO_KR_KEY` | [공공데이터포털 주식시세정보](https://www.data.go.kr/data/15094808/openapi.do) 활용신청 | 인코딩된 키, 원래 키 모두 됩니다 |
| `DART_KEY` | [OpenDART](https://opendart.fss.or.kr) 인증키 신청 | |
| `KIS_APP_KEY`, `KIS_APP_SECRET` | 한국투자증권 KIS Developers | 수집에는 **실전 앱키**를 권합니다. 휴장일과 예탁원 일정은 모의 앱키로 안 될 수 있습니다 |
| `DATABASE_URL` | 직접 | 기본값 `dbname=stockdash` |

이 저장소는 **공개**입니다. 키를 저장소 안의 파일에 적지 마세요. 저장소 밖에 권한 600인 파일로 두고 읽습니다.

```bash
install -m 600 /dev/null ~/.config/stockdash.env    # 여기에 이름=값 을 한 줄씩 적는다
set -a; . ~/.config/stockdash.env; set +a
```

## 3. 처음 한 번

```bash
stockdash init-db     # 표 만들기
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
| 13:30 | `stockdash official` | 어제 공식 시세, 권리 변동, 증권사 종가와 비교 |
| 20:30 | `stockdash evening` | 오늘 시세(종목마다 1건, 약 5분), 지수, 공시 |

여러 번 실행해도 같은 자료가 두 번 쌓이지 않습니다. 서버에서는 `deploy/`의 파일로 예약합니다.

```bash
stockdash status                 # 오늘 작업 결과와 확인할 것
stockdash universe               # 예측 대상 종목 수와 빠진 이유
stockdash corp-action 123450 2026-12-29 confirm --note "공시 20261228000123"
stockdash verify                 # 1단계를 끝내도 되는지
```

`verify`는 **두 출처의 종가 10거래일 일치**와 **예탁원 일정으로 확인된 권리 변동 10건**을 봅니다. 증권사 시세가 하루씩 쌓이므로 10거래일이 지나야 통과합니다.

## 5. 시험

```bash
createdb stockdash_test
TEST_DATABASE_URL="dbname=stockdash_test" pytest
```

`TEST_DATABASE_URL`이 없으면 DB 시험은 건너뜁니다. 시험은 가짜 서버로 돌고 외부에 접속하지 않습니다.

## 6. 아직 확인하지 못한 것

**실제 API는 아직 한 번도 불러 보지 않았습니다.** 개발 환경에 키가 없고 네트워크도 막혀 있어, 응답 모양은 [한국투자증권 공식 예제](https://github.com/koreainvestment/open-trading-api)와 공개 문서를 보고 맞췄습니다. `doctor`가 실패하면 그 줄부터 고쳐야 합니다. 특히 다음을 봐 주세요.

| 항목 | 지금 가정 | 틀리면 |
| --- | --- | --- |
| 공공데이터 V3 응답 | 이전 버전과 필드가 같다 | `doctor`가 V2 주소도 시험하고 어느 쪽이 되는지 알려준다 |
| 한투 일봉의 전일 대비 | 권리락일에는 기준가와의 차이다 | `compare`는 통과해도 권리락일 저녁의 조정이 틀린다. 권리락 표시와 맞지 않으면 알림을 남긴다 |
| 무상·유상증자 비율의 단위 | 배수와 % 둘 다 계산해 가격과 맞는 쪽 | 맞는 쪽이 없으면 확인되지 않은 채로 남는다 |
| 합병·분할 | 자동으로 확인하지 않는다 | `corp-action` 명령으로 사람이 확인한다 |

알림은 아직 `alert_log` 표에만 쌓입니다. 이메일이나 휴대폰으로 보내는 기능은 4~5단계에서 만듭니다.
