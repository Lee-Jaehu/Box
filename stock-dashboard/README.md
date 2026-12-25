# 국내 주식 대시보드

개인용 국내 주식 대시보드입니다. 지금은 **5단계(모의투자 자동매매)**의 코드까지 있습니다. 예측 모델을 아직 실제 자료로 실험하지 않았으므로, 합격한 모델이 나오기 전에는 매일의 예측이 비어 있고 모의투자는 연습만 됩니다. 미국 주식(미니스탁)은 잔고와 보유 종목의 일봉 차트만 보여줍니다. **실계좌로 주문하는 기능은 없습니다.** 실계좌는 조회만 하고, 주문은 한국투자증권 모의투자 서버로만 보냅니다.

| 폴더 | 내용 |
| --- | --- |
| `docs/` | [기본설계서](docs/01_기본설계서.md), [상세설계서](docs/02_상세설계서.md), [화면 용어](docs/03_화면용어.md), [분석엔진 설계서](docs/04_분석엔진_설계서.md)(세컨브레인과 에이전트. 장중 움직임 나누기와 이유 찾기까지 만들었음), [영향 요소 검증 설계서](docs/05_영향요소_검증_설계서.md), [급등 관찰 설계서](docs/07_급등_관찰_설계서.md), [장중 감지 설계서](docs/08_장중_감지_설계서.md), [모의투자 설계서](docs/09_모의투자_설계서.md), [개선 방향](docs/06_개선_방향.md)(다음에 만들 것과 순서) |
| `src/stockdash/` | 수집 프로그램과 화면용 API. `model/`에 특징, 학습, 백테스트, 판정, 매일 예측. `brain/`에 영향 요소의 시험과 점검, 장중 움직임 나누기, 이유 찾기, AI. `screen/`에 조건 검색의 정보와 과거 성적, `surge/`에 급등 관찰의 후보, 연구, 모델과 장중 감지, `trade/`에 모의투자의 주문 프로그램과 고장 훈련 |
| `web/` | 화면 S1 내 자산, S2 5거래일 예측, S4 보유 종목, S5 예측 성과·예측 기록, S7 종목 검색, S8 모델 검증, S9 변동 원인, S10 영향 요인·요인 검증, S11 데이터 상태, S12 아침 요약, S13 조건 검색, S14 급등 관찰·급등 연구, 모의투자 (React) |
| `db/` | PostgreSQL 스키마와 제약 시험. `draft/`는 분석엔진의 설계 초안이라 `init-db`가 읽지 않는다 |
| `screens/` | 처음 설계 그림(색과 말투는 지금 화면과 다름): [화면 설계 그림](screens/대시보드_화면.html) S1·S4·S7·S8, [분석 화면 그림](screens/분석_화면.html) S9, 용어 원본(`terms.json`) |
| `config/` | 개장·마감 시각(`market_hours.toml`), 수수료와 세금(`costs.toml`), 백테스트용 시기별 세율과 호가 단위(`market_rules.toml`). 코드에는 이 값이 없다. 분석엔진이 매일 받는 환율·지수·금리 목록(`macro.toml`), 설계의 영향 항목(`factors.csv`)과 첫 관계(`edges_seed.csv`), 영향 요소를 시험할 업종 묶음(`groups.toml`) |
| `deploy/` | 서버에서 시각에 맞춰 돌리는 systemd 파일. `wsl.sh`는 Windows의 WSL에서 한 번에 켜는 스크립트 |

## 1. 설치

Python 3.12 이상, PostgreSQL 16, Node.js 22가 필요합니다. 7년치 시세는 약 1.4GB이고, 모델 실험에는 메모리 8GB 이상을 권합니다. macOS에서는 LightGBM이 쓰는 `libomp`가 따로 필요합니다(`brew install libomp`).

```bash
cd stock-dashboard
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
createdb stockdash
(cd web && npm ci && npm run build)    # 화면 만들기
```

**Windows**는 WSL의 Ubuntu 안에 설치합니다. PowerShell에서 `wsl --install -d Ubuntu-24.04`로 설치하고, 필요한 것은 Ubuntu 안에서 받습니다. 코드는 Windows 폴더(`/mnt/c/...`)가 아니라 Ubuntu의 홈 폴더에 두세요. Node.js는 따로 설치하지 않아도 됩니다. 매일 자동 실행을 켤 때 화면도 함께 만듭니다(4절).

