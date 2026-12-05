#!/usr/bin/env python3
"""app/src/who-data.js 만들기 (한 번 돌려서 결과 파일을 커밋한다).

입력 (모두 원자료이거나 원자료를 그대로 옮긴 표):
  --rcpch   rcpchgrowth 4.6.5 휠의 data_tables/who/who_infants.json
            (WHO MGRS 2006 일별 LMS: weight / height(=length) / ofc(=head circumference), 0~730일)
  --anthro  anthro 1.1.1 휠의 data/ (day_wfa.json, day_lhfa.json; WHO R 패키지 anthro의 일별 표)
  --cgm     cgmzscore 3.3.1 휠의 tables/ (WHO 확장표 wfa/lhfa *_0_5_zscores.json, 일별 L·M·S와 SD선)
  --pyg     pygrowup 0.8.2 의 tables/ (WHO hcfa 0~13주 주별표)
  --who     cdn.who.int에서 받은 성장속도 표:
            ttt-weight-{boys,girls}-1mon-p.xlsx (1개월 증가량 LMS + Delta)
            weight_vel_birth_to_60_days_{boys,girls}.txt (pdftotext -layout 결과, g/일)
  --ig      INTERGROWTH-21st 신생아 크기 37+0주 백분위 JSON (tools/ig_37w.json)

세 출처(rcpch·anthro·cgm)의 일별 L·M·S가 0~730일 전 구간에서 0.00005 이내로 같은지,
머리둘레는 pygrowup 주별표와 같은지 확인하고 나서만 파일을 쓴다.
"""
import argparse, json, re, sys, os

ap = argparse.ArgumentParser()
for k in ['rcpch', 'anthro', 'cgm', 'pyg', 'who', 'ig', 'out']:
    ap.add_argument('--' + k, required=True)
a = ap.parse_args()
DAYS = 366  # 0~365일

R = json.load(open(a.rcpch))['measurement']
SEX = {'D': 'female', 'S': 'male'}

# 1) 세 출처 대조
mx = 0.0
for ind, fn in [('weight', 'wfa'), ('height', 'lhfa')]:
    A = json.load(open(os.path.join(a.anthro, 'day_' + fn + '.json')))
    for b, sx in SEX.items():
        C = json.load(open(os.path.join(a.cgm, f"{fn}_{'boys' if sx == 'male' else 'girls'}_0_5_zscores.json")))
        an = A['M' if sx == 'male' else 'F']
        for d in range(731):
            r = R[ind][sx][d]
            assert abs(r['decimal_age'] - d / 365.25) < 1e-6 and int(C[d]['Day']) == d and an['i'][d] == d
            for k, ak in [('L', 'l'), ('M', 'm'), ('S', 's')]:
                mx = max(mx, abs(r[k] - float(C[d][k])), abs(r[k] - an[ak][d]))
assert mx <= 5.1e-5, mx
for b, sx in SEX.items():
    W = json.load(open(os.path.join(a.pyg, f"hcfa_{'boys' if sx == 'male' else 'girls'}_0_13_zscores.json")))
    for row in W:
        d = 7 * int(row['Week'])
        for k in 'LMS':
            assert abs(R['ofc'][sx][d][k] - float(row[k])) < 1e-9, (sx, d, k)

def col(ind, sx, k, nd):
    return [round(R[ind][sx][d][k], nd) for d in range(DAYS)]

lms = {}
for b, sx in SEX.items():
    lms[b] = {
        'wfa': {'L': col('weight', sx, 'L', 4), 'M': col('weight', sx, 'M', 4), 'S': col('weight', sx, 'S', 5)},
        'lhfa': {'M': col('height', sx, 'M', 4), 'S': col('height', sx, 'S', 5)},   # L = 1
        'hcfa': {'M': col('ofc', sx, 'M', 4), 'S': col('ofc', sx, 'S', 5)},         # L = 1
    }
    for ind in ['height', 'ofc']:
        assert all(R[ind][sx][d]['L'] == 1.0 for d in range(DAYS))

# 2) WHO 1개월 체중 증가량 (LMS + Delta)
import openpyxl
inc1 = {}
for b, sx in SEX.items():
    ws = openpyxl.load_workbook(os.path.join(a.who, f"ttt-weight-{'boys' if sx == 'male' else 'girls'}-1mon-p.xlsx"), data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(h).strip() for h in rows[0]]
    assert hdr[:5] == ['Interval', 'L', 'M', 'S', 'Delta'], hdr
    out = []
    for r in rows[1:]:
        if not r[0]:
            continue
        lab = str(r[0]).replace('–', '-').replace(' ', '')
        p = dict(zip(hdr[5:], r[5:]))
        out.append({'iv': lab, 'L': r[1], 'M': r[2], 'S': r[3], 'delta': r[4], 'p5': p['5th'], 'p15': p['15th'], 'p50': p['50th']})
    inc1[b] = out

# 3) WHO 출생~60일 체중 속도 (g/일) — 출생체중 구간별 경험적 백분위
vel60 = {}
for b, sx in SEX.items():
    txt = open(os.path.join(a.who, f"weight_vel_birth_to_60_days_{'boys' if sx == 'male' else 'girls'}.txt")).read()
    assert 'Weight velocity (g/d) by birth-weight groups' in txt
    groups = ['2000-2500', '2500-3000', '3000-3500', '3500-4000', '4000+', 'All']
    res = {g: {} for g in groups}
    iv = None
    for line in txt.splitlines():
        m = re.match(r'\s*(\d+-\d+)\s+Median\s+(.*)$', line)
        if m:
            iv = m.group(1); key = 'p50'; vals = m.group(2)
        else:
            m = re.match(r'\s*(25th|10th|5th)\s+(.*)$', line)
            if not m or not iv:
                continue
            key = 'p' + m.group(1)[:-2]; vals = m.group(2)
        v = vals.split()
        assert len(v) == 6, line
        for g, x in zip(groups, v):
            res[g].setdefault(iv, {})[key] = None if x.startswith('-*') else int(x)
    vel60[b] = res
    assert set(res['2500-3000']) == {'0-7', '7-14', '14-28', '28-42', '42-60'}

ig = json.load(open(a.ig))

js = ('// 자동 생성: tools/make_who_data.py — 손으로 고치지 말 것\n'
      '// WHO Child Growth Standards (MGRS 2006) 일별 LMS 0~365일. D=여아, S=남아. 길이·머리둘레는 L=1\n'
      '// WHO Growth Velocity Standards (2009): 1개월 체중 증가량 LMS(값+Delta에 LMS 적용), 출생~60일 g/일 경험적 백분위\n'
      '// INTERGROWTH-21st Newborn Size (Villar 2014) 37+0주 백분위\n'
      'const WHO_LMS = ' + json.dumps(lms, separators=(',', ':')) + ';\n'
      'const WHO_INC1M = ' + json.dumps(inc1, separators=(',', ':')) + ';\n'
      'const WHO_VEL60 = ' + json.dumps(vel60, separators=(',', ':')) + ';\n'
      'const IG_BIRTH = ' + json.dumps(ig, separators=(',', ':'), ensure_ascii=False) + ';\n')
open(a.out, 'w').write(js)
print('ok', a.out, len(js), 'bytes; LMS cross-source max diff', mx)
