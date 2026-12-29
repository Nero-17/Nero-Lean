import unittest
from assembly_plan import prepare


class AssemblyTests(unittest.TestCase):
    base = dict(imports=['M'], name='JoinDemo', binders='(x : Nat)',
                statement='x = x', lemmas=['ns.foo', 'ns.bar'], args=['x'])

    def test_candidates(self):
        r = prepare(dict(self.base, premises={'hyp': 'ns.actual'}))
        self.assertIn('ns.foo x ns.actual', r['source'])
        self.assertIn('(hyp := ns.actual)', r['source'])
        self.assertIn('ns.foo (ns.bar x ns.actual)', r['source'])
        self.assertFalse(r['verified'])
        self.assertEqual(len(prepare(dict(self.base, limit=1))['candidates']), 1)

    def test_pending(self):
        r = prepare(dict(self.base, required_premises=['p'], premises={'q': None}))
        self.assertEqual(r['pending'], ['p', 'q'])
        self.assertFalse(r['source'] or r['candidates'])

    def test_reject(self):
        for patch in [dict(name='ns.foo'), dict(lemmas=['sorryAx']), dict(args=['_']),
                      dict(statement='True := by sorry'), dict(statement='True\naxiom x : False'),
                      dict(imports=['M --']), dict(binders='(h : False)', premises={'h':'M.a'}),
                      dict(premises={'a':'b','b':'a'}), dict(limit=17)]:
            with self.assertRaises(ValueError):
                prepare(dict(self.base, **patch))

    def test_forall(self):
        self.assertIn('∀', prepare(dict(self.base, statement='∀ y : Nat, y = y'))['source'])

from assembly_plan import backfill


class BackfillTests(unittest.TestCase):
    frozen = dict(id='t1', version='v14', type='P', witness='w',
                  declaration='ns.act', sha256='a'*64)
    spec = dict(AssemblyTests.base, id='t3', condition_index={'h':frozen})
    event = dict(frozen, status='accepted')

    def test_chain(self):
        out = prepare(dict(AssemblyTests.base, chain=['ab','bc','cd','de'], casts=True))
        self.assertIn('de (cd (bc (ab x)))', out['source'])
        self.assertIn('exact_mod_cast', out['source'])

    def test_backfill(self):
        self.assertEqual(prepare(self.spec)['pending'], ['h'])
        out = backfill(self.spec, [self.event, self.event])
        self.assertTrue(out['ready'])
        self.assertIn('ns.act', out['source'])
        self.assertFalse(out['verified'])

    def test_mismatches(self):
        for field in ['type','witness','version','sha256','declaration']:
            event = dict(self.event, **{field:'changed'})
            r = backfill(self.spec, [event])
            self.assertEqual(r['issues']['h'],field+'_mismatch')
            self.assertFalse(r['source'] or r['ready'])
            self.assertEqual(backfill(self.spec,[event,self.event])['issues']['h'],'conflict')

    def test_cycle(self):
        for dest in ('t1','t3'):
            out=backfill(self.spec,[dict(self.event,depends_on=['t2']),
                                    dict(id='t2',depends_on=[dest])])
            self.assertEqual(out['issues'],{'h':'cycle'})

    def test_external(self):
        row=dict(kind='external', declaration='ns.fooExt', type='P', citation='Thm 1')
        spec=dict(self.spec,condition_index={'h':row})
        self.assertFalse(backfill(spec,[])['ready'])
        row['approved']=True
        self.assertEqual(backfill(spec,[])['external'],['h'])
        self.assertTrue(backfill(spec,[])['ready'])