```bash
sudo apt update && sudo apt install -y git python3-venv postgresql libgomp1
sudo -u postgres createuser -s $USER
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
| `KIS_PAPER_APP_KEY`, `KIS_PAPER_APP_SECRET`, `KIS_PAPER_ACCOUNT` | 한국투자증권 앱에서 모의투자를 신청한 뒤 KIS Developers에서 **모의투자용으로 따로** 받은 앱키와 계좌번호 | 선택. 모의투자 자동매매에만 씁니다(13절). 위의 실전 앱키나 계좌와 같으면 실행되지 않습니다 |
| `DATABASE_URL` | 직접 | 기본값 `dbname=stockdash` |
| `MAIL_HOST`, `MAIL_PORT`, `MAIL_USER`, `MAIL_PASSWORD`, `MAIL_TO` | 쓰는 메일의 SMTP 설정 | 선택. 예측 해시와 아침 요약 알림을 나에게 보낼 때만 씁니다. 포트는 465(기본)나 587, `MAIL_TO`가 없으면 `MAIL_USER`에게 보냅니다. 앱 비밀번호를 쓰세요 |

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
| 06:40, 08:20 | `stockdash brief` | 해외 값, 공시, 뉴스 제목을 받고 아침 요약 만들기. 08:20에는 달라진 것이 있을 때만 새로 만든다 |
| 07:30 | `stockdash prep` | 거래정지·관리종목·투자경고, 공시 |
| 07:50 | `stockdash lock` | 오늘 예측을 잠그고 해시를 메일로 보내기 |
| 13:30 | `stockdash official` | 어제 공식 시세, 권리 변동, 증권사 종가와 비교 |
| 13:50 | `stockdash score` | 어제 예측을 공식 시세로 다시 계산해 비교, 5거래일 지난 예측 채점 |
| 20:30 | `stockdash evening` | 오늘 시세(종목마다 1건, 약 5분), 지수, 공시, 시장 요약, 마감 잔고 |
| 21:00 | `stockdash predict` | 다음 거래일 예측 저장. 합격한 모델이 없으면 아무것도 하지 않는다 |
| 21:10 | `stockdash collect` | 분석엔진 자료 쌓기(7절). 25~30분 |
| 22:05 | `stockdash moves` | 업종 지수 종가와 하루의 변동 모양. 다음 날 움직임을 나눌 준비(9절) |
| 22:20 | `stockdash factors` | 영향 요소 검증(8절). 달마다 시험하고 거래일마다 점검한다 |
| 22:40 | `stockdash screen` | 새로 나온 재무 자료, 조건 검색 자료, 저장한 조건에 걸린 종목(10절) |
| 22:50 | `stockdash surge` | 급등 관찰 후보를 적고 건수만 메일로 보내기(11절) |
| 매시 5분 | `stockdash news` | 뉴스와 공시 제목 |
| 늘 | `stockdash watch` | 장중 10초마다 잔고와 현재가, 1분마다 움직임 나누기와 새 공시. 미국 주식 잔고와 일봉은 국내 장이 닫힌 동안 10분마다 |
| 늘 | `stockdash spot` | 장중 1분마다 대상 종목 전체를 보고 조건에 맞는 종목을 적기. 마감 뒤 채점(12절) |
| 늘 | `stockdash paper` | 모의투자 자동매매. 정한 시각에 모의투자 계좌로만 주문(13절) |
| 늘 | `stockdash why` | 크게 움직인 종목의 이유 찾기. AI를 켤 때만(9절) |
| 늘 | `stockdash web` | 화면 |

여러 번 실행해도 같은 자료가 두 번 쌓이지 않습니다. 서버에서는 `deploy/`의 파일로 예약합니다. 화면은 다른 계정으로 돌립니다. 그 계정은 DB에서 관심종목과 '지금 보는 종목' 표시를 바꾸고, 조건 검색의 기록과 모의투자 요청을 더할 수만 있습니다.

```bash
sudo useradd --system stockdash_web
sudo -u postgres createuser stockdash_web
sudo -u stockdash psql stockdash -f deploy/web_role.sql     # init-db 다음에. 조건 검색과 모의투자를 더할 때 한 번씩 더
```

### Windows에서 매일 자동 실행

위의 표를 WSL의 Ubuntu가 시각에 맞춰 돌리고, Windows는 WSL이 꺼지지 않게만 합니다. 2절의 키 네 개를 넣고 3절의 `backfill`을 한 번 끝낸 뒤에 켭니다.

**① Ubuntu에서** `stock-dashboard` 폴더에 들어가 실행합니다.

```bash
bash deploy/wsl.sh        # 켜기. 키를 바꾼 뒤에도 다시 실행한다
bash deploy/wsl.sh off    # 모두 끄기. 받은 자료와 키는 그대로 둔다
```

`deploy/`의 서버용 파일을 이 PC의 폴더와 계정에 맞게 바꿔 예약합니다. 화면과 장중 감지는 늘 켜 두고, 장중 잔고는 `KIS_ACCOUNT`, 모의투자는 `KIS_PAPER_*`, 이유 찾기는 `LLM_MODEL`이 있을 때만 켭니다. 화면은 관심종목과 요청만 쓸 수 있는 DB 계정으로 돌고 증권사 키를 받지 않습니다.

**② Windows에서** 시작 메뉴의 PowerShell을 '관리자 권한으로 실행'하고 붙여넣습니다. WSL은 열린 창이 없으면 예약한 작업이 있어도 꺼지므로, 로그인할 때 WSL을 켜 두는 작업을 등록하고 PC의 절전을 끕니다.

```powershell
$run  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument '-NoProfile -WindowStyle Hidden -Command "wsl.exe -d Ubuntu-24.04 --exec sleep infinity"'
$when = @((New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"),
          (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Days 3650)))
$how  = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "stockdash" -Action $run -Trigger $when -Settings $how -Force
Start-ScheduledTask -TaskName "stockdash"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

- 노트북이면 전원을 연결해 두고, 제어판의 전원 옵션에서 '덮개를 닫을 때'를 '아무 것도 안 함'으로 바꿉니다.
- **PC가 다시 시작되면 한 번 로그인해야 이어집니다.** 화면 잠금은 괜찮습니다. 꺼져 있던 동안의 작업은 켜질 때 한 번씩 따라잡지만, 07:50의 예측 잠금과 장중에 보는 것은 되돌릴 수 없습니다.
- 메모리는 16GB를 권합니다. WSL은 처음 설정으로 PC 메모리의 절반까지만 쓰고, 모델 실험에는 8GB가 필요합니다.
- 확인: Ubuntu 창을 모두 닫고 1분 뒤 브라우저에서 `http://localhost:8000`이 열리면 됩니다. 다음 날 `stockdash status`로 결과를, `systemctl list-timers 'stockdash*'`로 다음 시각을 봅니다.
- 새 코드를 받을 때: `git pull && pip install -e . && bash deploy/wsl.sh`
- 그만둘 때: `bash deploy/wsl.sh off`, PowerShell에서 `Unregister-ScheduledTask -TaskName "stockdash"`.
- ①은 Ubuntu 24.04의 systemd로 확인했습니다. **②와 실제 WSL에서는 돌려 보지 못했습니다.**

