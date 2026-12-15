#!/usr/bin/env python3
"""Diversity/sequencing invariants for server.next_pick (PLAYBOOK.md).

Stdlib unittest only. Imports server/presets from ace-radio/ (parent of
tests/). Uses a fake state/mode; never touches a running AceMusic server.

Contract per sequencing/PLAYBOOK.md:
  enabled=true  -> no same genre twice in a row (except pinned genre_id)
  cooldown      -> genre repeats at distance 2 are suppressed (x0.15)
  sleep + all   -> instrumental only
  focus + all   -> predominantly instrumental (~70% mixer weight)
  seed/goal change -> must not crash, picks stay valid

If server.next_pick is not implemented yet, every test fails cleanly via
self.fail("BLOCKED: ...") instead of raising a traceback.
Run:  python tests/test_sequencing.py   (from ace-radio/)
"""

import inspect
import os
import random
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

_IMPORT_ERROR = None
try:
    import presets
    import server
except Exception as exc:  # pragma: no cover - import failure path
    presets = None
    server = None
    _IMPORT_ERROR = exc


class FakeState:
    """Minimal sequencing state next_pick needs (see RadioState fields)."""

    def __init__(self, seed=42):
        self.rng = random.Random(seed)
        self.seq_history = []       # [{genre, lang, gender, energy, bpm, ...}]
        self.arc_pos = 0
        self.last_vocal_gender = None
        self.sleep_prev_bpm = None
        self.mode = None            # for the 1-arg next_pick(state) variant


def make_mode(goal="mix", lang="all", genre_id=None, cooldown=2,
              strict=True, enabled=True):
    return {
        "goal": goal,
        "lang": lang,
        "genre_id": genre_id,
        "settings": {"diversity": {"enabled": enabled,
                                   "cooldown": cooldown,
                                   "strict": strict}},
    }


