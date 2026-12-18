#!/usr/bin/env python3
"""Offline contract tests for the server settings/presets surface.

Covers (stdlib unittest only, no network, no GPU, no running server):
  presets    - 28 frozen genres, 7 goals, 4 langs; goal pools only reference
               known genres.
  sampler    - normalize_sampler: lowercase + allowlist, junk -> "ab3";
               SAMPLER_DEFAULT_STEPS covers the same allowlist (canonical
               steps per sampler used by RadioState.update_mode).
  settings   - _valid_settings: steps are canonical per sampler
               (SAMPLER_DEFAULT_STEPS); duration/redo/score_batch/cfg_scale/
               crossfade_sec/sampler/seed validation rules.
  diversity  - _valid_diversity: enabled/strict booleans, cooldown clamped 0..4.

Run from ace-radio/:
    python -m unittest tests.test_server_contract -v
"""

import os
import sys
import unittest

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


FROZEN_GENRES = [
    "pop", "rock", "hiphop", "synthwave", "lofi", "house", "dnb", "jazz",
    "indiefolk", "ambient", "orchestral", "metal", "punk", "indiealt", "rnb",
    "funkdisco", "reggae", "blues", "country", "chanson", "authorsong",
    "children", "techno", "trance", "dubstep", "classical", "latin", "piano",
]
FROZEN_GOALS = ["mix", "workout", "focus", "chill", "drive", "party", "sleep"]
FROZEN_LANGS = ["all", "ru", "en", "instrumental"]
SAMPLERS = {"ab3", "midpoint", "euler16", "euler", "euler50"}


class _ServerCase(unittest.TestCase):
    def setUp(self):
        if server is None or P is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")


class TestPresetsFrozen(_ServerCase):
    def test_genre_ids_match_frozen_28(self):
        ids = [g["id"] for g in P.GENRES]
        self.assertEqual(ids, FROZEN_GENRES)
        self.assertEqual(len(ids), 28)
        self.assertEqual(len(set(ids)), 28, "duplicate genre ids")

    def test_every_genre_has_labels_and_caption_tags(self):
        for g in P.GENRES:
            with self.subTest(genre=g.get("id")):
                self.assertTrue(str(g["label"]).strip())
                self.assertTrue(str(g["label_en"]).strip())
                self.assertTrue(str(g.get("caption_tags") or "").strip())

    def test_goals_and_langs_frozen(self):
        self.assertEqual([g["id"] for g in P.GOALS], FROZEN_GOALS)
        self.assertEqual([l["id"] for l in P.LANGS], FROZEN_LANGS)

    def test_goal_pools_only_reference_known_genres(self):
        known = set(FROZEN_GENRES)
        for goal in P.GOALS:
            with self.subTest(goal=goal["id"]):
                pool = goal.get("pool") or []
                self.assertTrue(pool, "empty goal pool")
                unknown = [g for g in pool if g not in known]
                self.assertEqual(unknown, [], f"unknown genre ids in {goal['id']}")

    def test_default_mode_uses_valid_ids(self):
        self.assertIn(P.DEFAULT_MODE["goal"], P.GOAL_BY_ID)
        self.assertIn(P.DEFAULT_MODE["lang"], FROZEN_LANGS)
        self.assertIsNone(P.DEFAULT_MODE["genre_id"])
        self.assertEqual(P.DEFAULT_MODE["settings"]["duration"], 180)


class TestNormalizeSampler(_ServerCase):
    def test_allowlist_samplers_are_lowercased(self):
        for s in SAMPLERS:
            with self.subTest(sampler=s):
                self.assertEqual(server.normalize_sampler(s), s)
                self.assertEqual(server.normalize_sampler(s.upper()), s)
                self.assertEqual(server.normalize_sampler(f"  {s.title()} "), s)

    def test_junk_falls_back_to_ab3(self):
        for bad in (None, "", "   ", "ddim", "ab", "AB3x", 3, [], {},
                    "euler99", "heun"):
            with self.subTest(sampler=bad):
                self.assertEqual(server.normalize_sampler(bad), "ab3")

    def test_sampler_default_steps_covers_the_allowlist(self):
        self.assertEqual(set(server.SAMPLER_DEFAULT_STEPS), SAMPLERS)
        for s, steps in server.SAMPLER_DEFAULT_STEPS.items():
            with self.subTest(sampler=s):
                self.assertIsInstance(steps, int)
                self.assertTrue(1 <= steps <= 100)


