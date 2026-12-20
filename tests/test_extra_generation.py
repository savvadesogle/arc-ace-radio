#!/usr/bin/env python3
"""Offline tests for manual «Сгенерировать» extra generation slots.

POST /api/radio/generate requests one extra track beyond the `buffer` target:
RadioState.request_extra_generation() bumps a pending counter and
try_claim_pool_start() lets a worker claim a slot while in_flight >= buffer,
consuming one pending request per extra track. Free buffer slots never spend
the manual requests.

Run from ace-radio/:
    python -m unittest tests.test_extra_generation -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

_IMPORT_ERROR = None
try:
    import server
except Exception as exc:  # pragma: no cover - import failure path
    server = None
    _IMPORT_ERROR = exc


def _track(tid):
    return {"id": tid, "status": "ready", "title": tid}


class TestExtraGeneration(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server from {BASE_DIR}: {_IMPORT_ERROR!r}")
        if len(server.ACE_POOLS) < 1:
            self.skipTest("needs a configured ACE_POOL")
        self.primary_id = server.ACE_POOLS[0]["id"]
        self.tmpdir = tempfile.mkdtemp(prefix="ace-radio-extra-gen-test-")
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
        self.st.pool_busy = {self.primary_id: None}
        # Полная очередь: ready[0] играет, ahead = 2 == buffer.
        self.st.ready = [_track("playing"), _track("a1"), _track("a2")]

    def test_full_buffer_blocks_claim_without_request(self):
        self.assertEqual(self.st.pending_extra_generations(), 0)
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))
        self.assertEqual(self.st._starting, 0)

    def test_manual_generate_grants_one_track_beyond_full_buffer(self):
        self.assertEqual(self.st.request_extra_generation(), 1)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.assertEqual(self.st.pending_extra_generations(), 0)
        self.release(self.primary_id)
        # Запроса больше нет: следующий слот сверх buffer не выдаётся.
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))

    def test_two_requests_allow_two_extra_tracks_then_stop(self):
        self.assertEqual(self.st.request_extra_generation(2), 2)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.release(self.primary_id)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.release(self.primary_id)
        self.assertEqual(self.st.pending_extra_generations(), 0)
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))

    def test_extra_request_not_spent_on_free_buffer_slot(self):
        self.st.mode["buffer"] = 3
        self.st.ready = [_track("playing")]  # ahead = 0 -> есть буферные слоты
        self.assertEqual(self.st.request_extra_generation(), 1)
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        # Слот был буферный, ручной запрос остался ждать полной очереди.
        self.assertEqual(self.st.pending_extra_generations(), 1)
        self.publish("a1")
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.assertEqual(self.st.pending_extra_generations(), 1)
        self.publish("a2")
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.assertEqual(self.st.pending_extra_generations(), 1)
        self.publish("a3")  # ahead = 3 == buffer: буфер заполнен
        # Следующий слот уже сверх buffer -> расходуется ручной запрос.
        self.assertTrue(self.st.try_claim_pool_start(self.primary_id))
        self.assertEqual(self.st.pending_extra_generations(), 0)
        self.release(self.primary_id)
        self.assertFalse(self.st.try_claim_pool_start(self.primary_id))

    def test_extra_counter_is_capped(self):
        self.assertEqual(self.st.request_extra_generation(99), server.EXTRA_GEN_LIMIT)
        self.assertEqual(self.st.request_extra_generation(1), server.EXTRA_GEN_LIMIT)

    def test_bad_count_defaults_to_one(self):
        self.assertEqual(self.st.request_extra_generation(0), 1)
        self.assertEqual(self.st.request_extra_generation("nope"), 2)

    def test_extra_does_not_change_ahead_accounting(self):
        before = self.st.ahead_plus_generating()
        self.st.request_extra_generation()
        self.assertEqual(self.st.ahead_plus_generating(), before)

    def release(self, pool_id):
        """Снять эмуляцию занятого слота, не доводя до публикации трека."""
        self.st.release_pool_start(pool_id)
        with self.st.lock:
            if self.st.pool_busy.get(pool_id) == "__starting__":
                self.st._starting = max(0, self.st._starting - 1)
                self.st.pool_busy[pool_id] = None

    def publish(self, tid):
        """Трек готов: слот освобождён, очередь ahead выросла на один трек."""
        self.release(self.primary_id)
        self.st.ready.append(_track(tid))


if __name__ == "__main__":
    unittest.main(verbosity=2)
