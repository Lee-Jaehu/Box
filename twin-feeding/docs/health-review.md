# 건강·발달 점검과 막수 계획: 결정 근거 (2026-12-05)

이 문서의 원칙:

- 항목을 넣는 기준은 "보기 좋은가"가 아니다. **그 항목이 누구의 어떤 행동을 바꾸는가**다.
- 바꾸는 결정이 없는 항목은 표에 남기되 앱에서는 뺀다.
- 숫자는 원문에서 그대로 가져온다.
- 원문을 직접 확인하지 못한 숫자는 **확인 필요**로 표시한다.
- 원문 인용은 2026-12-05에 직접 받은 페이지와 파일 기준이다(받은 경로는 문서 끝 참고).

---

## 0. 부모님이 주셔야 할 원자료와, 없으면 못 하는 일

| # | 원자료 | 어디서 | 없으면 못 하는 일 |
|---|---|---|---|
| 1 | **출생 기록**: 정확한 재태주수(37+0 확인), 출생 **키·머리둘레**, 두 아이 각각의 **분만 때 태위(둔위였는지)**, 황달 최고 수치와 광선치료 여부, 청각선별·선천성대사이상검사 결과 | 분만 병원 퇴원요약지, 신생아 기록, 모자보건수첩 | 출생 키·머리둘레가 없으면 INTERGROWTH 출생 위치를 체중으로만 본다. 그러면 머리둘레 추세의 시작점이 없다(검진표에 '확인 필요'로 나옴). 태위를 모르면 고관절 초음파가 필요한지 정할 수 없다. 황달 경과를 모르면 '지금 남은 황달'이 정상 범위인지 소아과에 근거를 줄 수 없다. 선별검사는 '했다/재검'만 표시된다. |
| 2 | **아들 NICU 퇴원요약지·수술기록**: 수술명(예: Ladd 수술), **장 절제 여부와 길이**, 퇴원 때 체중과 수유 지시, 수술 병원이 준 응급 신호 목록, 외래 일정 | 수술 병원 | 장을 잘랐는지 모르면 성장 경고를 해석하는 기준과 막수 실험 가능 여부를 정할 수 없다. 앱은 막수 '다음 단계'를 막아 둔다(수술 병원 동의 조건). 앱의 수술 뒤 위험 신호는 일반적인 것이라, 병원 안내문으로 바꿔 넣어야 한다. |
| 3 | **측정 원값**: 집·소아과·병원에서 잰 체중(날짜, g), 키·머리둘레(검진 때) | 집 체중계, 검진표, NICU 기록 | WHO 속도표는 **7·14·28·42·60일 근처**에 잰 두 값이 있어야 계산된다. 값이 없으면 칸이 빈다. NICU에서 날마다 잰 체중이 있으면 아들의 0~28일 속도를 소급해 볼 수 있다. |
| 4 | **체중계·체온계 종류**: 체중계 눈금 단위(예: 5g/10g/20g)와 모델, 체온계 종류(전자 겨드랑이/항문/귀 적외선/이마) | 제품 설명서 | 체중계 오차를 모르면 '1주 증가량'의 차이가 진짜인지 측정 오차인지 가를 수 없다. 체온계를 모르면 측정 부위가 맞는지(귀 체온계는 AAP가 6개월 이상) 판단할 수 없다. |

---

## 1. 점검 항목 검토표

열 설명:

- **바꾸는 결정**: 이 항목이 무엇을 바꾸는지
- **행동 기준**: 누가 · 언제 · 무엇을 하는지
- **1차 출처**: 원문 번호
- **앱**: 넣는지(포함) 뺐는지(제외), 그리고 그 이유

