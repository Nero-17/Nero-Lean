import json
import unittest
import packed_context as p


class Codec(unittest.TestCase):
    definition='def D (x : Nat) : Nat := x + 1'
    rows=[dict(id='A',target='D 1 = 2',context=[definition,'x : Nat',definition],
               hints=['rfl'],predecessors=['P','Q']),
          dict(id='B',target='∀ x, D x = x + 1',context=['x : Nat',definition],
               hints=['rfl'],predecessors=['Q','P'],first_error='mismatch',retry_of='a'*64)]
    ack=dict(actor_id='native_worker',version='v1',context=[definition],
             sha256=p.context_digest([definition]))
    known=dict(actor_id='native_worker',version='v1',ack=ack)

    def test_roundtrip(self):
        bundle=p.pack(self.rows)
        self.assertEqual(bundle['pool'],[self.definition,'x : Nat','P','Q','rfl'])
        self.assertEqual(p.unpack(json.loads(json.dumps(bundle))),self.rows)
        self.assertEqual(p.unpack(p.pack([dict(id='T',target='True',hints=[])])),
                         [dict(id='T',target='True',hints=[])])

    def test_ack(self):
        b=p.pack(self.rows,known=self.known)
        self.assertNotIn('native_worker',json.dumps(b))
        self.assertEqual(b['base'],self.ack['sha256'])
        self.assertNotIn(self.definition,b['pool'])
        self.assertEqual(p.unpack(b,self.known),self.rows)
        for known in [None,{},dict(self.known,actor_id='wrong'),dict(self.known,version='wrong'),
                      dict(self.known,ack=dict(self.ack,sha256='b'*64)),
                      dict(self.known,ack=dict(self.ack,context=['different']))]:
            self.assertEqual(p.pack(self.rows,known=known),p.pack(self.rows))
            with self.assertRaises(ValueError):
                p.unpack(b,known)

    def test_budget(self):
        rows=[dict(id=str(i),target='∀'*70) for i in range(3)]
        b=p.pack(rows,350)
        self.assertEqual(b['deferred'],['1','2'])
        self.assertEqual(p.unpack(b),rows[:1])
        self.assertLessEqual(len(p._bytes(b)),350)
        self.assertEqual(p.pack(rows,max_bytes=len(p._bytes(b))),b)
        over=p.pack([dict(id='huge',target='∀'*500),rows[0]],350)
        self.assertEqual(over['rejected'],['huge'])
        self.assertEqual(p.unpack(over),rows[:1])
        with self.assertRaises(ValueError):
            p.pack(rows,1)

    def test_private(self):
        r=self.rows[0]
        b=p.pack([dict(r,source='/mnt/private',actor_id='private',lease='secret')])
        self.assertEqual(p.unpack(b),[r])
        for private in ['/home/x','C:/Users/x','/srv/private','../private/key','Bearer xxx',
                        'password=secret','lease: secret','https://example.org']:
            with self.assertRaises(ValueError):
                p.pack([dict(r,first_error=private)])

    def test_malformed(self):
        for data in [self.rows*2,[{'id':'X'}],[dict(self.rows[0],retry_of='abc')],
                     [dict(self.rows[0],hints='oops')],[dict(self.rows[0],context=[{}])]]:
            with self.assertRaises(ValueError):
                p.pack(data)
        for ref in [-1,999,False,None]:
            b=p.pack(self.rows)
            b['items'][0]['hints']=[ref]
            with self.assertRaises(ValueError):
                p.unpack(b)
        b=p.pack(self.rows)
        b['pool'].append('unreferenced')
        with self.assertRaises(ValueError):
            p.unpack(b)
