#!/usr/bin/env python3
"""Duration contract for server.py (offline, stdlib unittest only).

Contract:
  settings.duration is a MINIMUM track length, clamped to 180..300.
  Junk / bool / missing / non-integer float -> 180 (the minimum).
  _choose_requested_duration_sec picks the requested duration uniformly in
  [min, 300] and honours an already-chosen requested_duration_sec (raised to
  the minimum, capped at 300).

Imports server.py from ace-radio/ (parent of tests/); importing it never
starts the HTTP server, the producer threads or AceMusic.

Run from ace-radio/:
    python -m unittest tests.test_duration -v
"""

import os
import random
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


MIN_D = 180
MAX_D = 300


class TestDurationConstants(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")

    def test_constants_are_the_frozen_180_300_range(self):
        self.assertEqual(server.MIN_TRACK_DURATION_SEC, MIN_D)
        self.assertEqual(server.MAX_TRACK_DURATION_SEC, MAX_D)

    def test_default_settings_duration_is_the_minimum(self):
        # DEFAULT_SETTINGS.duration is the minimum (180), not a target.
        self.assertEqual(P.DEFAULT_SETTINGS["duration"], MIN_D)


class TestMinDurationSec(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")

    def test_valid_values_pass_through_inside_range(self):
        for v in (180, 181, 240, 290, 300):
            with self.subTest(duration=v):
                self.assertEqual(server._min_duration_sec({"duration": v}), v)

    def test_below_minimum_clamps_to_180(self):
        for v in (0, 1, 60, 120, 179, -500):
            with self.subTest(duration=v):
                self.assertEqual(server._min_duration_sec({"duration": v}), MIN_D)

    def test_above_maximum_clamps_to_300(self):
        for v in (301, 540, 541, 900, 10 ** 6):
            with self.subTest(duration=v):
                self.assertEqual(server._min_duration_sec({"duration": v}), MAX_D)

    def test_missing_and_non_dict_settings_give_180(self):
        for settings in (None, {}, [], "x", 5, object()):
            with self.subTest(settings=settings):
                self.assertEqual(server._min_duration_sec(settings), MIN_D)
        self.assertEqual(server._min_duration_sec({"duration": None}), MIN_D)

    def test_junk_values_give_180(self):
        for bad in ("abc", "300", True, False, [], {}, 300.5, float("nan"),
                    object()):
            with self.subTest(duration=bad):
                self.assertEqual(server._min_duration_sec({"duration": bad}),
                                 MIN_D)

    def test_integral_float_is_accepted(self):
        self.assertEqual(server._min_duration_sec({"duration": 300.0}), 300)


class TestChooseRequestedDuration(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")

    def test_random_choice_is_always_within_range(self):
        rng_state = random.getstate()
        try:
            random.seed(1234)
            for _ in range(300):
                v = server._choose_requested_duration_sec({"duration": MIN_D})
                self.assertIsInstance(v, int)
                self.assertTrue(MIN_D <= v <= MAX_D, v)
        finally:
            random.setstate(rng_state)

    def test_settings_duration_is_the_lower_bound(self):
        rng_state = random.getstate()
        try:
            random.seed(99)
            for _ in range(300):
                v = server._choose_requested_duration_sec({"duration": 280})
                self.assertTrue(280 <= v <= MAX_D, v)
        finally:
            random.setstate(rng_state)

    def test_existing_requested_duration_is_honoured(self):
        val = server._choose_requested_duration_sec(
            {"duration": MIN_D}, {"requested_duration_sec": 260})
        self.assertEqual(val, 260)

    def test_existing_requested_below_minimum_is_raised(self):
        for low in (0, 60, 120, 179):
            with self.subTest(requested=low):
                val = server._choose_requested_duration_sec(
                    {"duration": MIN_D}, {"requested_duration_sec": low})
                if low < MIN_D:
                    self.assertEqual(val, MIN_D)
                else:
                    self.assertEqual(val, low)

    def test_existing_requested_above_maximum_is_capped(self):
        val = server._choose_requested_duration_sec(
            {"duration": MIN_D}, {"requested_duration_sec": 900})
        self.assertEqual(val, MAX_D)

    def test_first_source_with_requested_duration_wins(self):
        # track wins over pick (sources are checked left to right).
        val = server._choose_requested_duration_sec(
            {"duration": MIN_D},
            {"requested_duration_sec": 280},
            {"requested_duration_sec": 200})
        self.assertEqual(val, 280)

    def test_sources_without_requested_duration_fall_through(self):
        val = server._choose_requested_duration_sec(
            {"duration": MIN_D},
            {"requested_duration_sec": None},
            {"requested_duration_sec": "abc"},
            {"requested_duration_sec": 250})
        self.assertEqual(val, 250)

    def test_no_sources_gives_random_in_range(self):
        rng_state = random.getstate()
        try:
            random.seed(7)
            for _ in range(100):
                v = server._choose_requested_duration_sec({"duration": MIN_D})
                self.assertTrue(MIN_D <= v <= MAX_D, v)
        finally:
            random.setstate(rng_state)

    def test_chosen_value_never_below_minimum_duration(self):
        # The single duration value used for a track must respect settings.
        rng_state = random.getstate()
        try:
            random.seed(2024)
            for settings in ({"duration": 180}, {"duration": 210},
                             {"duration": 300}, {"duration": "junk"},
                             {"duration": None}, {}):
                lo = server._min_duration_sec(settings)
                for _ in range(50):
                    v = server._choose_requested_duration_sec(settings)
                    self.assertGreaterEqual(v, lo, (settings, v))
                    self.assertLessEqual(v, MAX_D, (settings, v))
        finally:
            random.setstate(rng_state)


class TestValidSettingsDuration(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server/presets from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")
        self.base = dict(P.DEFAULT_SETTINGS)

    def test_clamped_to_180_300(self):
        self.assertEqual(
            server._valid_settings({"duration": 120}, self.base)["duration"], 180)
        self.assertEqual(
            server._valid_settings({"duration": 180}, self.base)["duration"], 180)
        self.assertEqual(
            server._valid_settings({"duration": 300}, self.base)["duration"], 300)
        self.assertEqual(
            server._valid_settings({"duration": 540}, self.base)["duration"], 300)
        self.assertEqual(
            server._valid_settings({"duration": 9999}, self.base)["duration"], 300)
        self.assertEqual(
            server._valid_settings({"duration": -10}, self.base)["duration"], 180)

    def test_junk_duration_keeps_base(self):
        out = server._valid_settings({"duration": "long"}, self.base)
        self.assertEqual(out["duration"], self.base["duration"])
        out = server._valid_settings({"duration": True}, self.base)
        self.assertEqual(out["duration"], self.base["duration"])

    def test_non_dict_settings_are_normalized_to_minimum(self):
        out = server._valid_settings(None, self.base)
        self.assertEqual(out["duration"], server._min_duration_sec(out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