| 항목 | 바꾸는 결정 | 행동 기준 | 1차 출처 | 앱 |
|---|---|---|---|---|
| 체온: 걱정될 때 재기 | 지금 병원에 가는지, 집에서 지켜보는지 | 부모가 잰다. 생후 3개월 미만이고 **38.0°C 이상**이면 바로 소아과나 응급실 | NICE NG143 1.2.12, 1.3.3 · AAP HealthyChildren | **포함**: 체온 시트. 3개월 미만 38.0 이상이면 즉시 경고가 뜬다. 기준값은 `th.feverC`(소아과 질문 2) |
| 체온: 측정 부위·기구 | 어떤 숫자를 믿을지 | 소아과가 정한다 | NICE NG143 1.1.1~1.1.3(겨드랑이 전자, 항문 비권고) ↔ AAP(3개월 미만은 항문이 가장 정확). **두 지침이 충돌한다** | **포함**: 측정 부위를 기록하고 소아과 질문 2에 넣었다 |
| 체온: 매일 정기 기록 | 없음 | — | 찾은 지침 어디에도 건강한 영아의 정기 측정을 권하는 문장이 없다 | **제외**: 바뀌는 결정이 없다. 기록 부담만 는다 |
| 체중 위치(z·백분위) | 검진 때 상의할지, 따로 진료를 볼지 | 앱이 계산한다. 경고가 뜨면 부모가 소아과에 간다 | WHO Child Growth Standards 2006 일별 LMS | **포함**: 위치만이 아니라 아래의 궤적·속도와 함께 본다 |
| 체중 궤적(칸 하락) | 성장 부진을 의심할지 | 출생 위치가 9백분위 미만이면 **1칸**, 9~91이면 **2칸**, 91 초과면 **3칸** 떨어질 때. 또는 지금 체중이 **2백분위 미만**이면 진료 | NICE NG75 1.2.1 | **포함**: 1칸 = UK-WHO 선 간격(2/3 SD). 출생 위치 기준은 소아과 질문 1. 정하기 전에는 더 민감한 쪽을 쓴다 |
| 초기 체중 감소 | 수유 지원과 진찰 | 출생체중보다 **10% 넘게** 줄면 진찰과 수유 지원. **생후 3주**까지 출생체중으로 돌아오지 않으면 진료 | NICE NG75 1.1.1, 1.1.2, 1.1.4 | **포함**: 지난 일이지만 아들 NICU 체중으로 소급해 확인할 수 있다 |
| 체중 속도(g/일) | 수유량·방법을 바꿀지 | 같은 출생체중(2500~3000g) 아기들의 백분위와 비교한다. 앱 기본값은 **5백분위 미만이면 상의**(앱 규칙, 소아과 확인 필요) | WHO Growth Velocity Standards: 출생~60일 g/일 표, 1개월 증가량 LMS | **포함**: 측정일이 구간 끝에 맞을 때만 계산한다(7·14일 ±1일, 이후 ±3일. 앱 규칙, 확인 필요) |
| 출생 위치(재태주수) | 위 NG75 기준 칸 수 | 앱이 계산한다 | INTERGROWTH-21st Newborn Size (Villar 2014) | **포함**: 두 아이 모두 25~50백분위. WHO 0일 기준으로는 딸 8.1, 아들 6.0백분위. 계수는 확인했지만 **원표 PDF 대조는 확인 필요**(사이트가 자동 접속 차단) |
| 키·머리둘레 | 성장 부진의 종류, 머리 성장 | 검진에서 잰 값만 쓴다 | WHO 2006 일별 LMS · AAP 주기표(1·2개월 모두 측정 ●) | **포함**: 검진 값만. 집 측정은 오차가 커서 **제외** |
| 쌍둥이끼리 비교 | 없음 | — | NG75 기준은 각자 자기 출생 위치 대비다 | **제외**: 한 아이는 자기 선과만 비교한다 |
| 발달 이정표 | 소아과에 말할지 | 2·4개월 이정표 중 하나라도 안 되면 부모가 소아과에 말한다 | CDC LTSAE 2개월·4개월 페이지(원문 아래) | **포함**: 체크리스트. 선별검사를 대신하지 않는다 |
| K-DST 일정 | 검진 예약 | 영유아검진에서 실시한다 | 국민건강보험공단. **이 환경에서 접속이 끊겨 원문 미확인** | **포함**: 일정만. 회차·연령은 **확인 필요** |
| 교정연령 | 성장·발달을 어느 나이로 볼지 | 소아과가 정한다 | 37+0주 출생. **확인 필요**(소아과 질문 8) | 실제 나이로 계산. 질문으로 확인 |
| 비타민 D | 보충 시작과 용량 | 소아과가 정한다 | AAP 2008(Wagner & Greer, Pediatrics 122:1142). 400 IU/일로 알려져 있지만 **원문 미대조, 확인 필요** | **포함**: 용량 칸은 소아과 답이 들어가기 전까지 '확인 필요'. 매일 복용 기록은 **제외** |
| 대변 색(담도폐쇄증) | 오늘 진료할지 | 회백·크림·연노랑이면 당일 소아과 | Hsiao 2008, Hepatology, PMID 18306391. **민감도와 연령 창은 원문 미대조, 확인 필요** | **포함**: 주 1회 확인, 옅으면 당일 경고 |
| 아들 수술 뒤 위험 신호 | 응급실에 갈지 | 담즙(초록) 구토 등이 보이면 바로 수술 병원 응급실 | **수술 병원 퇴원 안내문이 1차 출처**(원자료 2 필요). 지금 앱 문구는 일반 신호 | **포함**: 소아과 질문 8로 병원 안내문 문구로 바꾼다 |
| 고관절(DDH) | 초음파 검사를 할지 | 둔위 등 위험 요인이 있으면 영상 검사 | AAP 2016 Shaw & Segal, PMID 27940740. **위험 요인과 시기는 원문 미대조, 확인 필요** | **포함**: 질문 7. 태위 정보가 필요하다(원자료 1) |
| 안전한 잠자리 | 막수 실험 중 재우는 방법 | 늘 등을 대고, 따로 된 침대에서. 소파·안락의자에서 같이 잠들지 않기 | AAP HealthyChildren(원문 아래). 정책문 원문은 자동 접속 차단 | **포함**: 기존 점검표, 실험 카드 |
| 산모 우울 선별 | 상담 연결 | 1·2개월 방문에 시행(●) | AAP 주기표 | 이미 있다(K-EPDS 주간 체크) |
| 청각·선천성대사이상 | 재검 | 결과를 확인하고 필요하면 후속 검사 | AAP 주기표(신생아·3–5일 ●) | 이미 있다(검진·접종 카드) |
| 접종 | 일정 | 1·2개월 ● | AAP 주기표 · 질병관리청 | 이미 있다 |
| 행동·사회·정서 선별, 진찰, 예측 지도 | 의사의 판단 | 검진에서 의사가 한다 | AAP 주기표(1·2개월 ●) | **제외**: 앱이 바꿀 결정이 없다 |
| 몸무게-키 비율 | 영양 상태 | 검진에서 본다 | AAP 주기표 ● | **제외**: 키 측정이 드물다. 검진 결과지로 본다 |
| 혈압·시력 위험 평가 | 위험이 있을 때 | 검진에서 의사가 판단한다 | AAP 주기표(ê = 위험 평가) | **제외** |

