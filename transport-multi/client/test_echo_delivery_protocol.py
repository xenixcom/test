import copy
import unittest
from cryptography.exceptions import InvalidSignature
from echo_multi_client import canon, header, keygen, seal
from echo_delivery_protocol import DeliveryController, DeliveryWorker


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ck, cls.wk = keygen(), keygen()

    def setUp(self):
        self.now = 0
        self.sid = self.id()
        self.c = DeliveryController(self.sid, self.ck, self.wk.public_key(), ttl=10, clock=lambda: self.now)
        self.w = DeliveryWorker(self.sid, self.wk, self.ck.public_key(), ttl=10, clock=lambda: self.now)

    def round(self):
        q = self.c.request()
        r = self.w.respond(q)
        self.assertTrue(self.c.accept(r))
        return q, r

    def complete(self):
        for _ in range(3):
            self.round()

    def test_lost_request(self):
        q = self.c.request()
        self.assertEqual(canon(q), canon(self.c.retry()))
        self.assertTrue(self.c.accept(self.w.respond(self.c.retry())))
        self.assertEqual(self.w.executions, 1)

    def test_lost_response_all_rounds(self):
        for i in range(3):
            q = self.c.request()
            dropped = self.w.respond(q)
            result = self.w.respond(self.c.retry())
            self.assertEqual(canon(result), canon(dropped))
            self.assertTrue(self.c.accept(result))
            self.assertEqual(self.w.executions, i+1)
        self.assertEqual(self.c.phase, 'complete')

    def test_duplicate_response_while_waiting(self):
        _, r = self.round()
        q = self.c.request()
        self.assertFalse(self.c.accept(r))
        self.assertEqual((self.c.seq,self.c.phase), (1,'waiting'))
        self.assertTrue(self.c.accept(self.w.respond(q)))

    def test_same_sequence_different_signed_request(self):
        q = self.c.request()
        r = self.w.respond(q)
        other = seal(self.ck,self.wk.public_key(),q['header'],canon({'source':'0'*64}))
        with self.assertRaises(ValueError): self.w.respond(other)
        self.assertEqual(self.w.executions,1)
        self.assertEqual(canon(self.w.respond(q)),canon(r))

    def test_tampered_retry(self):
        q = self.c.request()
        r = self.w.respond(q)
        other=copy.deepcopy(q); other['ciphertext']='AAAA'
        with self.assertRaises(InvalidSignature): self.w.respond(other)
        self.assertEqual(canon(self.w.respond(q)),canon(r))
        self.assertEqual(self.w.executions,1)

    def test_stale_request_after_next(self):
        q,_=self.round()
        self.round()
        with self.assertRaises(ValueError): self.w.respond(q)
        self.assertEqual(self.w.executions,2)

    def test_retry_budget(self):
        self.c.request()
        for _ in range(3): self.c.retry()
        with self.assertRaises(TimeoutError): self.c.retry()
        self.assertEqual((self.c.seq,self.c.phase,self.c.retries),(0,'waiting',3))

    def test_expiry_blocks_cached_replay(self):
        q=self.c.request(); self.w.respond(q); self.now=10
        with self.assertRaises(TimeoutError): self.c.retry()
        with self.assertRaises(TimeoutError): self.w.respond(q)
        self.assertEqual(self.w.executions,1)

    def test_close_receipt_loss(self):
        self.complete()
        a=self.c.close(); r=self.w.respond(a)
        self.assertTrue(self.w.closed); self.assertFalse(self.c.closed)
        self.assertEqual(canon(r),canon(self.w.respond(self.c.retry())))
        self.assertTrue(self.c.accept(r)); self.assertTrue(self.c.closed)
        self.assertFalse(self.c.accept(r))
        self.assertEqual(self.w.executions,3)
        with self.assertRaises(ValueError): self.c.request()

    def test_close_ack_loss(self):
        self.complete(); a=self.c.close()
        self.assertEqual(canon(a),canon(self.c.retry()))
        self.assertTrue(self.c.accept(self.w.respond(self.c.retry())))
        self.assertTrue(self.c.closed and self.w.closed)

    def test_wrong_close_ack(self):
        self.complete(); a=self.c.close()
        wrong=seal(self.ck,self.wk.public_key(),a['header'],canon({'response_sha256':'0'*64}))
        with self.assertRaises(ValueError): self.w.respond(wrong)
        self.assertFalse(self.w.closed)
        self.assertTrue(self.c.accept(self.w.respond(a)))

    def test_limits(self):
        q=self.c.request()
        large=copy.deepcopy(q); large['ciphertext']='A'*20000
        with self.assertRaisesRegex(ValueError,'envelope exceeds limit'): self.w.respond(large)
        big=seal(self.ck,self.wk.public_key(),header(self.sid,'chat','runner',0,'source'),b'x'*4097)
        with self.assertRaisesRegex(ValueError,'payload exceeds limit'): self.w.respond(big)
        self.assertEqual(self.w.executions,0)
        self.assertTrue(self.c.accept(self.w.respond(q)))

    def test_cached_messages_are_not_mutable(self):
        q=self.c.request(); r=self.w.respond(q)
        original=canon(r)
        q['signature']='changed'; r['signature']='changed'
        self.assertEqual(canon(self.w.respond(self.c.retry())), original)
        self.assertEqual(self.w.executions,1)


if __name__ == '__main__': unittest.main(verbosity=2)