### 그 밖의 명령

```bash
stockdash status                 # 오늘 작업 결과와 확인할 것
stockdash universe               # 예측 대상 종목 수와 빠진 이유
stockdash corp-action 123450 2026-12-29 confirm --note "공시 20261228000123"
stockdash verify                 # 1단계를 끝내도 되는지
```

`verify`는 **두 출처의 종가 10거래일 일치**와 **예탁원 일정으로 확인된 권리 변동 10건**을 봅니다. 증권사 시세가 하루씩 쌓이므로 10거래일이 지나야 통과합니다.

## 5. 화면

`stockdash watch`와 `stockdash web`을 각각 켜 두고 `http://127.0.0.1:8000`을 엽니다.

- 위 메뉴의 앞 여덟 개는 투자할 때 보는 화면이고, '분석 엔진'은 모델, 요인, 예측 기록, 데이터를 관리하는 화면입니다. 명령어는 분석 엔진에만 나옵니다.
- 자료가 늦거나 합계가 다르면 오른쪽 위에 경고가 나옵니다. 누르면 자료마다 언제까지 받았는지와 고치는 명령이 나옵니다(`#/sources`). 문제가 없으면 받은 시각만 보입니다.
- 설정(`#/more`)에서 화면 모드(시스템 설정, 밝게, 어둡게), 용어 표시, 내 자산 화면에 보일 구역과 순서를 고릅니다.
- 일봉 차트는 끌어서 옮기고 +, − 버튼이나 Ctrl+휠로 확대합니다. 보유 종목 표는 제목을 누르면 정렬됩니다.
- 관심종목은 서버에 저장되어 PC와 휴대폰이 같습니다. 30개까지 넣을 수 있고, 전에 브라우저에 두었던 목록은 종목 화면을 처음 열 때 옮깁니다. 설정, 차트, 표 정렬은 브라우저마다 따로 저장됩니다.
- 화면은 DB만 읽습니다. 웹 서버는 증권사 키를 쓰지 않고 증권사에 접속하지 않습니다.
- 수익률은 `watch`를 켠 뒤의 마감 기록부터 셉니다. 과거 수익률은 채우지 않습니다.
- 사고판 금액으로 설명되지 않는 현금 변화가 있으면 수익률을 비우고 "입출금 확인 필요"로 알립니다. 입출금이면 적어 주세요.

```bash
stockdash cash-flow 2027-01-14 입금 1000000 --note "추가 입금"   # 입금, 출금, 배당, 이자
stockdash check-app 5,045,000    # 장 마감 뒤 증권사 앱의 총평가금액과 1원까지 같은지
```

입출금 기록은 지울 수 없습니다. 잘못 적었으면 같은 날 반대로 한 번 더 적습니다. `check-app`이 같다고 나오면 2단계가 끝났다는 증거입니다.

### 아침 요약

거래일 06:40에 밤사이 시장, 내 종목의 새 공시, 다가오는 일정, 주의할 것, 바뀐 영향 관계를 한 장으로 만듭니다. 내 자산 화면의 '아침 요약'에서 열거나 `#/brief`로 엽니다. 줄마다 원문 링크와 자료 기준일이 있고, 없는 줄은 저장되지 않습니다.

```bash
stockdash init-db            # 새 표 더하기
stockdash brief              # 지금 만들기. 휴장일에는 만들지 않는다
stockdash brief --show       # 오늘 요약을 글로 보기
stockdash verify brief       # 최근 20거래일: 06:50까지 만들었는지, 저장한 숫자가 원본과 같은지
```

- `MAIL_*`을 넣으면 "아침 요약 작성 완료"만 메일로 보냅니다. 종목과 금액은 넣지 않습니다.
- AI를 켜면(8절의 네 줄) 줄을 이어 적은 문장이 'AI 요약' 꼬리표와 함께 붙습니다. AI에는 해외 값과 **섞은 국내 종목 30개**의 이름과 공시 제목만 갑니다. 보유 종목인지, 얼마를 가졌는지, 어떤 미국 종목이 있는지는 보내지 않습니다. 비용은 8절과 같은 하루 한도에서 나갑니다.
- 뉴스는 증권사가 원문 주소를 주지 않아 화면 맨 아래에 제목만 접어 둡니다.
- 서버에서는 `deploy/stockdash-brief.timer`를 켭니다. 메일과 AI 설정은 `stockdash@brief.service.d/`에도 넣습니다.

### 미국 주식 (미니스탁)

`KIS_US_ACCOUNT`를 넣고 `stockdash init-db`를 한 번 더 실행한 뒤 `stockdash doctor`에서 "한투 미국 주식"과 "한투 미국 일봉"이 ✓인지 봅니다. 그다음 `watch`를 다시 켜면 보유 종목 화면 아래와 내 자산 화면에 나옵니다. 종목 이름을 누르면 일봉 차트가 열립니다.