---

## 2. 성장 계산을 바꾼 내용

**이전 방식**

- 책 표의 월별 1·25·50·75·99백분위를 날짜 사이로 직선 보간한 근사치였다.
- 37주 아기와 만삭 평균 아기를 같은 출생 곡선에 놓았다.

**지금 방식**

| 계산 | 원자료 | 검증 |
|---|---|---|
| z·백분위(체중, 누운 키, 머리둘레) | WHO 2006 **일별** LMS, 0~365일 (`app/src/who-data.js`) | 출처 세 곳(rcpchgrowth, anthro, cgmzscore)이 0~730일 전 구간에서 0.00005 안에서 일치한다. 머리둘레는 WHO 주별표와 정확히 같다. 체중 \|z\|>3은 WHO 방식으로 보정한다 |
| 테스트 기대값 | 앱과 **다른 경로**로 만들었다: WHO R 패키지 anthro의 일별 표로 Python에서 WHO 식을 따로 계산 | `tests/logic.test.js`. 예: 딸 2630g 0일 z −1.3993(8.087백분위), 아들 2640g 0일 z −1.5585(5.956). WHO 확장표의 SD선(예: 여아 28일 −2SD 3.088kg)이 z −2.00으로 나오는지도 본다 |
| 1개월 체중 증가량 | WHO `ttt-weight-{boys,girls}-1mon-p.xlsx` LMS + Delta 400 | 표에 실린 백분위 열(남아 0–4주 5th 460g → z −1.645, 50th 1023g → z 0)을 다시 만들어 본다 |
| 출생~60일 g/일 | WHO `weight_vel_birth_to_60_days_{boys,girls}.pdf`(출생체중 구간별 경험적 백분위) | 원본 PDF와 추출 텍스트를 `tools/who-src/`에 보관 |
| 칸 하락 | NICE NG75 1.2.1 + UK-WHO 9개 선(0.4·2·9·25·50·75·91·98·99.6 = 2/3 SD, Cole 2012) | 테스트: 1칸 하락이면 경고, 자기 선을 유지하면 경고 없음 |
| 출생 위치 | INTERGROWTH-21st 37+0 백분위(`tools/ig_37w.json`) | 계수는 pediascores-growth 0.2.0에서 숫자만 읽어 scipy로 계산했다(패키지 코드는 실행하지 않음). **원표 대조 확인 필요** |

WHO Anthro 프로그램으로 대조하지는 못했다. 질병관리청 계산기도 마찬가지다. 대신 WHO가 낸 표 두 가지와 대조했다:

