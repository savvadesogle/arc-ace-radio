#!/usr/bin/env python3
"""Offline tests for the dispatcher buffer accounting and GPU priority.

Buffer ("Треков вперёд") = ready/generating tracks AHEAD of playback.
ready[0] is now_playing and does not consume the reserve budget.

TURBO GPU priority:
- primary pool (pool-23765) always takes a needed track;
- secondary pool (pool-23766) helps ONLY on queue hunger: zero ready tracks
  ahead of playback, primary already occupied, buffer has a free slot.
A single needed next track (one ready ahead, buffer=2) never alternates GPUs.

Run from ace-radio/:
    python -m unittest tests.test_dispatcher_buffer -v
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


class TestBufferAhead(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server from {BASE_DIR}: {_IMPORT_ERROR!r}")
        if len(server.ACE_POOLS) < 2:
            self.skipTest("needs two configured ACE_POOLS")
        self.primary_id = server.ACE_POOLS[0]["id"]
        self.secondary_id = server.ACE_POOLS[1]["id"]
        self.tmpdir = tempfile.mkdtemp(prefix="ace-radio-buffer-test-")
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
        self.st.mode["turbo"] = True
        self.st.pool_busy = {self.primary_id: None, self.secondary_id: None}

    def _claim_primary(self):
        return self.st.try_claim_pool_start(self.primary_id)

    def _claim_secondary(self):
        return self.st.try_claim_pool_start(self.secondary_id)

    def _primary_busy_generating(self, gen_id="g"):
        self.st.generating_by_id = {gen_id: {"id": gen_id, "status": "generating"}}
        self.st.pool_busy[self.primary_id] = gen_id

    def test_playing_track_is_not_ahead_reserve(self):
        self.st.ready = [_track("playing")]
        self.assertEqual(self.st.ahead_plus_generating(), 0)
        self.st.ready.append(_track("next"))
        self.assertEqual(self.st.ahead_plus_generating(), 1)

    def test_one_needed_track_goes_to_primary_only(self):
        # ready=[playing, next], buffer=2: ahead=1 -> one slot, primary wins.
        self.st.ready = [_track("playing"), _track("next")]
        # Secondary must not take it even though it polls first while primary is free.
        self.assertFalse(self._claim_secondary())
        self.assertTrue(self._claim_primary())
        # Now in-flight=2/2: secondary has no slot (and primary is busy).
        self.assertFalse(self._claim_secondary())
        self.assertEqual(self.st._starting, 1)

    def test_empty_queue_both_gpus_fill_two_slots_in_priority_order(self):
        self.assertFalse(self._claim_secondary())  # primary is still free -> wait
        self.assertTrue(self._claim_primary())
        self.assertTrue(self._claim_secondary())   # hungry + primary busy, slot free
        self.assertEqual(self.st._starting, 2)
        self.assertEqual(self.st.pool_busy[self.primary_id], "__starting__")
        self.assertEqual(self.st.pool_busy[self.secondary_id], "__starting__")

    def test_hunger_with_primary_generating_allows_secondary(self):
        # ready=[playing] (ahead=0 = queue hungry), primary generating (1), slot left.
        self.st.ready = [_track("playing")]
        self._primary_busy_generating("g")
        self.assertEqual(self.st.ahead_plus_generating(), 1)
        self.assertTrue(self._claim_secondary())
        self.assertFalse(self._claim_primary())  # busy
        self.assertFalse(self._claim_secondary())  # now also busy
        self.assertEqual(self.st._starting, 1)

    def test_not_hungry_primary_busy_keeps_secondary_idle(self):
        # buffer=3, ready=[playing, next] -> ahead=1 (not hungry); primary busy;
        # one buffer slot is free (2/3) but secondary must stay idle for primary.
        self.st.mode["buffer"] = 3
        self.st.ready = [_track("playing"), _track("next")]
        self._primary_busy_generating("g")
        self.assertEqual(self.st.ahead_plus_generating(), 2)
        self.assertFalse(self._claim_secondary())
        self.assertFalse(self._claim_primary())  # busy
        self.assertEqual(self.st._starting, 0)

    def test_turbo_off_never_lets_secondary_claim(self):
        self.st.ready = [_track("playing")]
        self._primary_busy_generating("g")
        self.st.mode["turbo"] = False
        self.assertFalse(self._claim_secondary())

    def test_two_tracks_ahead_satisfy_buffer(self):
        self.st.ready = [_track("playing"), _track("ahead1"), _track("ahead2")]
        self.assertEqual(self.st.ahead_plus_generating(), 2)
        self.assertFalse(self._claim_primary())
        self.assertFalse(self._claim_secondary())
        self.assertEqual(self.st._starting, 0)

    def test_buffer_one_still_caps_at_one_ahead(self):
        self.st.mode["buffer"] = 1
        self.st.ready = [_track("playing")]
        self.assertTrue(self._claim_primary())
        self.assertFalse(self._claim_secondary())


if __name__ == "__main__":
    unittest.main(verbosity=2)