class TestValidSettings(_ServerCase):
    def setUp(self):
        super().setUp()
        self.base = dict(P.DEFAULT_SETTINGS)

    def v(self, settings, base=None):
        return server._valid_settings(settings, dict(base or self.base))

    # -- sampler ------------------------------------------------------------
    def test_sampler_lowercased_and_allowlisted(self):
        self.assertEqual(self.v({"sampler": "AB3"})["sampler"], "ab3")
        self.assertEqual(self.v({"sampler": "Euler50"})["sampler"], "euler50")
        self.assertEqual(self.v({"sampler": "nope"})["sampler"], "ab3")
        # Unknown sampler is normalized, never raises, never kept verbatim.
        for bad in ("Midpoint2", "EULER", "ddim", 42):
            with self.subTest(sampler=bad):
                out = self.v({"sampler": bad})["sampler"]
                self.assertIn(out, SAMPLERS)
        self.assertEqual(self.v({"sampler": None})["sampler"],
                         self.base["sampler"])

    # -- steps --------------------------------------------------------------
    def test_steps_are_canonical_per_sampler(self):
        # steps is always derived from the sampler (never taken verbatim):
        # ab3=15, midpoint/euler16/euler=16, euler50=50.
        for sampler, want in (("ab3", 15), ("midpoint", 16), ("euler16", 16),
                              ("euler", 16), ("euler50", 50)):
            with self.subTest(sampler=sampler):
                self.assertEqual(self.v({"sampler": sampler})["steps"], want)
                self.assertEqual(
                    self.v({"sampler": sampler, "steps": 20})["steps"], want)
        # Explicit steps values (valid or junk) cannot break the pairing.
        self.assertEqual(self.v({"sampler": "ab3", "steps": 20})["steps"], 15)
        self.assertEqual(self.v({"sampler": "euler50", "steps": 1})["steps"], 50)
        for bad in (0, -1, 101, "15", True, 15.5, None):
            with self.subTest(steps=bad):
                self.assertEqual(self.v({"steps": bad})["steps"],
                                 self.base["steps"])

    # -- redo / score_batch -------------------------------------------------
    def test_redo_only_12_16_32(self):
        for ok in (12, 16, 32):
            with self.subTest(redo=ok):
                self.assertEqual(self.v({"redo": ok})["redo"], ok)
        for bad in (8, 15, 24, 64, 0, -16, "16", True, 16.5):
            with self.subTest(redo=bad):
                self.assertEqual(self.v({"redo": bad})["redo"],
                                 self.base["redo"])

    def test_score_batch_only_4_8(self):
        for ok in (4, 8):
            with self.subTest(score_batch=ok):
                self.assertEqual(self.v({"score_batch": ok})["score_batch"], ok)
        for bad in (1, 2, 6, 16, 0, "8", True, 4.5):
            with self.subTest(score_batch=bad):
                self.assertEqual(self.v({"score_batch": bad})["score_batch"],
                                 self.base["score_batch"])

    # -- seed / cfg_scale ---------------------------------------------------
    def test_seed_minus_one_or_non_negative(self):
        self.assertEqual(self.v({"seed": -1})["seed"], -1)
        self.assertEqual(self.v({"seed": 0})["seed"], 0)
        self.assertEqual(self.v({"seed": 2 ** 31 - 1})["seed"], 2 ** 31 - 1)
        for bad in (-2, 2 ** 31, "1", True, 1.5):
            with self.subTest(seed=bad):
                self.assertEqual(self.v({"seed": bad})["seed"],
                                 self.base["seed"])

    def test_cfg_scale_0_to_5_as_float(self):
        out = self.v({"cfg_scale": 2})["cfg_scale"]
        self.assertIsInstance(out, float)
        self.assertEqual(out, 2.0)
        self.assertEqual(self.v({"cfg_scale": 0})["cfg_scale"], 0.0)
        self.assertEqual(self.v({"cfg_scale": 5})["cfg_scale"], 5.0)
        # Out-of-range values keep the base value (no clamping for cfg_scale).
        self.assertEqual(self.v({"cfg_scale": 5.5})["cfg_scale"],
                         self.base["cfg_scale"])
        self.assertEqual(self.v({"cfg_scale": -1})["cfg_scale"],
                         self.base["cfg_scale"])
        for bad in ("1.0", True, None, [1]):
            with self.subTest(cfg_scale=bad):
                self.assertEqual(self.v({"cfg_scale": bad})["cfg_scale"],
                                 self.base["cfg_scale"])

    # -- duration -----------------------------------------------------------
    def test_duration_clamped_180_300(self):
        self.assertEqual(self.v({"duration": 60})["duration"], 180)
        self.assertEqual(self.v({"duration": 120})["duration"], 180)
        self.assertEqual(self.v({"duration": 180})["duration"], 180)
        self.assertEqual(self.v({"duration": 300})["duration"], 300)
        self.assertEqual(self.v({"duration": 540})["duration"], 300)
        self.assertEqual(self.v({"duration": 720})["duration"], 300)
        # junk keeps base
        self.assertEqual(self.v({"duration": "3min"})["duration"],
                         self.base["duration"])

    # -- crossfade ----------------------------------------------------------
    def test_crossfade_int_and_float_in_0_12(self):
        self.assertEqual(self.v({"crossfade_sec": 0})["crossfade_sec"], 0)
        self.assertEqual(self.v({"crossfade_sec": 6})["crossfade_sec"], 6)
        self.assertEqual(self.v({"crossfade_sec": 12})["crossfade_sec"], 12)
        self.assertEqual(self.v({"crossfade_sec": 3.5})["crossfade_sec"], 3.5)
        self.assertEqual(self.v({"crossfade_sec": 4.0})["crossfade_sec"], 4)

    def test_crossfade_is_clamped_at_bounds(self):
        self.assertEqual(self.v({"crossfade_sec": -3})["crossfade_sec"], 0)
        self.assertEqual(self.v({"crossfade_sec": 99})["crossfade_sec"], 12)
        self.assertEqual(self.v({"crossfade_sec": float("inf")})["crossfade_sec"], 12)
        self.assertEqual(self.v({"crossfade_sec": float("-inf")})["crossfade_sec"], 0)

    def test_crossfade_garbage_falls_back_to_6(self):
        for bad in ("5", True, False, [], {}, float("nan")):
            with self.subTest(crossfade=bad):
                self.assertEqual(self.v({"crossfade_sec": bad})["crossfade_sec"], 6)

    # -- overall shape ------------------------------------------------------
    def test_valid_settings_is_a_new_dict_and_keeps_base_keys(self):
        base = dict(P.DEFAULT_SETTINGS)
        out = self.v({"steps": 20}, base=base)
        self.assertIsNot(out, base)
        for key in ("seed", "sampler", "steps", "redo", "score_batch",
                    "cfg_scale", "duration", "crossfade_sec"):
            self.assertIn(key, out)
        # Base argument itself is not mutated.
        self.assertEqual(base["steps"], P.DEFAULT_SETTINGS["steps"])

    def test_all_junk_settings_yield_the_base(self):
        out = self.v({"seed": "x", "steps": "x", "duration": "x",
                      "redo": "x", "score_batch": "x", "cfg_scale": "x",
                      "sampler": "x", "crossfade_sec": "x"})
        self.assertEqual(out["seed"], self.base["seed"])
        self.assertEqual(out["steps"], self.base["steps"])
        self.assertEqual(out["duration"], self.base["duration"])
        self.assertEqual(out["redo"], self.base["redo"])
        self.assertEqual(out["score_batch"], self.base["score_batch"])
        self.assertEqual(out["cfg_scale"], self.base["cfg_scale"])
        self.assertEqual(out["sampler"], self.base["sampler"])
        self.assertEqual(out["crossfade_sec"], 6)

    def test_unknown_fields_are_ignored(self):
        out = self.v({"nonsense": 1, "tracks_dir": "E:\\x", "steps": 20})
        self.assertNotIn("nonsense", out)
        self.assertNotIn("tracks_dir", out)
        # steps is a known field, canonicalized from the sampler (base=ab3).
        self.assertEqual(out["steps"],
                         server.SAMPLER_DEFAULT_STEPS[self.base["sampler"]])