- **조회만 합니다.** 국내 계좌 평가액, 수익률, 예측, 주문 한도에는 넣지 않습니다. 예측 모델은 국내 시세로만 학습합니다.
- 손익은 환율까지 계산한 원화와, 환율을 뺀 달러 수익률을 함께 보여줍니다. 세금과 수수료는 빼지 않습니다.
- 손익 추이는 연결한 날부터 쌓입니다.
- 일봉은 **가진 종목만** 받습니다. 처음 받을 때 1년치가 한꺼번에 들어옵니다. 가격은 달러, 날짜는 뉴욕 기준이고 20일·60일 평균, 거래량, 내 평단을 함께 그립니다.
- 미국 정규장이 열려 있으면 10분마다 새로 받고, 장이 끝나면 종가로 한 번 더 받습니다.
- 수량 × 현재가가 증권사가 준 평가금액과 1% 넘게 다르면 저장하지 않고 알립니다. 단위를 잘못 읽은 금액을 보여주지 않기 위해서입니다.
- 서버에서는 `deploy/us.conf`의 설명대로 넣습니다.

**휴대폰에서 보기.** 웹 서버는 이 컴퓨터에서만 열립니다. 인터넷에 직접 열지 말고 VPN의 주소 전달 기능(예: `tailscale serve 8000`)을 쓰세요. 그때 쓰는 이름을 `STOCKDASH_HOSTS`에 적어야 열립니다. **아직 로그인이 없으므로** 그 VPN에 들어온 기기는 모두 잔고를 볼 수 있습니다.

화면을 고칠 때는 `stockdash web`을 켜 둔 채 `web/`에서 `npm run dev`를 실행합니다.

## 6. 예측 모델

`backfill`이 끝난 뒤 순서대로 합니다. 결과를 보고 조건을 바꾸지 못하게 순서를 코드로 막아 두었습니다.

```bash
stockdash history            # 수급과 환율·금리를 어디까지 되받을 수 있는지. 실험이 6개인지 8개인지 정해진다
stockdash trials check       # 미래 정보, 가짜 정답, 재현, 매매 규칙 점검
stockdash trials register    # 실험의 번호 받기. 위의 두 점검을 통과해야 된다
stockdash trials run         # 모두 실행하고 판정. 끊기면 다시 실행해 이어 간다
stockdash trials show        # 결과. 화면은 http://127.0.0.1:8000/#/model
stockdash train              # 합격한 방법으로 쓸 모델 학습. 합격한 실험이 없으면 거부한다
```

- **`history`가 8개로 정하면 지금은 등록할 수 없습니다.** 7·8번의 입력(수급, 환율·금리)을 아직 만들지 않았고, 6개를 먼저 돌려 보고 두 개를 더할 수는 없습니다.
- **`run`은 2026년 하반기의 정답이 모두 나온 뒤에만 됩니다.** 2027년 1월 둘째 주의 공식 시세까지 필요합니다. 그 전에는 며칠까지 필요한지 알려주고 멈춥니다.
- 처음 `run`할 때 자료를 고정합니다. 나중에 정정된 시세가 들어와도 모든 실험이 같은 자료를 씁니다.
- 성적은 모두 끝난 뒤에 한꺼번에 나옵니다.
- **합격한 실험이 없을 수 있습니다.** 그때는 조건을 낮추거나 실험을 더하지 않고, 조회 화면만 씁니다.
- `train`은 1월과 7월 첫 거래일 전에 한 번씩 합니다. 새 모델이 기술 점검에 떨어지면 모델을 바꾸지 않습니다.
- 학습한 파일은 `~/.local/state/stockdash/`의 `trials/`와 `models/`에 생깁니다. 저장소에 올리지 마세요.

### 매일 예측 (관찰)

`train`까지 끝나면 `predict`, `lock`, `score`가 매일 돌면서 기록을 쌓습니다. **주문은 하지 않습니다.** 화면은 5거래일 예측(`#/signals`), 예측 성과(`#/scorecard`), 예측 기록(`#/records`)입니다.

- 21:00에 실패했으면 다음 날 **07:50 전까지** `stockdash predict`를 다시 실행하면 됩니다. 그 뒤에는 그날 예측을 만들 수 없습니다.
- 저장한 예측은 고칠 수 없습니다. 대상 종목 전부를 저장하고 틀린 것도 전부 채점합니다.
- 메일에는 날짜, 버전, 행 수, 해시만 들어갑니다. 서버에서는 `deploy/mail.conf`의 설명대로 넣습니다.
- 모의투자로 넘어가는 조건은 40거래일 이상, 신호 30건 이상, 그리고 최근 40거래일 동안 저장이 하루도 빠지지 않고 다시 계산한 신호가 모두 같은 것입니다. 하루 빠지면 40거래일을 다시 채워야 합니다.

## 7. 분석엔진 자료 쌓기

[분석엔진](docs/04_분석엔진_설계서.md)의 첫 단계입니다. 쌓은 자료는 8절의 영향 요소 검증이 씁니다. **추정 실적, ETF 유통 주수, 국내 금리는 지난 값을 되받을 수 없으므로** 일찍 켤수록 좋습니다.

```bash
stockdash init-db            # 새 표 더하기
stockdash doctor             # 새로 부르는 조회가 되는지. 심볼이 틀리면 맞는 후보를 보여준다
stockdash collect            # 오늘 밤부터 매일. 전 종목의 수급, 추정 실적, ETF 주수, 환율·금리
stockdash news               # 매시간
stockdash history            # 자료마다 되받을 수 있는 첫날 (`backfill`이 끝난 뒤)
stockdash history --fill     # 2020년부터 받기. 끊기면 다시 실행해 이어 간다
stockdash verify collect     # 최근 10거래일에 빠진 날
```

