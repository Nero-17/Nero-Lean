import unittest,contextlib,io,json
from unittest.mock import patch
import context_route as r

class Routes(unittest.TestCase):
    good=dict(reviewed_bytes=3200,frozen=True,lossless_direct=True,parent_rewrite=False,
              comparable=True,evidence_read=True,evidence_sha256='a'*64,
              handoff_s=[.3,.4],pull_s=[2.1,2.0],uncertainty_s=.2)
    def test_default(self):
        self.assertEqual(r.recommend({})['route'],'pull')
        for key in self.good:
            m=self.good.copy()
            del m[key]
            self.assertEqual(r.recommend(m)['route'],'pull',key)
    def test_positive(self):
        x=r.recommend(self.good)
        self.assertEqual(x['route'],'prefill')
        self.assertAlmostEqual(x['min_observed_saving_lower_s'],1.4)
    def test_rewrite(self):
        for k in ('frozen','lossless_direct','comparable','evidence_read','parent_rewrite'):
            self.assertEqual(r.recommend(dict(self.good,**{k:not self.good[k]}))['route'],'pull')
    def test_no_average(self):
        for values in ([100,.1],[100,.4],[100,.6],[100]):
            self.assertEqual(r.recommend(dict(self.good,pull_s=values))['route'],'pull')
    def test_split(self):
        x=r.recommend(dict(self.good,max_bytes=1000,task_bytes=[600,400,900,1100,700]))
        self.assertEqual((x['route'],x['batches'],x['review']),('pull',[[1,2],[3],[5]],[4]))
        self.assertTrue(r.recommend(dict(self.good,reviewed_bytes=16385))['split'])
        self.assertEqual(len(r.recommend(dict(self.good,task_bytes=[10]*65))['batches']),2)
    def test_bad(self):
        for bad in (dict(lease='private'),dict(tokens_saved=100000),dict(uncertainty_s=-1),
                    dict(handoff_s=[float('nan')]),dict(pull_s=[True]),dict(reviewed_bytes=False),
                    dict(frozen=1),dict(evidence_sha256='secret')):
            with self.assertRaises(ValueError):
                r.recommend(dict(self.good,**bad))
    def test_cli(self):
        for raw in (b'{"path":"secret"}',b'{"frozen":true,"frozen":true}',b'{"pull_s":[NaN]}'):
            inp=io.TextIOWrapper(io.BytesIO(raw))
            with patch.object(r.sys,'stdin',inp),contextlib.redirect_stdout(io.StringIO()) as f:
                self.assertEqual(r.main(),2)
            self.assertEqual(json.loads(f.getvalue()),dict(route='pull',reason='invalid_metrics'))

if __name__=='__main__':
    unittest.main()
