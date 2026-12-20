#!/usr/bin/env python3
"""Tests for plan_caption wiring: our caption must be the conditioning text.

acemusic's LM writes its own «plan» (CoT) with its own description; without
plan_caption the DiT and the music tokens are conditioned on THAT description
(caption_source "cot"), not on our caption — instrument accents never reached
the model. server._plan_caption_option() builds the plan_caption option and
generate_one_track() puts it into the worker payload.

Run from ace-radio/:
    python -m unittest tests.test_plan_caption -v
"""

import inspect
import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

_IMPORT_ERROR = None
try:
    import server
except Exception as exc:  # pragma: no cover - import failure path
    server = None
    _IMPORT_ERROR = exc


class TestPlanCaptionOption(unittest.TestCase):
    def setUp(self):
        if server is None:
            self.fail(f"BLOCKED: cannot import server from {BASE_DIR}: {_IMPORT_ERROR!r}")

    def test_plain_caption_passed_through(self):
        cap = ("ambient instrumental, pipe organ sustaining long chordal tones, "
               "instrumental, no vocals")
        self.assertEqual(server._plan_caption_option(cap), cap)

    def test_whitespace_collapsed_like_validate_options(self):
        self.assertEqual(
            server._plan_caption_option("  ambient,\n pipe   organ\tpad "),
            "ambient, pipe organ pad",
        )

    def test_rejects_empty_and_placeholders(self):
        for value in (None, "", "   ", "n/a", "N/A", "none", "Null"):
            with self.subTest(value=value):
                self.assertIsNone(server._plan_caption_option(value))

    def test_length_limit_2048(self):
        self.assertIsNone(server._plan_caption_option("x" * 2049))
        self.assertIsNotNone(server._plan_caption_option("x" * 2048))

    def test_rejects_model_markers(self):
        # Угловые скобки собираем через chr(), чтобы теги не терялись при записи.
        lt, gt = chr(60), chr(62)
        cases = (
            "ambient, " + lt + "/think" + gt,
            "a " + lt + "|im_start|" + gt + " b",
            "pipe organ " + lt + "think" + gt + " pad",
        )
        for value in cases:
            with self.subTest(value=value):
                self.assertIsNone(server._plan_caption_option(value))

    def test_generate_one_track_wires_plan_caption(self):
        src = inspect.getsource(server.generate_one_track)
        self.assertIn('payload["plan_caption"] = _plan_cap', src)
        self.assertIn("_plan_caption_option(caption)", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
