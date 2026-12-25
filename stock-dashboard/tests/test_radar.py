import unittest
from types import SimpleNamespace
import pandas as pd
import numpy as np
from stockdash.radar import screen, replay


class RadarTest(unittest.TestCase):
    def setUp(self):
        self.p = SimpleNamespace(days=pd.bdate_range('2026-01-05', periods=6), symbols=['A'],
            f={k:np.full((6,1),v,dtype=float) for k,v in dict(open=101,close=110,volume=10,present=1,restricted=0,pending=0,cum=1).items()})
        self.row = dict(symbol='A',day='2026-01-05',status='waiting',base=100)

    def test_screen(self):
        x = {k:np.array([[v]]) for k,v in dict(value_surge=2.,rel_ret_20=.12,pos_20=.85,ret_1=.03,atr_pct=.04,dilution_20=0.).items()}
        def scan():
            return screen(self.p,np.array([[True]]),x,{'A':'test'})
        self.assertEqual(len(scan()),1)
        for k,v in [('value_surge',1.),('dilution_20',1.),('ret_1',.05),('rel_ret_20',np.nan),('atr_pct',.09)]:
            old=x[k][0,0]
            x[k][0,0]=v
            self.assertEqual(scan(),[])
            x[k][0,0]=old

    def test_exit(self):
        self.p.days=self.p.days[:5]
        replay(self.p,[self.row])
        self.assertEqual(self.row['status'],'open')
        self.p.days=pd.bdate_range('2026-01-05',periods=6)
        replay(self.p,[self.row])
        self.assertAlmostEqual(self.row['gross'],110/101-1)
        self.p.f['close'][-1,0]=10
        replay(self.p,[self.row])
        self.assertEqual(self.row['exit'],110)

    def test_invalid(self):
        for k,t,v,result in [('open',1,104,'skipped'),('restricted',1,1,'skipped'),('close',5,np.nan,'unknown'),('volume',5,0,'unknown'),('pending',3,1,'unknown')]:
            self.setUp()
            self.p.f[k][t,0]=v
            replay(self.p,[self.row])
            self.assertEqual(self.row['status'],result)
