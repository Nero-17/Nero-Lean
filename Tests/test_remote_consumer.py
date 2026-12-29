import unittest
from unittest.mock import patch
import remote_consumer as g


class Resources(unittest.TestCase):
    def setUp(self):
        self.m = dict(cpu=.3,cpus=16,total=64*2**30,available=32*2**30,
                      disks={"/":dict(used=.2,inode_used=.3)})
        self.c = dict(threads_per_job=2,memory_gib_per_job=4)

    def test_memory(self):
        self.assertEqual(g.allowance(self.m,self.c,16,0),5)

    def test_pause(self):
        for key,value in (("cpu",.95),("available",2**30)):
            self.assertEqual(g.allowance(dict(self.m,**{key:value}),self.c,16,0),0)
        for key in ("used","inode_used"):
            with patch.dict(self.m["disks"]["/"],{key:.90}):
                self.assertEqual(g.allowance(self.m,self.c,16,0),0)

    def test_active(self):
        self.assertEqual(g.allowance(self.m,self.c,4,3),1)

    def test_guard(self):
        with patch.object(g.sys,"platform","win32"), self.assertRaises(RuntimeError):
            g.host({})
        with self.assertRaises(RuntimeError):
            g.approved(dict(approved_queue=True,exclusive_queue=True,project_builder=True))
        with self.assertRaises(RuntimeError):
            g.approved({})


if __name__ == "__main__":
    unittest.main()
