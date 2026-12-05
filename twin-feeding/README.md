# twin-feeding: 쌍둥이 수유 분업 도구

엄마는 젖 비우기(직수·유축)에만 집중하고, 나머지는 아빠가 맡도록 돕는 도구입니다.
2026-11-06 출생 쌍둥이. 12월 초부터 두 아이 모두 집에서 직수·모유 젖병·분유를 먹고, 체중이 달라 **아이마다 수유 계획(1회 양·간격)을 따로** 둡니다.
(아들 NICU 입원 중에 쓰던 NICU 배송·처방·배분 규칙 기능은 퇴원과 함께 앱에서 뺐습니다. 설계 기록은 `docs/plan.md`에 남아 있습니다.)

| 경로 | 내용 |
|---|---|
| `docs/plan.md` | 설계서: 수유 계획 모델·배분 규칙, 분업·교대표, 데이터 구조, 위험 신호 기준표, 의료진 질문 목록, 검증 계획, 1차 출처 |
| `app/index.html` | 앱 (빌드 결과, Claude 아티팩트로 게시. 공유 DB로 두 폰 동기화, DB가 없으면 이 기기 저장) |
| `app/src/` | 앱 소스: `shell.html`(CSS·마크업), `icons.svg.html`(아이콘·아기 얼굴), `logic.js`(계산), `ui.js`(화면). `node twin-feeding/app/build.js`로 `index.html` 생성 |
| `stage1/` | **1단계 (Claude 없이 쓰기)**: 구글 Apps Script 서버(`gas/Code.gs`), 웹 화면(`gas/Index.html`, 빌드 생성), 기록 옮기기(`gas/Migrate.gs`), 설치·단축어 안내(`README.md`), 잠금화면 위젯(`widget/twin-widget.js`, Scriptable) |
| `docs/risk-review.md` | 신생아 위험 기준 검토: 위험 분석표, 안전한 잠·울 때·검진·접종 설계, 넣지 않은 기능, 검증 |
| `docs/safety-sheet.pdf` | 소아과·보건소에 보여줄 안전 문구 확인지 (A4 1장) |
| `docs/book-vs-twins.md` | 수유 책 가이드·질병관리청 성장도표 중 앱에 넣은 것과 쌍둥이라 바꾼 점 |
| `docs/handsfree-plan.md` | 화면 안 보고 기록하기 설계: 동작별 조작 경로표, 2단계 조건, 울음 기능, 2주 검증 계획 |
| `docs/health-review.md` | 건강·발달 점검을 '결정 근거'로: 필요한 원자료와 없으면 못 하는 일, 항목별 결정·행동 기준·1차 출처·포함/제외 표, 성장 계산(WHO 일별 LMS·WHO 속도·NICE NG75·INTERGROWTH) 검증, 원문 인용 |
| `docs/dream-feed-protocol.md` | 막수 실험: 시작 조건, 기준선 7일 + 하나씩 바꾸는 3~7일 블록, 지표 정의, 미리 정한 중단 규칙, 엄마 공급 보호, 근거 수준 |
| `docs/checkup-questions.md` | 1차 영유아검진 질문지와 답 → 앱 기준값 반영 흐름 |
| `tools/` | `make_who_data.py`·`make_ig_37w.py`(원표 → `app/src/who-data.js`), `who-src/`(WHO 속도표 원본 파일) |
| `forms/daily-log.pdf` | 오늘부터 쓰는 종이 기록지 (A4 가로 2쪽: 24시간 기록 / 모유 재고·NICU 배송·체중) |
| `tests/` | `logic.test.js`(계산), `gas.test.js`(Apps Script 서버, 구글 환경 흉내), `gas-web.check.js`(웹 화면+서버 브라우저 연동, Playwright), `widget.test.js`(잠금화면 위젯, 가짜 Scriptable 환경) |

계산 로직(아이별 수유 계획·다음 수유, 24시간 통계, 보관 기한·꺼낼 팩 순서, 연락 기준)은 `app/src/logic.js`에 있고, 테스트는 빌드된 `index.html`의 `LOGIC START`–`LOGIC END` 블록을 떼어 내 검증합니다.
숫자 기준은 모두 기본값입니다. 수유 계획은 아이들 탭에서, 연락 기준은 설정에서 소아과 확인 뒤 바꿔 쓰세요.