class TestSequencing(unittest.TestCase):

    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")
        if not hasattr(server, "next_pick") or not callable(server.next_pick):
            self.fail("BLOCKED: server.next_pick is not implemented yet "
                      "(sequencing/PLAYBOOK.md contract); diversity "
                      "invariants cannot be verified")

    # -- helpers ------------------------------------------------------------
    def call_next_pick(self, state, mode):
        state.mode = mode
        try:
            n_params = len(inspect.signature(server.next_pick).parameters)
        except (TypeError, ValueError):
            n_params = 2
        if n_params >= 2:
            return server.next_pick(state, mode)
        return server.next_pick(state)

    @staticmethod
    def field(pick, name, alt=None):
        if isinstance(pick, dict):
            if name in pick:
                return pick[name]
            return pick.get(alt) if alt else None
        val = getattr(pick, name, None)
        if val is None and alt:
            val = getattr(pick, alt, None)
        return val

    def assert_valid_pick(self, pick):
        genre = self.field(pick, "genre_id", "genre")
        lang = self.field(pick, "lang")
        self.assertIn(genre, presets.GENRE_BY_ID, f"bad genre {genre!r}")
        self.assertIn(lang, ("ru", "en", "instrumental"), f"bad lang {lang!r}")
        if lang == "instrumental":
            self.assertIsNone(self.field(pick, "vocal_gender", "gender"),
                              "instrumental must have no vocal gender")
        bpm = self.field(pick, "bpm")
        if bpm is not None and hasattr(server, "GENRE_BPM") \
                and genre in server.GENRE_BPM:
            lo, hi = server.GENRE_BPM[genre]
            self.assertTrue(lo <= int(bpm) <= hi,
                            f"bpm {bpm} outside {genre} range {lo}-{hi}")
        return genre, lang

    def run_picks(self, state, mode, n):
        out = []
        for _ in range(n):
            pick = self.call_next_pick(state, mode)
            self.assert_valid_pick(pick)
            out.append(pick)
        return out

    # -- invariants ----------------------------------------------------------
    def test_no_adjacent_repeat_when_enabled(self):
        # strict=True (default): hard ban on immediate repeat for every goal,
        # focus included. Without pin, two same genres in a row must not occur.
        for goal in ("mix", "workout", "party", "drive", "chill", "sleep",
                     "focus"):
            with self.subTest(goal=goal):
                state = FakeState(seed=42)
                mode = make_mode(goal=goal, strict=True)
                genres = [self.field(p, "genre_id", "genre")
                          for p in self.run_picks(state, mode, 40)]
                for i in range(1, len(genres)):
                    self.assertNotEqual(
                        genres[i], genres[i - 1],
                        f"{goal}: genre {genres[i]!r} repeated at picks "
                        f"{i} and {i + 1}")

    def test_focus_not_strict_no_triple_repeat(self):
        # PLAYBOOK §1.1 focus exception: one repeat allowed (strict=False),
        # third in a row banned.
        state = FakeState(seed=3)
        mode = make_mode(goal="focus", strict=False)
        genres = [self.field(p, "genre_id", "genre")
                  for p in self.run_picks(state, mode, 60)]
        for i in range(2, len(genres)):
            self.assertFalse(genres[i] == genres[i - 1] == genres[i - 2],
                             f"focus: genre {genres[i]!r} three times in a row")

    def test_pinned_genre_repeat_allowed(self):
        # Pinned genre_id bypasses pool/bans/cooldown (PLAYBOOK §4.5).
        state = FakeState(seed=11)
        mode = make_mode(goal="party", genre_id="rock")
        genres = [self.field(p, "genre_id", "genre")
                  for p in self.run_picks(state, mode, 10)]
        self.assertEqual(genres, ["rock"] * 10)

    def test_cooldown_reduces_repeats_at_distance_2(self):
        # cooldown=2 suppresses genre[-2] (x0.15) vs cooldown=0 (no shaping).
        # Immediate repeats are banned either way; measure distance-2 repeats.
        def distance2_repeats(cooldown, n=800):
            state = FakeState(seed=7)
            mode = make_mode(goal="mix", cooldown=cooldown)
            genres = [self.field(p, "genre_id", "genre")
                      for p in self.run_picks(state, mode, n)]
            return sum(1 for i in range(2, n) if genres[i] == genres[i - 2])

        with_cd = distance2_repeats(cooldown=2)
        without_cd = distance2_repeats(cooldown=0)
        self.assertGreater(without_cd, 0,
                           "baseline (cooldown=0) produced no distance-2 "
                           "repeats; comparison would be vacuous")
        self.assertLess(with_cd, without_cd,
                        f"cooldown did not reduce distance-2 repeats: "
                        f"cd=2 -> {with_cd}, cd=0 -> {without_cd}")
        self.assertLessEqual(
            with_cd, 0.6 * without_cd,
            f"cooldown effect too weak: cd=2 -> {with_cd}, "
            f"cd=0 -> {without_cd} (expected <=60%)")

    def test_sleep_gives_instrumental(self):
        state = FakeState(seed=7)
        mode = make_mode(goal="sleep", lang="all")
        picks = self.run_picks(state, mode, 30)
        for p in picks:
            self.assertEqual(self.field(p, "lang"), "instrumental",
                             "sleep + lang=all must be instrumental only")

    def test_focus_predominantly_instrumental(self):
        # LANG_MIX focus = 70% instrumental; 200 picks, binomial-safe bound.
        state = FakeState(seed=3)
        mode = make_mode(goal="focus", lang="all")
        picks = self.run_picks(state, mode, 200)
        instr = sum(1 for p in picks if self.field(p, "lang") == "instrumental")
        frac = instr / len(picks)
        self.assertGreaterEqual(
            frac, 0.55,
            f"focus instrumental share {frac:.2f} ({instr}/{len(picks)}), "
            f"expected predominantly instrumental (>=0.55)")

    def test_seed_and_goal_change_no_crash(self):
        state = FakeState(seed=1)
        # Walk every goal, changing the RNG seed and resetting the arc on
        # goal change exactly like RadioState.update_mode does; history kept.
        for idx, goal in enumerate(
                ("mix", "workout", "party", "sleep", "focus", "chill",
                 "drive", "mix", "no-such-goal")):
            with self.subTest(goal=goal, step=idx):
                state.rng = random.Random(1000 + idx)  # seed change
                state.arc_pos = 0                      # goal change reset
                state.sleep_prev_bpm = None
                mode = make_mode(goal=goal)
                self.run_picks(state, mode, 5)
        # Seed churn without goal change must not crash either.
        for seed in (0, 2 ** 31 - 1, 123456789):
            state.rng = random.Random(seed)
            self.run_picks(state, make_mode(goal="mix"), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
