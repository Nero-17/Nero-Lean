import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import packet_preflight as p


class Preflight(unittest.TestCase):
    x='def X (i : Nat) := i+1'
    y='abbrev Y (i : Nat) := X i'
    target='theorem A (i : Nat) : Y i = i+1 := by'
    task=dict(id='A',prefix=x+'\n'+y+'\n'+target,target=target)

    def test_transitive(self):
        self.assertEqual(p.check_task(self.task)['missing'],['X','Y'])
        self.assertEqual(p.check_task(dict(self.task,context=[self.y]))['missing'],['X'])
        self.assertEqual(p.check_task(dict(self.task,context=[self.x,self.y]))['status'],'clear')

    def test_required(self):
        lines=[self.x,self.y]
        task=dict(self.task,require_context=True,required_context=lines,
                  context_sha256=p.task_packet.context_digest(lines))
        self.assertEqual(p.check_task(task)['status'],'clear')
        with patch.object(p.packed_context,'unpack',return_value=[dict(id='A',target=self.target)]):
            self.assertIn('required_context_filtered',p.check_task(task)['issues'])
        self.assertIn('packet_blocked',p.check_task(dict(task,max_bytes=50))['issues'])

    def test_spoof(self):
        self.assertEqual(p.check_task(dict(self.task,hints=[self.x,self.y],
                                          unknown=[self.y]))['missing'],['X','Y'])
        self.assertEqual(p.check_task(dict(self.task,context=['-- '+self.x,self.y]))['missing'],['X'])
        self.assertEqual(p.check_task(dict(self.task,context=[self.x+'+1',self.y]))['status'],'review')
        self.assertEqual(p.check_task(dict(self.task,prefix='notation X => Q\n'+self.task['prefix'],
                                           context=[self.x,self.y]))['status'],'review')

    def test_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'m'
            data=json.dumps(dict(tasks=[dict(self.task,lease='not_for_output')])).encode()
            path.write_bytes(data)
            out=io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(p.main([str(path),hashlib.sha256(data).hexdigest()]),1)
                self.assertEqual(p.main([str(path),'0'*64]),2)
                self.assertEqual(p.main([]),2)
            self.assertNotIn('not_for_output',out.getvalue())
            self.assertNotIn(self.target,out.getvalue())
            self.assertNotIn(d,out.getvalue())