- WHO 확장표의 SD선이 정확히 정수 z로 나오는지
- WHO 증가량 표의 백분위 열이 다시 만들어지는지

다음 검진에서 받는 결과지의 백분위를 앱 값과 비교하면 **바깥 검증**이 하나 더 생긴다. 검진표에 칸을 마련해 두었다.

**지금 두 아이에게 나온 결정 하나**

| 아이 | WHO 0일 기준 | NG75 하락 기준 (WHO) | INTERGROWTH 37+0 | NG75 하락 기준 (INTERGROWTH) |
|---|---|---|---|---|
| 딸 | 8.1백분위 | 1칸 | 25~50백분위 | 2칸 |
| 아들 | 6.0백분위 | 1칸 | 25~50백분위 | 2칸 |

- 9백분위 미만이면 NG75 하락 기준이 1칸이다. 37주 아기는 만삭 평균 곡선에서 낮게 나오기 때문에 생기는 차이다.
- 어느 기준으로 볼지가 **소아과 질문 1**이다.
- 답을 받기 전까지 앱은 더 민감한 1칸을 쓴다.

---

## 3. 막수(통잠) 실험

`docs/dream-feed-protocol.md`에 있다.

## 4. 검진 질문지와 확인 흐름

`docs/checkup-questions.md`에 있다.

---

## 5. 원문 인용 (2026-12-05 직접 받음)

**NICE NG75 Faltering growth**, https://www.nice.org.uk/guidance/ng75/chapter/Recommendations

- 1.1.1: "it is common for infants to lose some weight during the early days of life · this weight loss usually stops after about 3 or 4 days of life · most infants have returned to their birth weight by 3 weeks of age."
- 1.1.2: "If infants in the early days of life lose more than 10% of their birth weight: perform a clinical assessment, looking for evidence of dehydration, or of an illness or disorder that might account for the weight loss"
- 1.1.4: "If infants lose more than 10% of their birth weight in the early days of life, or they have not returned to their birth weight by 3 weeks of age, consider: referral to paediatric services if there is evidence of illness, marked weight loss, or failure to respond to feeding support"
- 1.2.1: "Consider using the following as thresholds for concern about faltering growth in infants and children (a centile space being the space between adjacent centile lines on the UK WHO growth charts): a fall across 1 or more weight centile spaces, if birthweight was below the 9th centile · a fall across 2 or more weight centile spaces, if birthweight was between the 9th and 91st centiles · a fall across 3 or more weight centile spaces, if birthweight was above the 91st centile · when current weight is below the 2nd centile for age, whatever the birthweight."
- 1.2.27: "If there are concerns about faltering growth (see recommendation 1.2.1), measure the weight at appropriate intervals taking account of factors such as age and the level of concern, but usually no more often than: daily if less than 1 month old · weekly between 1–6 months old · fortnightly between 6–12 months · monthly from 1 year of age."

**NICE NG143 Fever in under 5s**, https://www.nice.org.uk/guidance/ng143/chapter/Recommendations

- 1.1.1: "Do not routinely use the oral and rectal routes to measure the body temperature of children aged 0 to 5 years. [2007]"
- 1.1.2: "In infants under the age of 4 weeks, measure body temperature with an electronic thermometer in the axilla. [2007]"
- 1.1.3: "In children aged 4 weeks to 5 years, measure body temperature by one of the following methods: electronic thermometer in the axilla · chemical dot thermometer in the axilla · infra-red tympanic thermometer. [2007]"
- 1.1.5: "Forehead chemical thermometers are unreliable and should not be used by healthcare professionals. [2007]"
- 1.1.6: "Reported parental perception of a fever should be considered valid and taken seriously by healthcare professionals. [2007]"
- 1.2.12: "Recognise that children younger than 3 months with a temperature of 38°C or higher are in a high-risk group for serious illness. (Note that some vaccinations have been found to induce fever in children aged under 3 months.) [2013]"
- 표 2의 빨간색 열: "Age less than 3 months, temperature more than or equal to 38°C"
- 1.3.3: "Children with any 'red' features but who are not considered to have an immediately life-threatening illness should be urgently assessed by a healthcare professional in a face-to-face setting within 2 hours. [2007]"

**AAP HealthyChildren.org**

- When to Call the Pediatrician, https://www.healthychildren.org/English/health-issues/conditions/fever/Pages/When-to-Call-the-Pediatrician.aspx: "Is younger than 3 months (12 weeks) and has a temperature of 100.4°F (38.0°C) or higher"
- How to Take a Child's Temperature, https://www.healthychildren.org/English/health-issues/conditions/fever/Pages/How-to-Take-a-Childs-Temperature.aspx:
  - "rectal temperature gives the best reading, especially for infants under 3 months of age."
  - 귀 체온계: "Can be used on children age 6 months and older. Not reliable for younger babies, whose ear canals are too narrow."
  - 같은 페이지: "Call your pediatrician right away if your child: is 2 months old or younger with a rectal temperature of 100.4 degrees Fahrenheit or higher"