- `collect`는 장이 끝나고 3시간이 지난 거래일까지만 저장합니다. 장중에 돌려도 덜 찬 값이 들어가지 않습니다.
- `history --fill`은 상장폐지된 종목까지 받습니다. 재무 자료(OpenDART)도 함께 받으므로 `DART_KEY`가 필요합니다. 신용잔고만 약 15만 건이라 4시간 넘게 걸리고, 다 받으면 DB가 약 4GB 늡니다. 매일 도는 20:30~21:50은 피하세요.
- `verify collect`가 통과하면 A단계가 끝났다는 증거입니다. 10거래일이 지나야 합니다.
- 뉴스는 제목만 저장하고 본문은 받지 않습니다. 저장한 자료를 저장소에 올리지 마세요.

## 8. 영향 요소 검증

무엇이 주가와 함께 움직이는지 달마다 다시 시험하고, 그 힘이 남아 있는지 거래일마다 점검합니다. 결과는 영향 요인 화면(`#/factors`), 종목 화면, 예측 근거 옆에 나오고, 시험한 수와 정할 가설은 요인 검증 화면(`#/tests`)에 있습니다. 방법과 한계는 [설계서](docs/05_영향요소_검증_설계서.md)에 있습니다.

```bash
stockdash init-db                 # 새 표 더하기
stockdash factors                 # 매일 22:20. 이번 달 시험을 안 했으면 시험하고, 점검한다
stockdash factors list            # 확인된 것, 새로 찾은 것, 정할 가설
stockdash factors show 'PRED:ret_5:전체 종목:5'
stockdash factors add SENS WTI 항공 0 --when KRW_WEAK --sign - --why '연료비와 달러 비용이 함께 올라요'
stockdash factors approve SENS:USDKRW:자동차:0:KRW_WEAK      # 받아들이지 않으려면 reject와 --why
```

- 첫 시험에는 **2년 넘는 시세**가 필요합니다. `backfill`과 `history --fill`을 먼저 끝내세요. 자료가 없는 요소는 빼고 시험합니다.
- 전 종목 7년치면 시험 한 번에 3분쯤 걸리고 메모리를 3GB 넘게 씁니다(가짜 자료로 잰 값).
- **'확인'은 원인이라는 뜻이 아니고, 예측 모델의 입력을 자동으로 바꾸지도 않습니다.** 새로 확인된 정보는 다음 실험의 후보입니다.

**AI는 선택입니다.** 켜면 달마다 한 번, 새로 찾은 관계의 까닭과 다른 설명, 다음에 시험할 가설을 적습니다. 보유 종목, 금액, 종목 이름은 보내지 않습니다. 끄면 시험과 점검만 합니다.

```bash
pip install -e '.[agent]'
# ~/.config/stockdash.env 에 네 줄: ANTHROPIC_API_KEY, LLM_MODEL, LLM_PRICE_IN, LLM_PRICE_OUT (단가는 토큰 100만 개의 달러)
```

하루 비용 한도는 2달러이고 DB가 막습니다. 서버에서는 `deploy/llm.conf`의 설명대로 넣습니다.

## 9. 변동 원인

장중에 지켜보는 종목이 움직이면 **시장, 업종, 확인된 요소를 따라 움직인 몫**과 **설명되지 않는 몫**으로 1분마다 나눕니다. 설명되지 않는 몫이 평소의 3.5배를 넘으면 공시와 뉴스 제목에서 이유를 찾습니다. 변동 원인 화면(`#/analysis`), 내 자산 화면의 '주요 변동 종목', 종목 화면에 나옵니다. 화면에서는 설명되지 않는 몫을 '미설명 변동'으로 적습니다.

```bash
stockdash init-db            # 새 표 더하기
stockdash doctor             # '업종 지수', '지금 환율', '지난 분봉', '업종 일봉'이 ✓인지
stockdash moves              # 처음 한 번은 60거래일을 받아 10분 넘게 걸린다. 그 뒤는 매일 22:05
stockdash watch              # 켜 두었으면 다시 켠다. 이제 DART_KEY도 필요하다
stockdash why                # 이유 찾기. 8절의 네 줄을 넣고 따로 켜 둔다
stockdash verify moves       # 최근 20거래일: 합이 맞는지, 헛울림이 하루 2번 이하인지
stockdash moves --threshold 4   # 헛울림이 많으면 문턱을 올린다
```

- 보유 종목, 관심종목, 지금 화면에서 보는 종목을 합쳐 30개까지 지켜봅니다. 시세가 120거래일보다 짧은 종목은 나누지 않습니다.
- 하나라도 받지 못하면 0으로 채우지 않고 까닭("업종 지수 미수신" 등)을 적습니다. 권리락일과 거래정지도 나누지 않습니다.
- **이유는 원인이 아닙니다.** 먼저 알려졌고 시각과 크기가 맞는 소식을 뜻합니다. 문장마다 근거가 있고, 숫자가 근거와 다르거나 움직인 뒤에 나온 소식을 이유로 든 답은 버립니다.
- `why`를 켜지 않아도 나눈 숫자와 공시·뉴스 제목은 나옵니다. 켜면 크게 움직인 종목과 지켜보는 같은 업종 종목의 이름, 공시, 뉴스 제목, 움직인 비율이 AI 업체로 갑니다. 보유 여부, 수량, 금액은 보내지 않습니다.
- 비용은 한 번에 최대 0.50달러를 잡아 두고, 8절과 같은 하루 2달러 한도에서 나갑니다. 한도에 닿으면 그날은 숫자만 나옵니다.
- 뉴스는 한국투자증권이 주는 제목뿐이라 원문 주소가 없습니다. 제목에 없는 소식은 찾지 못합니다.
- 서버에서는 `deploy/stockdash-moves.timer`와 `deploy/stockdash-why.service`를 켜고, `stockdash-watch.service`를 새 파일로 바꿉니다. AI 설정(`llm.conf`)은 `stockdash-why.service.d/`에도 넣습니다.

