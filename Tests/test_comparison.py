import unittest
from comparison import report,stats

class Tests(unittest.TestCase):
    def setUp(self):
        self.r=[dict(unit='batch',cache='cold',arm=a,attempt=1,success=True,
            frozen_sha256='a'*64,receipt=str(i)*64,resources={'cpu':4},acceptance='v1',
            start=0,end=10,usage=[dict(session=a,unit='batch',exclusive=True,start=1,end=3,
            before=0,after=5 if a=='D' else 10)]) for i,a in enumerate('ABCD')]
    def test_good(self):
        self.assertEqual(report(self.r)['metrics']['cold']['D_vs_baseline_pct']['A']['tokens']['median'],-50)
        self.assertEqual(stats(range(1,11))['p90'],9)
    def test_missing(self):
        self.r[0].pop('usage')
        self.assertIsNone(report(self.r)['units'][0]['runs']['A']['tokens'])
    def test_collision(self):
        self.r[1]['usage'][0]['session']='A'
        self.assertEqual(report(self.r)['token_unknown_rows'],[0,1])
    def test_batch(self):
        self.r[2]['usage'][0]['unit']='one-question'
        self.assertEqual(report(self.r)['token_unknown_rows'],[2])
    def test_retry(self):
        self.r[0]['success']=False
        self.assertEqual(report(self.r)['metrics']['cold']['matched'],0)
        self.r.append(dict(self.r[0],attempt=2,receipt='f'*64,success=True,start=12,end=16,usage=[]))
        self.assertEqual(report(self.r)['units'][0]['runs']['A'],dict(success=True,failures=1,retries=1,wall_s=16,execution_s=14,tokens=None))
    def test_duplicate(self):
        with self.assertRaises(ValueError):report(self.r+self.r)
    def test_mismatch(self):
        for k,v in [('cache','warm'),('resources','other'),('acceptance','v2'),('frozen_sha256','b'*64)]:
            with self.subTest(k=k):
                r=[dict(self.r[0],**{k:v})]+self.r[1:]
                self.assertEqual(report(r)['metrics']['cold']['matched'],0)
