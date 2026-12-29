import unittest
import writer_engine as engine
import classification as classifier
import writer_api
import test_writer_engine as fixtures

class Check(unittest.TestCase):
    setUp=fixtures.Engine.setUp
    fake=fixtures.Engine.fake
    freeze=fixtures.Engine.freeze
    def check_failure(self,diagnostic,kind='math'):
        def fake(*args):
            args[-1].write_text(diagnostic)
            return 1
        self.runner.side_effect=fake
        r=engine.execute(self.spec)
        self.assertEqual(r['kind'],kind,r)
        self.assertFalse(r['ok'])
        self.assertEqual(self.runner.call_count,1)
        return r
    def test_branch(self):
        first="M.lean:33:4: error: Invalid alternative name `h`: Expected `ind`"
        r=self.check_failure(first+"\nM.lean:32:4: error: Alternative `ind` has not been provided")
        self.assertEqual(first,r['first_error'])
    def test_positivity(self):
        self.check_failure('M.lean:23:32: error: failed to prove positivity/nonnegativity/nonzeroness')
    def test_type(self):
        text='M.lean:27:48: error: Application type mismatch: The argument\n  tri ?m.286\nhas type\n  X\nbut is expected to have type\n  Y'
        r=self.check_failure(text+'\nin the application\n  other')
        self.assertEqual(text,r['first_error'])
        self.assertEqual(text.splitlines()[0],r['receipt']['first_error'])
    def test_goals(self):
        self.check_failure('M.lean:23:32: error: unsolved goals\n⊢ x = x')
    def test_foreign(self):
        self.check_failure('Other.lean:2:3: error: unsolved goals','contract')
    def test_unknown(self):
        self.check_failure('M.lean:1:0: error: unclassified message','unknown')
    def test_audit(self):
        def fake(*args):
            if args[-1].name=='audit.log':
                args[-1].write_text('Verify14Audit.lean:2:4: error: unsolved goals')
                return 1
            return self.fake(*args)
        self.runner.side_effect=fake
        self.assertEqual(engine.execute(self.spec)['kind'],'audit')
        self.assertEqual(self.runner.call_count,2)
    def test_contract(self):
        self.check_failure('M.lean:1:0: error: frozen declaration mismatch','contract')
    def test_infra(self):
        self.check_failure('M.lean:1:0: error: permission denied','infra')
    def test_timeout(self):
        def fake(*args):
            args[-1].write_text('timeout')
            return 124
        self.runner.side_effect=fake
        self.assertEqual(engine.execute(self.spec)['kind'],'infra')
        self.assertEqual(self.runner.call_count,1)
    def test_cap(self):
        j=dict(mode='production',stage='math')
        for cap in (0,1,2,3,4,999):
            for n in range(5):
                j['history']=[{}]*n
                self.assertEqual(writer_api.can_retry(dict(max_retries=cap),j),n<min(3,cap))
        for stage in ('unknown','contract','audit','infra','stopped','pass'):
            self.assertFalse(writer_api.can_retry({},dict(mode='production',stage=stage)))