## 10. 조건 검색

종목 정보로 조건을 만들면 지금 맞는 종목이 나오고, 그 조건이 과거에도 통했는지 볼 수 있습니다(`#/screen`). 규칙과 재는 방법은 [개선 방향 2.5절](docs/06_개선_방향.md)에 있습니다.

```bash
stockdash init-db            # 새 표 더하기. 서버에서는 deploy/web_role.sql도 다시 실행한다
stockdash doctor             # 'OpenDART 재무 자료'가 ✓인지
stockdash history --fill     # 2018년 사업보고서부터 재무 자료 받기. 이미 받은 자료는 넘어간다
stockdash screen             # 조건 자료 만들기. 그 뒤는 매일 22:40
stockdash verify screen      # 미래 자료가 섞이지 않았는지, 재무 자료가 맞는지, 20거래일 밤마다 만들었는지
```

- **과거 성적은 예측 모델의 실험을 등록한 뒤에 열립니다**(6절의 `trials register`). 먼저 보면 같은 기간의 성적을 알고 실험을 고치게 되기 때문입니다. 맞는 종목 찾기는 그 전에도 됩니다.
- 종목만 찾는 것은 세지 않습니다. '과거 성적 조회'를 누르면 시험 하나로 세고, 숫자만 조금 바꾼 조건도 따로 셉니다. 많이 시험할수록 '확인'이 되기 어려워집니다.
- 마지막 250거래일은 가려 둡니다. **조건을 저장하면 한 번 열리고 되돌릴 수 없습니다.** 그 뒤의 성적은 저장한 다음 거래일부터 쌓입니다.
- 30건이 안 되면 횟수만 나옵니다. '확인'도 앞으로 오른다는 뜻이 아니고, 예측 모델에 자동으로 들어가지 않습니다.
- 메모리를 3GB 가까이 쓰고 20초쯤 걸립니다(전 종목 7년치 크기의 가짜 자료로 잰 값).
- 서버에서는 `deploy/stockdash-screen.timer`를 켭니다.

## 11. 급등 관찰

급등하기 전의 모습을 보이는 종목을 매일 밤 적고, 그 뒤에 어떻게 됐는지 모의 매매로 채점합니다(`#/surge`). 급등한 종목을 거꾸로 좇은 연구와 모델 실험은 `#/surge-study`에 있습니다. **주문은 하지 않습니다.** 규칙과 재는 방법은 [급등 관찰 설계서](docs/07_급등_관찰_설계서.md)에 있습니다.

```bash
stockdash init-db            # 새 표 더하기
stockdash screen --again     # 새 정보가 들어간 조건 검색 자료 다시 만들기
stockdash surge register     # 급등·급락 모델 실험 4개 등록. 6절의 trials register 다음에
stockdash surge              # 오늘의 후보. 그 뒤는 매일 22:50
stockdash surge study        # 급등 사례 연구. 가려 둔 250거래일이 열리고 되돌릴 수 없다
stockdash surge run          # 2026년 하반기의 정답이 나온 뒤 한 번. 네 실험을 모두 돌린다
stockdash surge show         # 후보, 연구, 실험 결과를 글로 보기
stockdash verify surge       # 20거래일 빠짐없이 적었는지
```

- **급등 확률은 기준을 통과한 모델이 있을 때만 나옵니다.** 없으면 닮은 과거 사례의 비율만 나옵니다.
- 후보는 장이 열리기 전에만 적을 수 있고 고칠 수 없습니다. 하루를 놓치면 그날은 비어 있습니다.
- 알림은 대시보드를 열어 둔 브라우저와 메일로 갑니다. 둘 다 건수만 적습니다. 메일을 켜려면 `mail.conf`를 `stockdash@surge.service.d/`에도 넣습니다.
- 메모리를 4GB 가까이 쓰고, `surge run`은 30분쯤 걸립니다(전 종목 7년치 크기의 가짜 자료로 잰 값).
- 서버에서는 `deploy/stockdash-surge.timer`를 켜고 `stockdash@.service`를 새 파일로 바꿉니다.

## 12. 장중 감지

장이 열린 동안 1분마다 대상 종목 전체의 현재가를 보고, 조건에 맞는 순간을 적은 뒤 그날 종가로 채점합니다(`#/surge/spot`). **급등 전 징후와 이미 오른 종목은 다른 조건으로 나눠 따로 셉니다. 주문은 하지 않습니다.** 조건과 판정 기준은 [장중 감지 설계서](docs/08_장중_감지_설계서.md)에 있습니다.

```bash
stockdash init-db              # 새 표 더하기
stockdash spot                 # 늘 켜 둔다. 전날 밤의 screen이 끝나 있어야 한다
stockdash spot show            # 오늘 감지한 종목과 조건마다의 성적
stockdash spot past --days 20  # 지난 분봉으로 되돌려 보기. 장이 끝난 뒤에만
stockdash verify spot          # 20거래일 빠짐없이 봤는지
```

