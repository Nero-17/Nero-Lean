import importlib
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import bootstrap, workflow, pool, lanes

def demo():
    return json.loads((bootstrap.ROOT/'Examples/Paper.json').read_bytes())

class Workflow(unittest.TestCase):
    def test_imports(self):
        for path,names in bootstrap.MODULES.items():
            for name in names:
                self.assertEqual(Path(importlib.import_module(name).__file__).resolve(),
                                 bootstrap.ROOT/path/(name+'.py'))
    def test_map(self):
        p=demo()
        m=workflow.prepare(p)
        self.assertEqual(m['decision']['action'],'paper')
        self.assertEqual(m['ready'],['left','right'])
        self.assertEqual(m['critical_seconds'],55)
        self.assertEqual(list(workflow.packets(p,['left','right'])['shared']),['domain'])
        p['knowledge']['domain']['requires']=['domain']
        with self.assertRaises(ValueError): workflow.prepare(p)

    def test_no_release(self):
        with tempfile.TemporaryDirectory() as d:
            p=demo()
            with self.assertRaises(ValueError):
                workflow.execute(p,Path(d)/'pool','init',dict(plan_sha256=workflow.fingerprint(p)))
            self.assertFalse((Path(d)/'pool').exists())
    def test_revision(self):
        p=demo()
        p['review']['revision']='changed'
        with self.assertRaises(ValueError): workflow.prepare(p)
    def test_pool(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'pool'
            p=demo()
            run=lambda op,**q:pool.run(root,op,dict(plan_sha256='pin',**q))
            run('init',manager_id='m',merger_id='w',project='example',version='a',workers=2,slots=1)
            run('feed',manager_id='m',tasks=workflow.prepare(p)['tasks'])
            run('enroll',manager_id='m',actors=[dict(id=k,path='/root/'+k,role='solver') for k in ('a','b','c')])
            self.assertIsNone(run('claim',actor_id='a',task='combine')['task'])
            for k in ('a','b'):
                self.assertTrue(run('claim',actor_id=k)['task'])
            self.assertIsNone(run('claim',actor_id='c')['task'])
            with self.assertRaises(ValueError):pool.run(root,'claim',dict(plan_sha256='wrong',actor_id='a'))
            run('stop',manager_id='m')
            with self.assertRaises(ValueError):run('claim',actor_id='a')
            with self.assertRaises(ValueError):run('resume',manager_id='m')
            self.assertTrue(run('status')['stopped'])
