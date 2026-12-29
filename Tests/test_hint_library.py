import unittest,subprocess
from unittest.mock import patch
import hint_library as h
class TestHints(unittest.TestCase):
    def test_invalid(self):
        for v in ([],None,{},[{}],[{'target':42}],[{'id':'Nat.choose','target':'True','first_error':'Real.log'}]):
            self.assertEqual(h.hints(v),[])
    def test_fail_closed(self):
        for value in (b'other',TimeoutError(),subprocess.TimeoutExpired('git',1)):
            with patch.object(h,'_git',side_effect=[value]):
                self.assertEqual(h.hints([{'target':'Nat.choose n k'}]),[])
    def test_headers(self):
        src='theorem choose_self (n : ℕ) : choose n n = 1 := by SECRET\nlemma bad : True := by SECRET\ntheorem choose_self : by SECRET := by foo'
        self.assertEqual(list(h._headers(src,'Nat',['choose_self'])),['Nat.choose_self (n : ℕ) : choose n n = 1'])
    def test_real(self):
        if not h._ROOT.is_dir(): self.skipTest('approved Mathlib unavailable')
        for target,key in [('Nat.choose n k ≤ 2 ^ n','Nat.choose'),('Real.log (x * y)','Real.log'),('Subgroup.relIndex H K * K.index','Subgroup.'),('orderOf x ∣ n','orderOf')]:
            out=h.hints([{'target':target+' ../../SECRET','answer':'SECRET','root':'/tmp/SECRET'}])
            self.assertTrue(any(x.startswith(key) for x in out),out)
            self.assertLessEqual(len(out),5)
            self.assertLessEqual(len(''.join(out).encode()),850)
            self.assertNotRegex(' '.join(out),r'SECRET|:=|\bby\b|/tmp/')
if __name__=='__main__': unittest.main()