- **처음에는 기록만 합니다.** 장중에 본 날이 20거래일 쌓일 때마다 조건별로 판정하고, 통과한 조건만 건수를 알립니다.
- 되돌려 본 기록은 화면의 '과거 재현'에 따로 나오고 판정에 넣지 않습니다. 하루 치에 종목마다 4번을 부르므로 1,000종목이면 7분쯤 걸립니다.
- 서버에서는 `deploy/stockdash-spot.service`를 켭니다. 통과한 뒤 메일을 받으려면 `mail.conf`를 `stockdash-spot.service.d/`에도 넣습니다.

## 13. 모의투자 자동매매

정한 전략의 후보를 정한 시각에 한국투자증권 **모의투자 계좌로** 자동으로 사고팝니다(`#/paper`). 승인을 기다리지 않습니다. 멈추려면 화면의 '긴급 정지'나 `stockdash paper halt`를 씁니다. 규칙과 정지 조건은 [모의투자 설계서](docs/09_모의투자_설계서.md)에 있습니다.

```bash
stockdash init-db                        # 새 표 더하기. 서버에서는 deploy/web_role.sql도 다시 실행한다
stockdash paper check                    # 모의투자 서버에 접속되는지. 주문은 보내지 않는다
stockdash paper drill                    # 고장 훈련 6종. 가짜 증권사로 하고, 모두 통과해야 시작할 수 있다
stockdash paper                          # 주문 프로그램. 늘 켜 둔다
stockdash paper start                    # 고를 수 있는 전략. 다른 창에서
stockdash paper start surge:volume       # 시작. 화면의 '연습 시작'과 같다
stockdash paper show                     # 상태, 오늘의 주문, 소액 실전 조건
stockdash paper halt                     # 긴급 정지. 미체결 주문도 모두 취소한다
stockdash paper release --why "앱에서 수량 확인함"    # 정지 해제. 사유는 5자 이상
stockdash paper end                      # 새로 사지 않고, 다음 매도 시각에 모두 판 뒤 끝내기
stockdash verify paper                   # 20거래일 빠짐없이 돌았고 계좌와 맞는지
```

- **지금은 '연습'만 됩니다.** 합격한 예측 모델과 40거래일의 관찰 기록이 없기 때문입니다. 연습은 급등 관찰의 후보로 하고, 11절의 `surge`가 전날 밤에 돌아 있어야 합니다. 연습 기록은 소액 실전 심사에 쓰지 않습니다.
- 시작할 때 모의투자 계좌가 비어 있어야 합니다. 그 계좌에서 앱으로 직접 사고팔면 전체 정지합니다.
- 개장 10분 뒤에 사고팔고, 20분 뒤에 남은 주문을 취소합니다. 종목마다 200만 원, 모두 2,000만 원까지입니다.
- 계좌와 기록이 다르거나, 접수 여부를 10분 동안 모르거나, 증권사와 30초 넘게 끊기면 전체 정지합니다. 끊긴 것은 다시 이어지고 수량이 맞으면 저절로 풀리고, 나머지는 사람이 풉니다.
- **프로그램이 꺼져 있으면 긴급 정지도 처리되지 않습니다.** 그때는 증권사 앱에서 미체결 주문을 취소하세요.
- 모의투자의 체결은 실제 시장과 달라서, 수익률로 전략의 좋고 나쁨을 판단하지 않습니다.
- 화면에 로그인이 아직 없으므로, 화면을 열 수 있는 사람은 모의투자를 시작하고 멈출 수 있습니다.
- 서버에서는 `deploy/stockdash-paper.service`를 켭니다. 모의투자 키 셋은 다른 키와 같은 방법으로 `/etc/stockdash/`에 두고, 전체 정지를 메일로 받으려면 `mail.conf`를 `stockdash-paper.service.d/`에도 넣습니다.

## 14. 시험

```bash
createdb stockdash_test
TEST_DATABASE_URL="dbname=stockdash_test" pytest
```

`TEST_DATABASE_URL`이 없으면 DB 시험은 건너뜁니다. 시험은 가짜 서버로 돌고 외부에 접속하지 않습니다.

## 15. 아직 확인하지 못한 것