class TestValidDiversity(_ServerCase):
    def test_defaults_when_absent_or_garbage(self):
        for raw in (None, {}, "x", 5, []):
            with self.subTest(raw=raw):
                out = server._valid_diversity(raw)
                self.assertEqual(out, {"enabled": True, "cooldown": 2,
                                       "strict": True})

    def test_booleans_accepted_others_ignored(self):
        out = server._valid_diversity({"enabled": False, "strict": False})
        self.assertFalse(out["enabled"])
        self.assertFalse(out["strict"])
        out = server._valid_diversity({"enabled": "no", "strict": 0})
        self.assertTrue(out["enabled"], "non-bool enabled must be ignored")
        self.assertTrue(out["strict"], "non-bool strict must be ignored")

    def test_cooldown_clamped_0_to_4(self):
        for val, want in ((0, 0), (1, 1), (2, 2), (3, 3), (4, 4),
                          (9, 4), (-3, 0)):
            with self.subTest(cooldown=val):
                self.assertEqual(server._valid_diversity({"cooldown": val})["cooldown"],
                                 want)

    def test_cooldown_integral_float_accepted_bool_and_fraction_ignored(self):
        self.assertEqual(
            server._valid_diversity({"cooldown": 2.0})["cooldown"], 2)
        self.assertEqual(
            server._valid_diversity({"cooldown": 2.5})["cooldown"], 2)
        self.assertEqual(
            server._valid_diversity({"cooldown": True})["cooldown"], 2)

    def test_base_is_used_and_not_mutated(self):
        base = {"enabled": False, "cooldown": 1, "strict": False}
        snapshot = dict(base)
        out = server._valid_diversity({"cooldown": 3}, base=base)
        self.assertEqual(out, {"enabled": False, "cooldown": 3, "strict": False})
        self.assertEqual(base, snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
