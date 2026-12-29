import unittest, tempfile, json, hashlib, fcntl
from pathlib import Path
import harvest_adapter as g

class Gold(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'Core/vendor')
        self.addCleanup(t.cleanup)
        root = Path(t.name)
        src = root/'submissions'
        self.dst = root/'candidate'
        self.lean = src/'lean/Conjectures'
        self.lean.mkdir(parents=True)
        self.index = {}
        for m,dep in [('A','Conjectures.B'),('B','Conjectures.C'),('C','Mathlib'),('D','Mathlib')]:
            data = ('import '+dep+'\n-- fixture '+m+'\n').encode()
            (self.lean/(m+'.lean')).write_bytes(data)
            self.index['Conjectures.'+m] = hashlib.sha256(data).hexdigest()
        self.records = [dict(id=m,module='Conjectures.'+m,route_id='route',status='verified') for m in 'ABCD']
        (src/'research').mkdir()
        (src/'research/gaps.json').write_text(json.dumps(dict(gaps=self.records)))
        self.s = dict(upstream=str(src),target=str(self.dst),verified_index=str(root/'index.json'),task_ids=['A','D'])
        self.update()
    def update(self):
        raw = json.dumps(self.index).encode()
        Path(self.s['verified_index']).write_bytes(raw)
        self.s['verified_index_sha256'] = hashlib.sha256(raw).hexdigest()
    def test_repeat(self):
        r = g.run(self.s)
        self.assertTrue(r['ok'],r)
        self.assertEqual(len(r['diff']),7)
        self.assertEqual(len(json.loads((self.dst/'Harvested/.locks/A.json').read_text())['files']),3)
        r = g.run(self.s)
        self.assertEqual(r['locked'],['A','D'])
        self.assertFalse(r['diff'])
    def test_revocation(self):
        self.assertTrue(g.run(self.s)['ok'])
        self.records[1]['status']='withdrawn'
        r = g.run(dict(self.s,records=self.records))
        self.assertIn('A',r['alerts'])
        self.assertNotIn('Conjectures.A',r['aggregate'])
        self.assertIn('Conjectures.D',r['aggregate'])
    def test_isolation(self):
        g.run(self.s)
        p = self.dst/'Harvested/Conjectures/C.lean'
        p.write_text('changed')
        r = g.run(self.s)
        self.assertIn('A',r['conflicts'])
        self.assertEqual(r['locked'],['D'])
        self.assertEqual(p.read_text(),'changed')
    def test_index(self):
        self.assertIn('error',g.run(dict(self.s,verified_index_sha256='0'*64)))
        self.assertFalse(self.dst.exists())
        del self.index['Conjectures.C']
        self.update()
        r = g.run(self.s)
        self.assertIn('A',r['conflicts'])
        self.assertEqual(r['ready'],['D'])
        self.index['Conjectures.C']='1'*64
        self.update()
        self.assertIn('digest mismatch',g.run(self.s)['conflicts']['A'])
    def test_busy(self):
        self.dst.mkdir()
        with (self.dst/'.harvest_adapter.lock').open('a') as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            self.assertIn('error',g.run(self.s))
    def test_route(self):
        r = g.run(dict(self.s,task_ids=[],route_ids=['route']))
        self.assertEqual(r['ready'],list('ABCD'),r)
if __name__=='__main__':
    unittest.main()
