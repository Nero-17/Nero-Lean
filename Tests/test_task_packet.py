import unittest
import task_packet as p


class Packets(unittest.TestCase):
    task = dict(id='t',target='True',prefix='theorem T : True := by\n',suffix='\n')

    def test_minimal(self):
        r=p.make(dict(self.task,manager='ignore',lease='ignore',hints=['use h','use h'],
                      context=['h : True'],error='/home/u/x:2: error: mismatch\nprivate'))
        self.assertEqual(r['packet'],dict(id='t',target='True',context=['h : True'],
                                         hints=['use h'],first_error='mismatch'))
        self.assertTrue(r['ready'])

    def test_budget(self):
        for k in ('context','hints','deps','target'):
            r=p.make(dict(self.task,max_bytes=70,**{k:'∀'*100}))
            self.assertEqual(r['reason'],'packet_over_budget')
            self.assertFalse(r['ready'] or r['packet'])
        self.assertEqual(p.make(dict(self.task,target_sha256='changed'))['reason'],
                         'target_digest_mismatch')

    def test_routes(self):
        for route,fields in [('direct',{}),('batch',dict(template='simp')),
                              ('conditional',dict(deps=['p'])),
                              ('strict',dict(route='direct',shared_witness='w')),
                              ('recheck',dict(existing_source='old')),
                              ('final',dict(final=True, shared_witness='w'))]:
            r=p.make(dict(self.task,**fields))
            self.assertTrue(r['ready'])
            self.assertEqual(r['route'],route)
            self.assertEqual(bool(r['packet']),route in ('direct','batch','conditional'))
        self.assertEqual(p.make(dict(self.task,deps=['p']))['packet']['predecessors'],['p'])

    def test_fail_closed(self):
        for route in ('batch','recheck'):
            self.assertFalse(p.make(dict(self.task,route=route))['ready'])
        for fields in [dict(route='skip'),dict(context=['/mnt/data']),dict(hints=['Bearer secret']),
                       dict(deps=[{'secret':True}]),dict(target='')]:
            with self.assertRaises(ValueError):
                p.make(dict(self.task,**fields))

    def test_wrap(self):
        body='  exact h\n'
        self.assertEqual(p.wrap(self.task,body),self.task['prefix']+body+self.task['suffix'])
        for text in ['  sorry','  exact sorryAx _ True','  admit','  trivial\naxiom x : False',
                     '  trivial\n  #eval 1','  exact (h','  run_tac x','  exact h /-',
                     '  trivial\n  set_option x true','  \u200bsorry','  exact h\nnewCommand']:
            with self.assertRaises(ValueError):
                p.wrap(self.task,text)
        for fields in [dict(target='False'),dict(suffix_sha256='bad'),dict(prefix_sha256='bad')]:
            with self.assertRaises(ValueError):
                p.wrap(dict(self.task,**fields),body)


class FrozenContext(unittest.TestCase):
    definition='def D (x : Nat) : Nat := x + 1'
    task=dict(id='B04',target='D 1 = 2',
              prefix=definition+'\ntheorem hidden : True := by trivial\ntheorem B04 : D 1 = 2 := by\n',
              require_context=True,context=['x : Nat'])

    def test_missing_and_compatible(self):
        for k in ['def','abbrev','structure','inductive','class','instance','opaque']:
            t=dict(self.task,prefix='private '+k+' D\n')
            self.assertEqual(p.make(t)['reason'],'missing_required_context')
        self.assertTrue(p.make(dict(self.task,require_context=False))['ready'])
        self.assertTrue(p.make({k:v for k,v in self.task.items() if k!='require_context'})['ready'])
        with self.assertRaises(ValueError):
            p.wrap(self.task,'  rfl\n')

    def test_frozen_fill(self):
        import hashlib
        expected=hashlib.sha256(('["x : Nat","'+self.definition+'"]').encode()).hexdigest()
        task=dict(self.task,required_context=[self.definition,self.definition],context_sha256=expected)
        r=p.make(task)
        self.assertTrue(r['ready'])
        self.assertEqual(r['packet']['context'],['x : Nat',self.definition])
        self.assertNotIn('hidden',str(r))
        self.assertEqual(p.make(dict(task,max_bytes=r['bytes']))['packet'],r['packet'])
        over=p.make(dict(task,max_bytes=r['bytes']-1))
        self.assertEqual(over['reason'],'packet_over_budget')
        self.assertFalse(over['packet'])
        for patch in [dict(context_sha256='0'*64),dict(context=['x : Int']),
                      dict(required_context=[self.definition+' + 1'])]:
            bad=p.make(dict(task,**patch))
            self.assertEqual(bad['reason'],'context_digest_mismatch')
            self.assertFalse(bad['packet'])

    def test_proof_leak(self):
        for row in ['theorem hidden : True := by trivial', self.definition+'\nlemma answer : True',
                    'def D : True := by trivial','def D := sorry','def D := 1 -- private',
                    '/mnt/private/task.lean','D']:
            r=p.make(dict(self.task,required_context=[row],context_sha256='0'*64))
            self.assertFalse(r['ready'] or r['packet'])

    def test_strict_requires_digest(self):
        t=dict(self.task,required_context=[self.definition])
        for patch in [{},dict(context_sha256=None),dict(context_sha256=''),
                      dict(context_sha256='a'*63),dict(context_sha256='A'*64),
                      dict(context_sha256='g'*64),dict(context_sha256=5),
                      dict(context_sha256='0'*64)]:
            task=dict(t,**patch)
            r=p.make(task)
            self.assertFalse(r['ready'] or r['packet'])
            self.assertIn(r['reason'],['missing_context_digest','invalid_context_digest',
                                       'context_digest_mismatch'])
            with self.assertRaises(ValueError):
                p.wrap(task,'  rfl\n')
        valid=dict(t,context_sha256=p.context_digest(['x : Nat',self.definition]))
        self.assertTrue(p.make(valid)['ready'])
        self.assertEqual(p.wrap(valid,'  rfl\n'),t['prefix']+'  rfl\n')
        self.assertTrue(p.make(dict(t,require_context=False))['ready'])
        self.assertFalse(p.make(dict(t,prefix='theorem T : True := by\n'))['ready'])
