import json,unittest
from unittest.mock import patch
from pathlib import Path
import writer_engine as e
import test_strict_check as fixtures
import strict_check as v

class Engine(unittest.TestCase):
    fake=fixtures.Tests.fake
    freeze=fixtures.Tests.freeze
    def setUp(self):
        fixtures.Tests.setUp(self)
        self.dep=self.freeze()
    def test_ok(self):
        first=e.execute(self.spec)
        self.assertTrue(first['ok'],first)
        self.assertEqual(e.execute(self.spec)['receipt'],first['receipt'])
        self.assertEqual(self.runner.call_count,2)
    def test_stop(self):
        (self.root/'.nero15-stop').touch()
        self.assertEqual(e.execute(self.spec)['kind'],'stopped')
        self.runner.assert_not_called()
    def test_strict(self):
        p=self.root/'.nero14-policy.json'
        cfg=json.loads(p.read_text())
        del cfg['approved'][0]['frozen_types']
        v.write(p,cfg)
        self.assertEqual(e.execute(self.spec)['kind'],'contract')
        self.runner.assert_not_called()
    def test_error(self):
        def bad(*args):
            args[-1].write_text('M.lean:1:1: error: type mismatch'+'x'*900)
            return 1
        self.runner.side_effect=bad
        r=e.execute(self.spec)
        self.assertEqual(r['kind'],'math',r)
        self.assertEqual(len(r['first_error']),600)
        self.assertEqual(self.runner.call_count,1)
    def test_not_math(self):
        for msg in ['unknown module Foo','maximum heartbeats','permission denied','internal exception','out of memory']:
            r=dict(steps=[dict(stage='compile',rc=1)],first_error='M.lean:1:1: error: '+msg)
            self.assertEqual(e.classify(r),'infra')
    def test_foreign_diagnostic(self):
        def bad(*args):
            args[-1].write_text('Other.lean:1:1: error: type mismatch')
            return 1
        self.runner.side_effect=bad
        self.assertEqual(e.execute(self.spec)['kind'],'contract')
    def test_audit_contract(self):
        def wrong(*args):
            if args[-1].name=='audit.log':
                args[-1].write_text('Verify14Audit.lean:3:0: error: type mismatch')
                return 1
            return self.fake(*args)
        self.runner.side_effect=wrong
        self.assertEqual(e.execute(self.spec)['kind'],'contract')
        self.assertEqual(self.runner.call_count,2)
    def test_bounded(self):
        def timeout(*args):
            args[-1].write_text('timeout')
            return 124
        self.runner.side_effect=timeout
        for _ in range(2):
            self.assertEqual(e.execute(self.spec)['kind'],'infra')
        self.assertEqual(self.runner.call_count,1)
        self.assertFalse((self.root/'out.v15-retry').exists())
    def test_missing_log(self):
        self.assertTrue(e.execute(self.spec)['ok'])
        (self.root/'out/audit.log').rename(self.root/'out/retained-log')
        self.assertFalse(e.execute(self.spec)['ok'])
        self.assertEqual(self.runner.call_count,2)
    def test_replay(self):
        def fail_once(*args):
            if self.runner.call_count==2:
                args[-1].write_text('audit timeout')
                return 124
            return self.fake(*args)
        self.runner.side_effect=fail_once
        r=e.execute(self.spec)
        self.assertFalse(r['ok'],r)
        self.assertEqual(r['kind'],'infra')
        self.assertEqual(len(r['attempts']),1)
        self.assertEqual(self.runner.call_count,2)
        self.assertFalse(e.execute(self.spec)['ok'])
        self.assertEqual(self.runner.call_count,2)
        # Explicit audit-only recovery after reconciliation, no recompilation.
        recovered=e.replay(r['receipt'],self.spec)
        self.assertTrue(recovered['ok'],recovered)
        e.evidence(recovered,dict(self.spec,out=recovered['out']),True)
        self.assertEqual(self.runner.call_count,3)
        self.assertEqual(self.runner.call_args.args[-1].name,'audit.log')
    def test_tamper(self):
        self.assertTrue(e.execute(self.spec)['ok'])
        (self.root/'out/M.olean').write_bytes(b'changed')
        self.assertFalse(e.execute(self.spec)['ok'])
        self.assertEqual(self.runner.call_count,2)
    def test_reject_changed_compile_before_audit_replay(self):
        def fail(*args):
            if self.runner.call_count==2:
                args[-1].write_text('audit timeout')
                return 124
            return self.fake(*args)
        self.runner.side_effect=fail
        v.check(self.spec)
        (self.root/'out/M.olean').write_bytes(b'changed')
        r=e.execute(self.spec)
        self.assertFalse(r['ok'],r)
        self.assertEqual(r['kind'],'contract')
        self.assertEqual(self.runner.call_count,2)

    def _semantic(self,message):
        def fail(*args):
            args[-1].write_text('M.lean:'+message)
            return 1
        self.runner.side_effect=fail
        r=e.execute(self.spec)
        self.assertEqual(r['kind'],'math',r)
        self.assertEqual(len(r['attempts']),1)
        self.assertEqual(self.runner.call_count,1)
    def test_wave_b10(self):
        self._semantic('15:31: error(lean.unknownIdentifier): Unknown identifier `x`')
    def test_queue_b10(self):
        self._semantic('32:2: error: `dsimp` made no progress')
    def test_queue_b08(self):
        self._semantic('28:77: error: failed to prove positivity/nonnegativity/nonzeroness')
    def test_bad_structured_tag(self):
        r=dict(status='failed',ok=False,steps=[dict(stage='compile',rc=1)],
            first_error='M.lean:3:2: error(notLean): Unknown identifier')
        self.assertEqual(e.classify(r),'unknown')
        self.assertFalse(e.retryable(r))
    def test_queue_b03(self):
        def positivity(*args):
            args[-1].write_text('M.lean:23:32: error: failed to prove positivity/nonnegativity/nonzeroness')
            return 1
        self.runner.side_effect=positivity
        for _ in range(2):
            r=e.execute(self.spec)
            self.assertEqual(r['kind'],'math',r)
            self.assertEqual(len(r['attempts']),1)
        self.assertEqual(self.runner.call_count,1)
    def test_more_semantic_failures(self):
        for msg in ('failed to prove nonnegativity','failed to prove positivity','failed to close the goal',
                    'simp made no progress','no goals to be solved','failed to unify Foo with Bar',
                    'omega failed to prove the goal','unexpected end of input','failed to infer binder type'):
            with self.subTest(msg=msg):
                r=dict(status='failed',ok=False,steps=[dict(stage='compile',rc=1)],first_error='M.lean:23:32: error: '+msg)
                self.assertEqual(e.classify(r),'math')
                self.assertFalse(e.retryable(r))
    def test_unknown_stays_single(self):
        def unknown(*args):
            args[-1].write_text('M.lean:23:32: error: unclassified message')
            return 1
        self.runner.side_effect=unknown
        r=e.execute(self.spec)
        self.assertEqual(r['kind'],'unknown')
        self.assertFalse(r['ok'])
        self.assertEqual(self.runner.call_count,1)
    def test_audit_refusal_stays_single(self):
        def bad(*args):
            if args[-1].name=='audit.log':
                args[-1].write_text('Verify14Audit.lean:23:32: error: failed to prove positivity')
                return 1
            return self.fake(*args)
        self.runner.side_effect=bad
        r=e.execute(self.spec)
        self.assertEqual(r['kind'],'audit')
        self.assertEqual(len(r['attempts']),1)
        self.assertEqual(self.runner.call_count,2)
    def test_nontransient(self):
        for msg,kind in [('out of memory','infra'),('maximum heartbeats','infra'),('permission denied','infra'),
                         ('signature mismatch timeout','contract'),('unauthorized axioms','contract'),
                         ('receipt mismatch','contract'),('kernel exception','infra'),('unknown module','infra'),
                         ('failed to prove positivity','unknown'),('stopped','stopped'),('no space left','infra')]:
            with self.subTest(msg=msg):
                r=dict(status='failed',ok=False,steps=[dict(stage='compile',rc=1)],first_error=msg)
                self.assertEqual(e.classify(r),kind)
                self.assertFalse(e.retryable(r))
    def test_unknown_audit_stays_single(self):
        r=dict(status='failed',ok=False,steps=[dict(stage='compile',rc=0),dict(stage='audit',rc=1)],first_error='audit failed')
        self.assertEqual(e.classify(r),'audit')
        self.assertFalse(e.retryable(r))
    def test_temporary_only(self):
        for msg in ('timeout','resource temporarily unavailable','interrupted system call'):
            r=dict(status='failed',ok=False,steps=[dict(stage='compile',rc=1)],first_error=msg)
            self.assertEqual(e.classify(r),'infra')
            self.assertFalse(e.retryable(r))
        r.update(status='busy')
        self.assertFalse(e.retryable(r))
if __name__=='__main__':
    unittest.main()