- A Parent's Guide to Safe Sleep, https://www.healthychildren.org/English/ages-stages/baby/sleep/Pages/A-Parents-Guide-to-Safe-Sleep.aspx:
  - "Place your baby on their back for all naps & at night."
  - "the AAP recommends that parents avoid bed sharing with their baby under any circumstances, including with twins and other multiples."
  - "The risk of sleep-related infant death is up to 67 times higher when infants sleep with someone on a couch, soft armchair or cushion."
- AAP 정책문 원문(Moon RY et al. Pediatrics 2022;150(1):e2022057990): PubMed 검색 결과로 서지만 확인했다. 본문은 자동 접속 차단.

**AAP Recommendations for Preventive Pediatric Health Care (주기표)**, https://downloads.aap.org/AAP/PDF/periodicity_schedule.pdf

| 항목 | 1개월 | 2개월 |
|---|---|---|
| Length/Height and Weight | ● | ● |
| Head Circumference | ● | ● |
| Weight for Length | ● | ● |
| Maternal Depression Screening | ● | ● |
| Developmental Surveillance | ● | ● |
| Behavioral/Social/Emotional Screening | ● | ● |
| Physical Examination | ● | ● |
| Immunization | ● | ● |
| Anticipatory Guidance | ● | ● |
| Blood Pressure (위험 평가 ê) | ê | ê |
| Vision (위험 평가 ê) | ê | ê |

- Hearing은 신생아와 3–5일 칸에 있다.
- Newborn Blood는 신생아와 3–5일 칸에 있다.
- 표의 KEY: "l = to be performed · ê = risk assessment to be performed with appropriate action to follow, if positive"

**CDC Learn the Signs. Act Early.**

- 2개월: https://www.cdc.gov/act-early/milestones/2-months.html
  - Social/Emotional: "Calms down when spoken to or picked up / Looks at your face / Seems happy to see you when you walk up to her / Smiles when you talk to or smile at her"
  - Language/Communication: "Makes sounds other than crying / Reacts to loud sounds"
  - Cognitive: "Watches you as you move / Looks at a toy for several seconds"
  - Movement/Physical: "Holds head up when on tummy / Moves both arms and both legs / Opens hands briefly"
- 4개월: https://www.cdc.gov/act-early/milestones/4-months.html. 문항 13개는 `MILESTONES['4m']`에 원문 순서대로 옮겼다.
- 공통: "You know your child best. Don't wait. If your child is not meeting one or more milestones, has lost skills he or she once had, or you have other concerns, act early. Talk with your child's doctor, share your concerns, and ask about developmental screening."
- 공통: "Learn the Signs. Act Early. materials are not a substitute for standardized, validated developmental screening tools."

**WHO Growth Velocity Standards**, https://www.who.int/tools/child-growth-standards/standards/weight-velocity

- 페이지 원문: "Weight increments by birth-weight category, particularly useful for lactation management purposes, are presented in 1-week and 2-week intervals from birth to 60 days."
- 표 주석: "Note: Results are based on empirical centiles. *: n is too small to estimate lower centiles."
- 받은 파일(`tools/who-src/`):
  - `ttt-weight-boys-1mon-p.xlsx`, `ttt-weight-girls-1mon-p.xlsx` (z판 포함)
  - `weight_vel_birth_to_60_days_boys.pdf`, `weight_vel_birth_to_60_days_girls.pdf`

**원문을 받지 못한 것 (그래서 앱에서 확인 필요로 둔 것)**

| 자료 | 막힌 이유 |
|---|---|
| PubMed 초록: Pinilla & Birch 1993(PMID 8424024), Shaw & Segal 2016(PMID 27940740), Hsiao 2008(PMID 18306391), Wagner & Greer 2008 | PMID만 확인했다. 초록은 브라우저 확인 페이지 때문에 못 받았다 |
| INTERGROWTH-21st 원표 | 403 |
| 국민건강보험공단 / 국가건강정보포털 | 연결 끊김 |
| AAP 정책문 본문 | 403 |

- 우회 접속(브라우저 위장)은 하지 않았다.
- 다음에 가족이 직접 열어 보거나 소아과에 물어볼 목록으로 남긴다.
