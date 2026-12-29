import json, os, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
import strict_check as v

class Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(t.cleanup)
        self.root=r=Path(t.name).resolve()
        src=r/'M.lean'
        src.write_bytes(b'mock only')
        (r/'lean').write_bytes(b'never executed')
        a=dict(module='M',source=str(src),sha256=v.digest(src.read_bytes()),targets=['Demo'])
        self.spec=dict(a,project_root=str(r),out=str(r/'out'),version='v1',lean_path=[])
        v.write(r/'.nero14-policy.json',dict(enabled=True,hostname=v.socket.gethostname(),approved=[a],
            version='v1',lean_path=[],lean_bin=str(r/'lean')))
        mock=patch.object(v,'run',side_effect=self.fake)
        self.runner=mock.start()
        self.addCleanup(mock.stop)
    def fake(self,cmd,cwd,env,seconds,log):
        if '-o' in cmd:
            Path(cmd[cmd.index('-o')+1]).write_bytes(b'object')
            log.write_bytes(b'')
        else:
            log.write_text("'Demo' depends on axioms: [propext, Quot.sound, Classical.choice]\n")
        return 0
    def test_good(self):
        result=v.check(self.spec)
        self.assertTrue(result['ok'],result)
        self.assertFalse(result['declaration_verified'])
        self.assertEqual(result['verification_scope'],'compile_axioms')
        self.assertEqual(result,json.loads(Path(result['receipt']).read_text()))
        self.assertFalse(v.check(self.spec)['ok'])
        self.assertEqual(self.runner.call_count,2)
    def test_stop(self):
        (self.root/'.nero14-stop').touch()
        self.assertEqual(v.check(self.spec)['first_error'],'stopped')
        self.runner.assert_not_called()
    def test_busy(self):
        with v.lock(self.root/'.nero14-writer.lock'):
            self.assertEqual(v.check(self.spec)['status'],'busy')
    def test_drift(self):
        for field,val in [('module','Other'),('targets',['Other']),('version','v2'),('lean_path',['/tmp']),('out','/tmp/foo')]:
            self.assertFalse(v.check(dict(self.spec,**{field:val}))['ok'])
        Path(self.spec['source']).write_bytes(b'drift')
        self.assertEqual(v.check(self.spec)['first_error'],'source drift')
        self.runner.assert_not_called()
    def test_axioms(self):
        for s in ('',"'Demo' depends on axioms: [sorryAx]","'Demo' depends on axioms: [custom]","'Other' does not depend on any axioms"):
            with self.assertRaises(ValueError):
                v.audit(s,['Demo'])
        self.assertEqual(v.audit("'Demo' does not depend on any axioms",['Demo']),{'Demo':[]})
    def test_fail(self):
        def bad(*args):
            args[-1].write_text('warning\nerror: first\nerror: second')
            return 1
        self.runner.side_effect=bad
        result=v.check(self.spec)
        self.assertEqual(result['first_error'],'error: first')
        self.assertEqual(result['steps'][0]['rc'],1)
    def freeze(self):
        policy=self.root/'.nero14-policy.json'
        cfg=json.loads(policy.read_text())
        cfg['approved'][0].update(frozen_types={'Demo':'True'},witnesses={'common':'(1 : Nat)'})
        cfg['lean_sha256']=v.hashfile(self.root/'lean')
        dep=self.root/'dependency'
        dep.write_bytes(b'locked')
        cfg['dependency_sha256']={str(dep):v.hashfile(dep)}
        v.write(policy,cfg)
        return dep

    def test_contract_generation(self):
        self.freeze()
        result=v.check(self.spec)
        self.assertTrue(result['declaration_verified'],result)
        probe=(self.root/'out/Verify14Audit.lean').read_text()
        for part in ('actual.type == expected.type','theorem Verify14Frozen0 : (True) := @Demo','set_option linter.unusedVariables false','actual.value == expected.value',
                     'env.getModuleIdxFor? `Demo','env.getModuleIdx? `M','some (.thmInfo actual)'):
            self.assertIn(part,probe)
    def test_missing_type(self):
        with self.assertRaises(ValueError):
            v.probe_source('M',['Demo'],dict(frozen_types={},witnesses={}))
    def test_dependency_changed(self):
        self.freeze().write_bytes(b'changed')
        self.assertIn('dependency drift',v.check(self.spec)['first_error'])
        self.runner.assert_not_called()
    def test_changed_during_run(self):
        dep=self.freeze()
        def change(*args):
            dep.write_bytes(b'changed')
            return self.fake(*args)
        self.runner.side_effect=change
        r=v.check(self.spec)
        self.assertFalse(r['declaration_verified'])
        self.assertIn('dependency drift',r['first_error'])
    def test_hold_before_audit(self):
        self.freeze()
        def hold(*args):
            (self.root/'.nero14-stop').touch()
            return self.fake(*args)
        self.runner.side_effect=hold
        r=v.check(self.spec)
        self.assertFalse(r['ok'])
        self.assertEqual(self.runner.call_count,1)
        self.assertEqual(r['first_error'],'stopped')
    def test_queue(self):
        (self.root/'inbox').mkdir()
        v.write(self.root/'inbox/job.json',self.spec)
        v.serve(str(self.root),True)
        v.serve(str(self.root),True)
        self.assertTrue(json.loads((self.root/'receipts/job.json').read_text())['ok'])
        self.assertEqual(self.runner.call_count,2)

if __name__=='__main__':
    unittest.main()
