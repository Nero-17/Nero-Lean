import unittest
from strategy_selector import plan
from task_packet import wrap


class Selection(unittest.TestCase):
    def test_closed(self):
        for target, ctx, expected in [
                ('True', [], '  exact True.intro'),
                ('theorem z : True := by', [], '  exact True.intro'),
                ('lemma z (x : Nat) : x = x', [], '  rfl'),
                ('3=3', [], '  rfl'),
                ('P', ['h : P'], '  assumption'),
                ('theorem z (h : x = y) : x=y := by', [], '  assumption')]:
            row = dict(id='u', target=target, context=ctx)
            body = plan([row])['probe']['u']
            self.assertEqual(body, expected)
            self.assertTrue(wrap(dict(row, prefix=target+'\n'), body).endswith(expected))

    def test_model(self):
        for target in ['1=2', 'Truex', 'True --', 'True\nrun_tac', 'x = x; sorry',
                       '2^100=2^100', 'a+b=a+b', 'True := by', 'x = x\n#check',
                       'theorem z : True := by admit', 'a'*257, 'x → True',
                       '99999 = 99999', 'by=by', 'a = b', 'x y = xy']:
            self.assertEqual(plan([dict(id='k', target=target)])['model'], ['k'])

    def test_bounds(self):
        for extra in [dict(context=['h : P; run_tac']), dict(context=['h:P']*9),
                      dict(context=['h:P','h:Q']), dict(context=['a'*97]),
                      dict(first_error='failed'), dict(previous_sha='sha')]:
            self.assertFalse(plan([dict(id='k', target='True', **extra)])['probe'])

    def test_batch(self):
        rows = [dict(id=k, target=t) for k,t in zip('abc', ['P','True','False'])]
        r = plan(rows)
        self.assertEqual(r['model'], ['a','c'])
        self.assertEqual(set(r['reasons']), set('abc'))
        self.assertEqual(plan([])['probe'], {})
        for bad in [rows*2, rows*65, [{}], [None], None]:
            with self.assertRaises(ValueError):
                plan(bad)
