import tempfile
import unittest
from pathlib import Path

from dlkit import tasks


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "tasks.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_list(self):
        ids = tasks.add_urls(self.db, [
            "https://example.com/a.zip",
            "https://www.youtube.com/watch?v=abc",
            "https://huggingface.co/Qwen/Qwen3-8B",
            "   ",
        ])
        self.assertEqual(len(ids), 3)
        rows = {r["id"]: r for r in tasks.list_tasks(self.db)}
        self.assertEqual(rows[ids[0]]["kind"], "direct")
        self.assertEqual(rows[ids[0]]["title"], "a.zip")
        self.assertEqual(rows[ids[1]]["kind"], "video")
        self.assertEqual(rows[ids[2]]["kind"], "hf")
        self.assertEqual(rows[ids[2]]["title"], "Qwen/Qwen3-8B")
        self.assertTrue(all(rows[i]["status"] == "queued" for i in ids))

    def test_bad_url_rejects_batch(self):
        with self.assertRaises(ValueError):
            tasks.add_urls(self.db, ["https://example.com/ok.zip", "https://"])
        self.assertEqual(tasks.list_tasks(self.db), [])

    def test_pause_only_direct_running(self):
        tid = tasks.add_urls(self.db, ["https://example.com/a.zip"])[0]
        self.assertFalse(tasks.request_pause(self.db, tid))  # queued 不能暂停
        tasks.update(self.db, tid, status="running", gid="g1")
        self.assertTrue(tasks.request_pause(self.db, tid))
        self.assertEqual(tasks.get(self.db, tid)["status"], "paused")
        self.assertTrue(tasks.request_resume(self.db, tid))
        self.assertEqual(tasks.get(self.db, tid)["status"], "running")

        vid = tasks.add_urls(self.db, ["https://www.youtube.com/watch?v=abc"])[0]
        tasks.update(self.db, vid, status="running")
        self.assertFalse(tasks.request_pause(self.db, vid))

    def test_cancel_and_delete_lifecycle(self):
        tid = tasks.add_urls(self.db, ["https://example.com/a.zip"])[0]
        self.assertFalse(tasks.request_delete(self.db, tid))  # 进行中/排队不能删
        self.assertTrue(tasks.request_cancel(self.db, tid))
        self.assertEqual(tasks.get(self.db, tid)["status"], "canceled")
        self.assertFalse(tasks.request_cancel(self.db, tid))  # 幂等保护：已是终态
        self.assertTrue(tasks.request_retry(self.db, tid))
        self.assertEqual(tasks.get(self.db, tid)["status"], "queued")
        tasks.request_cancel(self.db, tid)
        self.assertTrue(tasks.request_delete(self.db, tid))
        self.assertIsNone(tasks.get(self.db, tid))

    def test_reset_stale(self):
        tid = tasks.add_urls(self.db, ["https://example.com/a.zip"])[0]
        tasks.update(self.db, tid, status="running", gid="deadbeef")
        self.assertEqual(tasks.reset_stale(self.db), 1)
        row = tasks.get(self.db, tid)
        self.assertEqual(row["status"], "queued")
        self.assertEqual(row["gid"], "")

    def test_update_rejects_unknown_field(self):
        tid = tasks.add_urls(self.db, ["https://example.com/a.zip"])[0]
        with self.assertRaises(ValueError):
            tasks.update(self.db, tid, hacker="x")


if __name__ == "__main__":
    unittest.main()
