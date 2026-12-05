import unittest

from editor.export_queue import (CANCELLED, DONE, ENCODING, FAILED, READY, ExportQueue)


class QueueTest(unittest.TestCase):
    def make(self, n=3):
        q = ExportQueue()
        for i in range(n):
            q.add(f"v{i}", f"/tmp/v{i}.mp4", object(), {"crf": 20})
        return q

    def test_runs_in_order_and_stops_at_end(self):
        q = self.make()
        first = q.start()
        self.assertEqual(first.name, "v0")
        self.assertEqual(first.status, ENCODING)
        nxt = q.finish(first.id, DONE)
        self.assertEqual(nxt.name, "v1")
        nxt = q.finish(nxt.id, FAILED, "boom")
        self.assertEqual(nxt.name, "v2")
        self.assertIsNone(q.finish(nxt.id, DONE))
        self.assertFalse(q.running)
        self.assertEqual([i.status for i in q.items], [DONE, FAILED, DONE])
        self.assertEqual(q.items[0].progress, 100)

    def test_stop_prevents_next(self):
        q = self.make()
        a = q.start()
        q.stop()
        self.assertIsNone(q.finish(a.id, CANCELLED))
        self.assertEqual(q.items[1].status, READY)

    def test_move_remove_rules(self):
        q = self.make()
        a = q.start()
        self.assertFalse(q.move(a.id, 1))            # lo que exporta no se mueve
        self.assertFalse(q.remove(a.id))
        b = q.items[1]
        self.assertFalse(q.move(b.id, -1))           # tampoco se cruza con él
        self.assertTrue(q.move(q.items[2].id, -1))
        self.assertEqual([i.name for i in q.items], ["v0", "v2", "v1"])
        self.assertTrue(q.remove(q.items[1].id))
        self.assertEqual(len(q.items), 2)

    def test_cancel_retry_clear(self):
        q = self.make(2)
        self.assertEqual(q.cancel(q.items[1].id), "now")
        self.assertEqual(q.items[1].status, CANCELLED)
        a = q.start()
        self.assertEqual(q.cancel(a.id), "worker")
        q.finish(a.id, CANCELLED)
        self.assertTrue(q.has_finished())
        self.assertTrue(q.retry(q.items[1].id))
        self.assertEqual(q.items[1].status, READY)
        self.assertEqual(q.clear_finished(), 1)
        self.assertEqual(len(q.items), 1)

    def test_progress_label(self):
        q = self.make(1)
        a = q.start()
        q.set_progress(a.id, 140)
        self.assertEqual(a.progress, 100)
        q.set_progress(a.id, 42)
        self.assertIn("42 %", a.label())


if __name__ == "__main__":
    unittest.main()
