import unittest,json,sqlite3,tempfile,hashlib
from pathlib import Path
from dependency_graph import scan,load,annotate,refresh,route,references

class GraphTest(unittest.TestCase):
    def test_scan(self):
        self.assertEqual(scan('/- /- sorry -/ import B -/\npublic import A C -- sorry\n#check "sorry"'),({'A','C'},False))
        self.assertTrue(scan('by sorry')[1])
    def test_closure(self):
        nodes={k:dict(stage=s,flags=[],acceptance=list(p),kind='proof') for k,s,p in [
            ('a','review',''),('b','queued','a'),('c','returned','d'),('d','returned','c'),('e','queued','c'),('f','queued','x')]}
        annotate(nodes)
        self.assertTrue(nodes['a']['ready'])
        self.assertEqual(nodes['a']['unlocks'],1)
        self.assertFalse(nodes['b']['ready'])
        self.assertIn('cycle',nodes['c']['flags'])
        self.assertEqual(nodes['e']['pending'],['c'])
        self.assertIn('unknown_dependency',nodes['f']['flags'])
    def test_pair(self):
        g={'nodes':{k:dict(stage='queued',flags=[],acceptance=list(p),imports=[],kind='proof') for k,p in [('a',''),('b',''),('c','ab')]}}
        r=route(refresh(g))
        self.assertEqual(r[0]['partners'],['b'])
        self.assertEqual(r[0]['targets'],['c'])
        g['nodes']['a']['stage']='returned'
        self.assertEqual(route(refresh(g))[0]['partners'],[])
    def test_names(self):
        n={'a':{'imports':[]},'b':{'imports':['a']},'c':{'imports':[]}}
        references(n,{'a':'namespace X\ntheorem foo : True := by trivial','b':'namespace Y\ntheorem foo : True := X.foo','c':'namespace X\nprivate theorem foo : True := by trivial'})
        self.assertEqual(n['b']['reference_candidates'],{'a':['X.foo']})
        self.assertFalse(n['a']['name_review'])
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            w=Path(root)/'work'
            (w/'nero10-private').mkdir(parents=True)
            db=w/'nero10-private/state.sqlite3'
            d=dict(project='test',version='1',tasks={},v11=dict(cases={}),v12=dict(cards={}))
            for k,text in [('A','import B'),('B','-- empty')]:
                source='work/'+k+'.lean'
                (w.parent/source).write_text(text)
                sha=hashlib.sha256(text.encode()).hexdigest()
                ref=source+'#'+sha
                d['tasks'][k]=dict(state='delivered',evidence=ref)
                d['v11']['cases'][k]=dict(source=source,sha256=sha,ref=ref,module=k,stage='review' if k=='B' else 'returned',receipt='x',path=['r'],reviews=[dict(actor='r')])
            con=sqlite3.connect(db)
            con.executescript('create table state(data);create table journal(seq);insert into journal values(7);')
            con.execute('insert into state values (?)',(json.dumps(d),))
            con.commit()
            con.close()
            before=db.read_bytes()
            g=load(w)
            self.assertEqual(g['seq'],7)
            self.assertTrue(g['nodes']['A']['import_pending'])
            self.assertEqual(g['nodes']['A']['pending'],['B'])
            (w/'B.lean').write_text('changed')
            self.assertIn('sha256_mismatch',load(w)['nodes']['B']['flags'])
            (w/'B.lean').unlink()
            self.assertIn('missing_source',load(w)['nodes']['B']['flags'])
            self.assertEqual(before,db.read_bytes())

if __name__=='__main__': unittest.main()
