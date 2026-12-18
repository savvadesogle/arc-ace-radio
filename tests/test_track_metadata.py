#!/usr/bin/env python3
"""Offline tests for track metadata persistence (server.py, no server/GPU/network).

Covers the TRACK METADATA block:
  _write_track_sidecar / _read_track_sidecar - atomic <tracks_dir>/<id>.json
      roundtrip, corrupt/missing -> None
  _orphan_histories_from_dir - a sidecar restores the FULL record (title,
      caption, generation recipe, status); audio+metadata / metadata-only
      (audio_missing=True) / failed sidecars; an audio file without a sidecar
      still yields the synthetic id-stub record
  _restore_from_db - history records are normalized against the disk
      (audio_url=None + audio_missing=True when the file is gone), missing
      `generation` comes back from the sidecar, and every restored record
      gets its sidecar backfilled

Run from ace-radio/:
    python -m unittest tests.test_track_metadata -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

_IMPORT_ERROR = None
try:
    import presets as P
    import server
except Exception as exc:  # pragma: no cover - import failure path
    P = None
    server = None
    _IMPORT_ERROR = exc


def make_wav(path, seconds=1.0, rate=8000):
    frames = int(rate * seconds)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00" * frames * 2)
    return path


def sample_record(tid="aaaaaaaaaaaa", status="ready"):
    return {
        "id": tid,
        "title": "Glass Desk Lamp",
        "genre_id": "ambient",
        "genre_label": "Эмбиент",
        "goal": "focus",
        "lang": "instrumental",
        "vocal_gender": None,
        "bpm": 63,
        "duration_sec": 412.0,
        "requested_duration_sec": 411,
        "caption": "ambient pads, felt piano",
        "lyrics": "",
        "audio_url": f"/audio/{tid}.opus",
        "status": status,
        "created_at": "2026-12-18T02:00:00",
        "started_at": "2026-12-18T02:04:22",
        "played_at": "2026-12-18T02:12:00" if status == "played" else None,
        "ace_id": "838032ab41064334a4dc39a7fffbd34d",
        "error": None,
        "source": "neuraldeep",
        "pool_id": "pool-23765",
        "pool_port": 23765,
        "target_energy": 2,
        "pick_seq": 41,
        "seed": 123456,
        "finished_at": "2026-12-18T02:08:52",
        "generation": {
            "options": {"caption": "ambient pads, felt piano", "seed": -1, "sampler": "ab3",
                        "steps": 15, "redo": 16, "score_batch": 4, "cfg_scale": 1.0,
                        "duration": 411, "fixed_window": True, "music": True},
            "idea": {"source": "neuraldeep", "model": "qwen4-35b-a3b-noreason",
                     "duration_sec": 411, "bpm_hint": 63, "recent_titles": ["Cold Street"]},
            "pick": {"genre_id": "ambient", "lang": "instrumental", "pick_seq": 41},
            "mode": {"goal": "focus", "settings": {"seed": -1}},
            "result": {"ace_id": "838032ab", "samples": 19776000, "music_tokens": 2048},
            "audio": {"file": f"{tid}.opus", "ext": ".opus", "format": "opus",
                      "opus_bitrate_kbps": 256, "bytes": 13800000},
        },
    }


class _Case(unittest.TestCase):
    def setUp(self):
        if server is None or P is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")
        self.tmpdir = tempfile.mkdtemp(prefix="ace-radio-meta-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.tracks_dir = os.path.join(self.tmpdir, "tracks")
        os.makedirs(self.tracks_dir)
        patcher = patch.object(server, "get_tracks_dir", lambda: self.tracks_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        prev_patcher = patch.object(server, "get_prev_tracks_dir", lambda: None)
        prev_patcher.start()
        self.addCleanup(prev_patcher.stop)

    def tpath(self, *parts):
        return os.path.join(self.tmpdir, *parts)


class TestSidecarRoundtrip(_Case):
    def test_write_then_read_returns_record_with_schema(self):
        rec = sample_record()
        self.assertTrue(server._write_track_sidecar(rec))
        path = os.path.join(self.tracks_dir, "aaaaaaaaaaaa.json")
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(path + ".tmp"))
        back = server._read_track_sidecar("aaaaaaaaaaaa")
        self.assertEqual(back["id"], "aaaaaaaaaaaa")
        self.assertEqual(back["title"], "Glass Desk Lamp")
        self.assertEqual(back["generation"]["options"]["steps"], 15)
        self.assertEqual(back["generation"]["result"]["music_tokens"], 2048)
        self.assertEqual(back["meta_schema"], server.TRACK_META_SCHEMA)
        self.assertIn("meta_saved_at", back)

    def test_missing_and_corrupt_sidecars_give_none(self):
        self.assertIsNone(server._read_track_sidecar("bbbbbbbbbbbb"))
        with open(os.path.join(self.tracks_dir, "cccccccccccc.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(server._read_track_sidecar("cccccccccccc"))
        # a json file without an id is not a sidecar
        with open(os.path.join(self.tracks_dir, "dddddddddddd.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "no id"}, f)
        self.assertIsNone(server._read_track_sidecar("dddddddddddd"))

    def test_record_without_id_is_not_written(self):
        self.assertFalse(server._write_track_sidecar({"title": "no id"}))


class TestOrphanRecoveryWithSidecars(_Case):
    def test_sidecar_plus_audio_restores_full_record(self):
        rec = sample_record("aaaaaaaaaaaa", status="ready")
        server._write_track_sidecar(rec)
        with open(os.path.join(self.tracks_dir, "aaaaaaaaaaaa.opus"), "wb") as f:
            f.write(b"OggS-fake-audio")
        recs = server._orphan_histories_from_dir(self.tracks_dir, set())
        self.assertEqual(len(recs), 1)
        got = recs[0]
        self.assertEqual(got["id"], "aaaaaaaaaaaa")
        self.assertEqual(got["title"], "Glass Desk Lamp")
        self.assertEqual(got["caption"], "ambient pads, felt piano")
        self.assertEqual(got["status"], "played")
        self.assertEqual(got["audio_url"], "/audio/aaaaaaaaaaaa.opus")
        self.assertNotIn("audio_missing", got)
        self.assertEqual(got["generation"]["pick"]["pick_seq"], 41)
        self.assertEqual(got["generation"]["audio"]["opus_bitrate_kbps"], 256)
        self.assertNotIn("meta_schema", got)
        self.assertNotIn("meta_saved_at", got)

    def test_sidecar_without_audio_is_marked_audio_missing(self):
        rec = sample_record("bbbbbbbbbbbb", status="played")
        server._write_track_sidecar(rec)
        recs = server._orphan_histories_from_dir(self.tracks_dir, set())
        self.assertEqual([r["id"] for r in recs], ["bbbbbbbbbbbb"])
        got = recs[0]
        self.assertIsNone(got["audio_url"])
        self.assertTrue(got["audio_missing"])
        self.assertEqual(got["status"], "played")
        self.assertEqual(got["seed"], 123456)

    def test_failed_sidecar_stays_failed_without_audio_missing(self):
        rec = sample_record("cccccccccccc", status="failed")
        rec["error"] = "AceMusic session create failed HTTP 503"
        rec["audio_url"] = None
        server._write_track_sidecar(rec)
        recs = server._orphan_histories_from_dir(self.tracks_dir, set())
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["status"], "failed")
        self.assertIsNone(recs[0]["audio_url"])
        self.assertFalse(recs[0].get("audio_missing"))
        self.assertEqual(recs[0]["error"], "AceMusic session create failed HTTP 503")

    def test_audio_without_sidecar_keeps_id_stub(self):
        make_wav(os.path.join(self.tracks_dir, "dddddddddddd.wav"))
        recs = server._orphan_histories_from_dir(self.tracks_dir, set())
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["title"], "Трек dddddddddddd")
        self.assertEqual(recs[0]["source"], "orphan-wav")
        self.assertEqual(recs[0]["audio_url"], "/audio/dddddddddddd.wav")

    def test_known_ids_exclude_sidecars_too(self):
        server._write_track_sidecar(sample_record("eeeeeeeeeeee"))
        self.assertEqual(server._orphan_histories_from_dir(self.tracks_dir, {"eeeeeeeeeeee"}), [])


class TestRestoreNormalizationAndBackfill(_Case):
    """RadioState restore: history vs disk, sidecar enrichment, sidecar backfill."""

    def setUp(self):
        super().setUp()
        self.db_path = self.tpath("state_db.json")
        saved = server.STATE_DB_PATH
        server.STATE_DB_PATH = self.db_path
        self.addCleanup(setattr, server, "STATE_DB_PATH", saved)

    def build_state(self, db):
        with patch.object(server, "_PERSISTED_DB", db):
            return server.RadioState()

    def test_history_without_audio_is_marked_missing_and_with_audio_gets_url(self):
        with open(os.path.join(self.tracks_dir, "111111111111.opus"), "wb") as f:
            f.write(b"OggS-fake")
        db = {"history": [
            {"id": "111111111111", "title": "Present", "status": "played",
             "audio_url": "/audio/111111111111.wav", "pick_seq": 1},
            {"id": "222222222222", "title": "Pruned", "status": "played",
             "audio_url": "/audio/222222222222.opus", "pick_seq": 2},
        ]}
        st = self.build_state(db)
        by_id = {t["id"]: t for t in st.history}
        present = by_id["111111111111"]
        self.assertEqual(present["audio_url"], "/audio/111111111111.opus")
        self.assertNotIn("audio_missing", present)
        pruned = by_id["222222222222"]
        self.assertIsNone(pruned["audio_url"])
        self.assertTrue(pruned["audio_missing"])
        self.assertEqual(pruned["status"], "played")

    def test_missing_generation_is_restored_from_sidecar(self):
        rec = sample_record("333333333333", status="played")
        server._write_track_sidecar(rec)
        db = {"history": [{"id": "333333333333", "title": "Трек 333333333333",
                           "status": "played", "audio_url": None, "pick_seq": 3}]}
        st = self.build_state(db)
        got = next(t for t in st.history if t["id"] == "333333333333")
        self.assertEqual(got["title"], "Glass Desk Lamp")
        self.assertEqual(got["seed"], 123456)
        self.assertEqual(got["generation"]["options"]["redo"], 16)
        self.assertEqual(got["generation"]["idea"]["model"], "qwen4-35b-a3b-noreason")
        self.assertTrue(got["audio_missing"])

    def test_backfill_writes_sidecar_for_every_restored_record(self):
        with open(os.path.join(self.tracks_dir, "444444444444.opus"), "wb") as f:
            f.write(b"OggS-fake")
        db = {"ready": [{"id": "444444444444", "title": "Ready one", "status": "ready",
                         "audio_url": "/audio/444444444444.opus", "pick_seq": 5}],
              "history": [{"id": "555555555555", "title": "Played one", "status": "played",
                           "audio_url": None, "pick_seq": 4}]}
        st = self.build_state(db)
        ready_side = server._read_track_sidecar("444444444444")
        hist_side = server._read_track_sidecar("555555555555")
        self.assertIsNotNone(ready_side, "ready record must get a sidecar at restore")
        self.assertEqual(ready_side["title"], "Ready one")
        self.assertIsNotNone(hist_side, "history record must get a sidecar at restore")
        self.assertEqual(hist_side["title"], "Played one")
        self.assertEqual([t["id"] for t in st.ready], ["444444444444"])

    def test_sidecar_beyond_history_cap_comes_back_with_full_metadata(self):
        # A track pruned from state_db (history is capped by HISTORY_KEEP) but
        # still present on disk via its sidecar must be restored with metadata.
        rec = sample_record("666666666666", status="played")
        server._write_track_sidecar(rec)
        st = self.build_state({"history": []})
        got = next((t for t in st.history if t["id"] == "666666666666"), None)
        self.assertIsNotNone(got, "sidecar-only track must be recovered")
        self.assertEqual(got["title"], "Glass Desk Lamp")
        self.assertEqual(got["generation"]["audio"]["format"], "opus")


if __name__ == "__main__":
    unittest.main()
