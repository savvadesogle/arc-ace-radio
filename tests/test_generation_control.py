#!/usr/bin/env python3
"""Offline tests for generation control: pause (suspend) and stop (cancel).

POST /api/radio/generation/pause {paused}:
  - RadioState.generation_paused blocks every new claim (try_claim_pool_start),
    even when the buffer has free slots / manual extra slots are pending;
  - the flag is persisted in state_db and restored on restart;
  - _apply_generation_pause() suspends only workers that have a track in work.
POST /api/radio/generation/stop:
  - bumps the cancel epoch (planner check) and asks every pool worker to cancel;
  - RadioState.cancel_generating() drops the placeholder without history.

Run from ace-radio/:
    python -m unittest tests.test_generation_control -v
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

_IMPORT_ERROR = None
try:
    import server
    import headless_generator as hg
except Exception as exc:  # pragma: no cover - import failure path
    server = None
    hg = None
    _IMPORT_ERROR = exc


class _FakeWorker:
    def __init__(self):
        self.suspend_calls = 0
        self.resume_calls = 0
        self.cancel_calls = 0
        self._suspended = False

    def suspend(self):
        self.suspend_calls += 1
        self._suspended = True
        return True

    def resume(self):
        self.resume_calls += 1
        self._suspended = False
        return True

    def request_cancel(self):
        self.cancel_calls += 1
        return True

    def is_suspended(self):
        return self._suspended


class _FakeGen:
    def __init__(self):
        self.workers = {}

    def worker(self, pool):
        pid = pool.get("id")
        w = self.workers.get(pid)
        if w is None:
            w = self.workers[pid] = _FakeWorker()
        return w


class TestGenerationPauseState(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server from {BASE_DIR}: {_IMPORT_ERROR!r}")
        if len(server.ACE_POOLS) < 1:
            self.skipTest("needs a configured ACE_POOL")
        self.primary_id = server.ACE_POOLS[0]["id"]
        self.tmpdir = tempfile.mkdtemp(prefix="ace-radio-genctl-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.db_path = os.path.join(self.tmpdir, "state_db.json")
        patches = [
            patch.object(server, "_PERSISTED_DB", {}),
            patch.object(server, "get_tracks_dir", lambda: self.tmpdir),
            patch.object(server, "STATE_DB_PATH", self.db_path),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.st = server.RadioState()
        self.st.mode["buffer"] = 2
        self.st.mode["turbo"] = False
        self.st.pool_busy = {p["id"]: None for p in server.ACE_POOLS}
        self.st.ready = [{"id": "playing", "status": "ready", "title": "playing"}]

    def test_pause_defaults_off(self):
        self.assertFalse(self.st.is_generation_paused())
        self.assertFalse(self.st.snapshot()["cache"]["generation_paused"])

    def test_pause_blocks_new_claims(self):
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.st.release_pool_start(self.primary_id)
        with self.st.lock:
            self.st.pool_busy[self.primary_id] = None
        self.st.set_generation_paused(True)
        self.assertTrue(self.st.is_generation_paused())
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))
        self.st.set_generation_paused(False)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))

    def test_pause_blocks_even_with_pending_extra_slots(self):
        self.assertEqual(self.st.request_extra_generation(1), 1)
        self.st.set_generation_paused(True)
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))
        # Ручной слот не потерян: после снятия паузы он всё ещё ждёт.
        self.assertEqual(self.st.pending_extra_generations(), 1)
        self.st.set_generation_paused(False)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))

    def test_pause_persisted_in_db_and_restored(self):
        self.st.set_generation_paused(True)
        with open(self.db_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertIs(data.get("generation_paused"), True)
        with patch.object(server, "_PERSISTED_DB", data):
            restored = server.RadioState()
        self.assertTrue(restored.is_generation_paused())

    def test_snapshot_exposes_paused_flag(self):
        self.st.set_generation_paused(True)
        snap = self.st.snapshot()
        self.assertIs(snap["cache"]["generation_paused"], True)
        self.st.set_generation_paused(False)
        self.assertIs(self.st.snapshot()["cache"]["generation_paused"], False)

    def test_stop_bumps_cancel_epoch(self):
        e0 = self.st.cancel_epoch()
        self.assertEqual(self.st.request_stop_generation(), e0 + 1)
        self.assertEqual(self.st.cancel_epoch(), e0 + 1)

    def test_cancel_generating_drops_placeholder_without_history(self):
        track = {"id": "t1", "status": "generating", "pool_id": self.primary_id}
        self.st.generating_by_id = {"t1": track}
        self.st.generating = track
        self.st.pool_busy[self.primary_id] = "t1"
        ready_before = len(self.st.ready)
        hist_before = len(self.st.history)
        self.st.cancel_generating(track)
        self.assertNotIn("t1", self.st.generating_by_id)
        self.assertIsNone(self.st.pool_busy[self.primary_id])
        self.assertIsNone(self.st.generating)
        self.assertEqual(len(self.st.ready), ready_before)
        self.assertEqual(len(self.st.history), hist_before)


class TestHeadlessControls(unittest.TestCase):
    def setUp(self):
        if hg is None:
            self.fail(f"BLOCKED: cannot import headless_generator from {BASE_DIR}: {_IMPORT_ERROR!r}")
        self.tmpdir = tempfile.mkdtemp(prefix="ace-radio-hg-ctl-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)

    def _worker(self, pool_id="pool-test"):
        return hg.PoolWorker(
            {"id": pool_id, "port": 1}, sys.executable, "generator_worker.py",
            self.tmpdir, self.tmpdir, self.tmpdir, log_fn=lambda *_a, **_k: None,
        )

    def test_idle_worker_suspend_is_noop(self):
        w = self._worker()
        self.assertFalse(w.is_suspended())
        self.assertFalse(w.suspend())  # процесса нет — нечего морозить
        self.assertFalse(w.is_suspended())
        self.assertTrue(w.resume())

    def test_request_cancel_sets_flag(self):
        w = self._worker()
        self.assertFalse(w._cancel_requested)
        self.assertTrue(w.request_cancel())
        self.assertTrue(w._cancel_requested)

    def test_cancelled_error_is_not_transient(self):
        err = hg.GenerationCancelled()
        self.assertIsInstance(err, hg.GeneratorError)
        self.assertFalse(err.transient)

    def test_tree_pids_contains_root(self):
        self.assertIn(os.getpid(), hg._tree_pids(os.getpid()))
        self.assertEqual(hg._tree_pids(0), [])

    def test_suspend_resume_foreign_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            time.sleep(0.3)
            self.assertTrue(hg._suspend_pid(proc.pid, True))
            self.assertTrue(hg._suspend_pid(proc.pid, False))
        finally:
            try:
                hg._suspend_pid(proc.pid, False)
            except Exception:
                pass
            proc.kill()
            proc.wait(timeout=10)

    def _new_state(self, db_name):
        with patch.object(server, "_PERSISTED_DB", {}), \
                patch.object(server, "get_tracks_dir", lambda: self.tmpdir), \
                patch.object(server, "STATE_DB_PATH", os.path.join(self.tmpdir, db_name)):
            return server.RadioState()

    def test_apply_pause_only_touches_busy_pools(self):
        if server is None:
            self.skipTest("server module unavailable")
        st = self._new_state("db.json")
        st.pool_busy = {p["id"]: None for p in server.ACE_POOLS}
        fake_gen = _FakeGen()
        primary = server.ACE_POOLS[0]["id"]
        st.pool_busy[primary] = "t1"
        with patch.object(server, "STATE", st), patch.object(server, "GEN", fake_gen):
            server._apply_generation_pause(True)
            self.assertEqual(fake_gen.workers[primary].suspend_calls, 1)
            for p in server.ACE_POOLS[1:]:
                w = fake_gen.workers.get(p["id"])
                self.assertFalse(w and w.suspend_calls)
            server._apply_generation_pause(False)
            self.assertEqual(fake_gen.workers[primary].resume_calls, 1)

    def test_stop_requests_cancel_on_every_pool(self):
        if server is None:
            self.skipTest("server module unavailable")
        st = self._new_state("db2.json")
        fake_gen = _FakeGen()
        e0 = st.cancel_epoch()
        with patch.object(server, "STATE", st), patch.object(server, "GEN", fake_gen):
            server._stop_active_generations()
        self.assertEqual(st.cancel_epoch(), e0 + 1)
        for p in server.ACE_POOLS:
            self.assertEqual(fake_gen.workers[p["id"]].cancel_calls, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