**키가 필요한 API는 아직 한 번도 불러 보지 않았습니다.** 키 없이 받는 한국투자증권 종목 파일과 미국 재무부 금리만 실제로 확인했습니다. 나머지는 개발 환경에 키가 없어, 응답 모양은 [한국투자증권 공식 예제](https://github.com/koreainvestment/open-trading-api)와 공개 문서를 보고 맞췄습니다. `doctor`가 실패하면 그 줄부터 고쳐야 합니다. 특히 다음을 봐 주세요.

| 항목 | 지금 가정 | 틀리면 |
| --- | --- | --- |
| 공공데이터 V3 응답 | 이전 버전과 필드가 같다 | `doctor`가 V2 주소도 시험하고 어느 쪽이 되는지 알려준다 |
| 한투 일봉의 전일 대비 | 권리락일에는 기준가와의 차이다 | `compare`는 통과해도 권리락일 저녁의 조정이 틀린다. 권리락 표시와 맞지 않으면 알림을 남긴다 |
| 무상·유상증자 비율의 단위 | 배수와 % 둘 다 계산해 가격과 맞는 쪽 | 맞는 쪽이 없으면 확인되지 않은 채로 남는다 |
| 한투 잔고의 현금(`prvs_rcdl_excc_amt`) | 이틀 뒤 결제까지 끝난 현금이고, 주식과 더하면 총평가금액이다 | 화면에 "잔고 합계가 달라요"가 뜬다 |
| 한투 현재가의 기준가(`inter2_sdpr`) | 권리락일에는 어제 종가가 아니라 그날의 기준가다 | 권리락일의 오늘 등락이 틀린다 |
| 미니스탁 잔고 | 체결기준현재잔고(`CTRP6504R`)의 구분 `02`로 나오고, `ccld_qty_smtl1`이 소수점까지 온 수량이다 | `doctor`가 실패하거나 0종목이라고 나온다. 틀린 금액은 저장하지 않는다 |
| 미국 일봉 | 기간별시세(`HHDFS76240000`)가 한 번에 100일씩 오고, 기준일을 옮기면 앞의 날이 이어서 온다 | "한투 미국 일봉"이 실패하거나 `days`가 310보다 적다. 1년 차트가 짧게 나온다 |
| 미니스탁 계좌 | `KIS_US_ACCOUNT`에 적은 번호와 앱키로 읽힌다 | `doctor`가 실패한다. 그 계좌로 앱키를 따로 받아 `KIS_US_APP_KEY`에 넣는다 |
| 수급 네 가지 | 공식 예제의 칸 이름이 맞고, 상장폐지된 종목도 조회된다 | `doctor`나 `collect`가 실패한다. 상장폐지 종목이 안 나오면 `history`가 실험을 6개로 정한다 |
| 신용·대차가 올라오는 날 | 며칠 늦게 올라온다 | `collect`가 자료마다 마지막 날짜를 `job_run`에 남긴다 |
| 현금배당 일정 | 기준일은 `record_date`, 한 주 배당금은 `per_sto_divi_amt`, 주는 날은 `divi_pay_dt`에 온다 | 아침 요약의 배당 줄이 비거나 '금액은 아직 정하지 않았어요'라고 나온다 |
| 추정 실적 | 행의 뜻이 예제에 없다 | 받은 그대로 저장하고, 아직 계산에 쓰지 않는다 |
| 원유의 조회 구분 | `config/macro.toml`의 `kind = "N"`. 심볼은 종목 파일에서 확인했다 | `doctor`가 ✗로 표시하고 맞는 구분을 알려준다. `history`는 고칠 때까지 실험 수를 정하지 않는다 |
| 뉴스 제목 | 종목을 비우면 전체가 오고, 시각을 옮기면 그 앞의 제목이 온다 | `news`가 실패로 남는다 |
| 장중 업종 지수(`FHPUP02140000`), 지난 분봉(`FHKST03010230`), 지금 환율(`FHKST03030200`) | 주소와 거래 ID는 공개 글로 확인했고, 칸 이름과 조건 일부는 확인하지 못했다 | `doctor`가 ✗로 표시한다. 움직임은 '나누지 못함'이 된다 |
| 공시를 알게 되는 시각 | DART 목록에는 시각이 없어 받은 시각을 쓴다. 실제보다 90초 안쪽으로 늦다고 본다 | 더 늦으면 진짜 이유가 '뒤에 나온 보도'로 적힌다 |
| 이유 찾기 | 가짜 AI 서버로만 돌렸다 | 찾은 이유 50건을 원문과 견줘 틀린 것이 2건을 넘으면 끈다 |
| 영향 요소의 검증 | 가짜 자료로만 돌렸다. AI는 부른 적이 없다 | 업종 표가 상식과 크게 다르면 자료의 날짜 맞춤부터 확인한다 |
| OpenDART 주요 계정 | 반기와 3분기의 `thstrm_amount`는 석 달 치, `thstrm_add_amount`는 누적이다. 정정된 보고서는 고친 값이 온다. 공식 문서를 열지 못해 확인하지 못했다 | 아는 칸이 없으면 `doctor`가 ✗로 표시하고 저장하지 않는다. 뜻이 다르면 `verify screen`의 재무 자료 줄이 ✗가 된다 |
| 급등 관찰과 모델 | 가짜 시장으로만 돌렸다 | 실제 자료에서는 확인된 특징이 없거나 모델이 모두 떨어질 수 있다. 그러면 확률 없이 기록만 쌓인다 |
| 장중 감지 | 가짜 시세로만 돌렸다. 여러 종목 현재가의 `acml_tr_pbmn`은 개장부터 쌓인 거래대금이고(단위는 비율로만 쓰므로 상관없다), 지난 분봉의 `cntg_vol`은 그 1분의 거래량이다. 초당 한도는 공개 글로만 확인했다 | 뜻이 다르면 거래 배수가 엉뚱하게 나와 감지가 없거나 지나치게 많다. 되돌리기는 하루 거래대금과 맞지 않으면 저장하지 않는다. 한도를 넘으면 조회 실패가 `alert_log`에 남는다 |
| 모의투자 자동매매 | 가짜 증권사로만 돌렸다. 주소, 거래 ID, 칸 이름은 공식 예제를 따랐고, 호출 한도와 취소 수량의 칸 이름은 공개 글의 검색 요약만 봤다 | `paper check`가 실패하거나, 첫 연습에서 전체 정지한다. 화면의 '기록'에 까닭이 남는다 |
| 합병·분할 | 자동으로 확인하지 않는다 | `corp-action` 명령으로 사람이 확인한다 |

알림은 아직 `alert_log` 표에만 쌓입니다. 휴대폰으로 보내는 기능은 소액 실전 전에 로그인과 함께 만듭니다. 지금 메일로 나가는 것은 예측 해시, '아침 요약이 준비됐어요', 급등 관찰 후보의 수, 기준을 통과한 장중 감지의 수, 모의투자의 전체 정지뿐이고, 실제 메일 서버로는 아직 보내 보지 않았습니다.
