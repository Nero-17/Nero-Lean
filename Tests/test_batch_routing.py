import unittest
import test_writer_api,writer_api,batch_routing
from writer_api import save,digest,read

class Route(unittest.TestCase):
    setUp=test_writer_api.Service.setUp
    freeze=test_writer_api.Service.freeze
    def prepare(self):
        self.graph['nodes'].pop('B')
        self.f=self.o/'assembly.json'
        self.spec=dict(id='B',name='Joined',statement='P',lemmas=['applyBase'],imports=['Source'])
        self.p=dict(self.w,task='B',lease='leaseB')
        self.tasks[1].update(route='strict',experimental=True,assembly_file=str(self.f),targets=['Joined'],deps=[])
        self.pin()
    def pin(self):
        save(self.f,self.spec)
        self.tasks[1]['assembly_sha256']=digest(self.f)
        self.freeze()
    def act(self):
        return batch_routing.run(self.c,self.p)
    def test_real_prepare_and_idempotence(self):
        self.prepare()
        r=self.act()
        self.assertIn('exact applyBase',r['candidate'])
        self.assertEqual(r,self.act())
        self.assertFalse(r['verified'])
        self.assertFalse((self.o/'queue15.json').exists())
        self.assertFalse((self.o/'.nero14-policy.json').exists())
    def test_drift(self):
        self.prepare()
        save(self.f,dict(self.spec,statement='Q'))
        self.assertRaises(ValueError,self.act)
        self.spec['statement']='Q'
        self.pin()
        self.assertRaises(ValueError,self.act)
    def test_routes(self):
        self.prepare()
        for route,action in [('recheck','native15'),('final','manual'),('direct','native15')]:
            self.tasks[1].update(route=route,has_draft=route=='recheck')
            if route=='recheck': self.tasks[1].update(existing_source=str(self.f),old_sha256=digest(self.f))
            else: self.tasks[1].pop('existing_source',None)
            self.freeze()
            self.assertEqual(self.act()['action'],action)
    def test_block(self):
        self.prepare()
        self.p['actor_id']='old'
        self.assertRaises(ValueError,self.act)
        self.p['actor_id']='new'
        self.graph['paused']=True
        self.assertRaises(ValueError,self.act)
    def test_real_backfill(self):
        self.prepare()
        src=self.o/'approved'
        src.write_text('frozen input')
        rec=self.o/'verified'
        save(rec,dict(task='A',version='V',module='A',ok=True,declaration_verified=True,
            actual_sha256=digest(src),frozen_types={'M.lemmaA':'P'}))
        row=dict(id='A',version='V',type='P',witness='w',declaration='M.lemmaA',sha256=digest(src))
        signed=self.o/'signed'
        save(signed,dict(row,reviewer_id='m',evidence='native-fixture',receipt_sha256=digest(rec),status='accepted',depends_on=[]))
        self.tasks[1]['deps']=['A']
        self.spec.update(condition_index={'hyp':row},signed_inputs={'A':dict(file=str(signed),sha256=digest(signed))})
        self.pin()
        self.assertRaises(ValueError,self.act)
        s=writer_api.state(self.c)
        s['jobs']['A']=dict(stage='pass',source=str(src),sha256=digest(src),receipt=str(rec),receipt_sha256=digest(rec))
        writer_api.record(self.c,s,'A','fixture')
        self.assertIn('applyBase M.lemmaA',self.act()['candidate'])
        save(signed,{})
        self.assertRaises(ValueError,self.act)
if __name__=='__main__': unittest.main()
