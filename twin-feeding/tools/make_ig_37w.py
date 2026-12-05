#!/usr/bin/env python3
"""INTERGROWTH-21st Newborn Size 37+0주 백분위 → tools/ig_37w.json

계수: pediascores-growth 0.2.0 (npm) dist/index.js 안의 intergrowth_nbs 표
      (Villar J et al. Lancet 2014;384:857-68 의 skew-t(ST3) 모수 mu·sigma·nu·tau, 33주부터 1일 간격).
      패키지 코드는 실행하지 않고 숫자만 읽는다. 분포 함수는 같은 패키지의 skewTCdf/skewTQuantile 식을 scipy로 옮겼다.
주의: INTERGROWTH 공식 사이트(intergrowth21.tghn.org)는 자동 접속을 막아 원표 PDF와 직접 대조하지 못했다.
      → 앱과 문서에 '원표 대조 확인 필요'로 표시.
사용: python3 -I make_ig_37w.py <pediascores dist/index.js> <out.json>
"""
import json, re, sys
from scipy.stats import t as T, norm

src, out = sys.argv[1], sys.argv[2]
s = open(src).read()
i = s.find('var intergrowth_nbs_default = ') + len('var intergrowth_nbs_default = ')
e = s.find('};', i) + 1
d = json.loads(re.sub(r'(\b[a-zA-Z_]\w*)\s*:', r'"\1":', s[i:e]))
assert d['x0'] == 33 and abs(d['step'] - 1 / 7) < 1e-12
GA_DAYS = 37 * 7
k = GA_DAYS - 33 * 7

def quant(p, mu, sg, nu, tau):
    nu2 = nu * nu
    if p < 1 / (1 + nu2):
        return mu + sg / nu * T.ppf(p * (1 + nu2) / 2, tau)
    return mu + sg * nu * T.ppf((p * (1 + nu2) - 1) / (2 * nu2) + 0.5, tau)

CENTS = [3, 5, 9, 10, 25, 50, 75, 90, 91, 95, 97]
res = {'ga': '37+0', 'source': d['source'], 'note': '계수는 pediascores-growth 0.2.0에서 읽음. 원표 PDF 대조 확인 필요', 'cents': CENTS}
for ind, unit in [('wfa', 'g'), ('lhfa', 'cm'), ('hcfa', 'cm')]:
    res[ind] = {}
    for b, sx in [('D', 'female'), ('S', 'male')]:
        p = [d['indicators'][ind][sx][a][k] for a in ['mu', 'sigma', 'nu', 'tau']]
        vals = [quant(c / 100, *p) for c in CENTS]
        res[ind][b] = [round(v * 1000) if unit == 'g' else round(v, 2) for v in vals]
json.dump(res, open(out, 'w'), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False))
