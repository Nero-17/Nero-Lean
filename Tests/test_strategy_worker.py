import unittest
from unittest.mock import patch
import strategy_worker as v, test_repair_worker as old, writer_api

class Worker(unittest.TestCase):
    setUp=old.Batch.setUp
    freeze=old.Batch.freeze
    act=old.Batch.act
    worker=old.Batch.worker
    independent=old.Batch.independent
    test_roles=lambda self: self.assertEqual(v.execute(dict(self.worker,actor_id='wrong'),self.c,'pull',{'A':None})['status'],'rejected')
    test_stop=old.Batch.test_stop
    test_expire=old.Batch.test_expire
    test_gate=old.Batch.test_gate
    test_concurrent=old.Batch.test_concurrent
    test_repair=old.Batch.test_repair
    test_batch=old.Batch.test_batch
    def ask(self,action='pull',items=None):
        return v.execute(self.worker,self.c,action,items or {'A':None})
    def test_split(self):
        self.independent()
        with patch('strategy_selector.plan',return_value=dict(probe={'A':'  exact h'},model=['B'])):
            first=self.ask(items=dict.fromkeys('AB'))
        self.assertEqual(first['status'],'ready',first)
        self.assertEqual([x['id'] for x in first['packet']['items']],['B'])
        self.assertEqual(first['submitted'][0]['id'],'A')
        with patch('strategy_selector.plan',side_effect=AssertionError):
            again=self.ask()
        self.assertEqual(again['readback'][0]['sha256'],first['submitted'][0]['sha256'])
        self.assertEqual(len(writer_api.state(self.c)['events']),1)
    def test_stop_mid(self):
        self.independent()
        def stop(rows):
            (self.o/'.nero15-stop').touch()
            return dict(probe={'A':'  exact h'},model=[])
        with patch('strategy_selector.plan',side_effect=stop):
            self.assertEqual(self.ask()['status'],'stopped')
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_bad_partition(self):
        self.independent()
        for p in [dict(probe={'B':'  exact h'},model=[]),dict(probe={'A':'  exact h'},model=['A'])]:
            with patch('strategy_selector.plan',return_value=p):
                self.assertEqual(self.ask()['status'],'rejected')
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_all(self):
        self.independent()
        with patch('strategy_selector.plan',return_value=dict(probe={'A':'  exact h'},model=[])):
            r=self.ask()
        self.assertEqual(r['status'],'submitted',r)
        self.assertNotIn('packet',r)
    def test_auto_repair(self):
        real=self.ask
        def ask(action='pull',items=None):
            if action=='submit' and items=={'A':'  exact h'}:
                with patch('strategy_selector.plan',return_value=dict(probe={'A':'  exact h'},model=[])):
                    return real()
            with patch('strategy_selector.plan',side_effect=AssertionError):
                response=real(action,items)
            if action=='repair' and 'packet' in response:
                self.assertEqual(response['packet']['items'][0]['previous_body'],'  exact h')
            return response
        self.ask=ask
        old.Batch.test_repair(self)
