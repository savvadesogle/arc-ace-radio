#!/usr/bin/env python3
"""Offline tests for instrument accents (presets / settings / neuraldeep).

Covers:
  presets    - INSTRUMENTS palette: unique ids, known groups, non-empty
               labels/tags, >= 30 items; normalize_instruments cleaning,
               dedupe, case/space handling, limit and order; instrument_tags
               and instrument_objects; presets.js mirrors all ids.
  settings   - DEFAULT_SETTINGS["instruments"] == []; server._valid_settings
               accepts/normalizes instruments, drops unknown ids, enforces the
               limit and cleans junk in the base; server.fallback_idea adds the
               English tags to the caption and the ids to the idea.
  neuraldeep - mocked _call_chat: caption gains missing instrument tags (case-
               insensitive substring, idempotent), idea["instruments"] is the
               normalized list, the offline fallback covers the tags too, and
               instruments=None/[] keeps the old shape/caption untouched.

Run from ace-radio/:
    python -m unittest tests.test_instruments -v
"""

import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

_IMPORT_ERROR = None
try:
    import presets as P
    import server
    import neuraldeep
except Exception as exc:  # pragma: no cover - import failure path
    P = None
    server = None
    neuraldeep = None
    _IMPORT_ERROR = exc

FAKE_KEY = "sk-" + "FAKE-4c1d9e70b3a24f88-test-marker"
EXPECTED_IDEA_KEYS = {"title", "caption", "lyrics", "language", "source"}


class _Base(unittest.TestCase):
    def setUp(self):
        if P is None or server is None or neuraldeep is None:
            self.fail(f"BLOCKED: cannot import presets/server/neuraldeep from "
                      f"{BASE_DIR}: {_IMPORT_ERROR!r}")
        # neuraldeep must never touch the network or a real .env in these tests.
        self._env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        os.environ.pop("NEURALDEEP_API_KEY", None)
        for mod, name, fn in (
            (neuraldeep, "load_key", lambda: ""),
            (neuraldeep.urllib.request, "urlopen", self._blocking_urlopen),
            (neuraldeep.time, "sleep", lambda *_a, **_k: None),
        ):
            if hasattr(mod, name):
                patcher = mock.patch.object(mod, name, fn)
                patcher.start()
                self.addCleanup(patcher.stop)

    def _blocking_urlopen(self, req, timeout=None, **kwargs):
        raise urllib.error.URLError("network disabled by instrument tests")


class TestInstrumentPalette(_Base):
    def test_ids_unique_and_count(self):
        ids = [i["id"] for i in P.INSTRUMENTS]
        self.assertGreaterEqual(len(ids), 30)
        self.assertEqual(len(set(ids)), len(ids), "duplicate instrument ids")
        self.assertEqual(set(P.INSTRUMENTS_BY_ID), set(ids))
        self.assertEqual(P.instrument_index(), P.INSTRUMENTS_BY_ID)

    def test_groups_exist_and_labels_tags_non_empty(self):
        group_ids = {g["id"] for g in P.INSTRUMENT_GROUPS}
        self.assertEqual(len(group_ids), len(P.INSTRUMENT_GROUPS))
        self.assertEqual(group_ids,
                         {"keys", "strings", "guitars", "winds", "drums", "synths"})
        for g in P.INSTRUMENT_GROUPS:
            with self.subTest(group=g.get("id")):
                self.assertTrue(str(g["label"]).strip())
        for item in P.INSTRUMENTS:
            with self.subTest(instrument=item.get("id")):
                self.assertIn(item["group"], group_ids)
                self.assertTrue(str(item["label"]).strip())
                self.assertTrue(str(item["tag"]).strip())
                self.assertEqual(item["tag"], item["tag"].strip())

    def test_limit_constant(self):
        self.assertEqual(P.INSTRUMENT_LIMIT, 4)
        self.assertEqual(server.P.INSTRUMENT_LIMIT, P.INSTRUMENT_LIMIT)


class TestNormalizeInstruments(_Base):
    def test_non_list_is_empty(self):
        for bad in (None, "piano", "", 5, 3.5, {"piano": True}, True, object()):
            with self.subTest(value=bad):
                self.assertEqual(P.normalize_instruments(bad), [])

    def test_junk_items_are_dropped(self):
        self.assertEqual(
            P.normalize_instruments([None, 5, {}, "", "  ", "kazoo", "Piano!"]),
            [])
        self.assertEqual(P.normalize_instruments([]), [])

    def test_case_spaces_dupes_and_order(self):
        self.assertEqual(
            P.normalize_instruments([" Piano ", "SAXOPHONE", "piano", "x", "Violin"]),
            ["piano", "saxophone", "violin"])
        self.assertEqual(
            P.normalize_instruments(("organ", " organ", "ORGAN")), ["organ"])

    def test_truncated_to_limit_keeping_order(self):
        ids = ["piano", "saxophone", "violin", "flute", "cello", "harp"]
        self.assertEqual(P.normalize_instruments(ids),
                         ["piano", "saxophone", "violin", "flute"])

    def test_instrument_objects_and_tags_skip_unknown(self):
        ids = ["piano", "nope", "saxophone"]
        self.assertEqual([o["id"] for o in P.instrument_objects(ids)],
                         ["piano", "saxophone"])
        self.assertEqual(P.instrument_objects(ids)[0]["label"], "Фортепиано")
        self.assertEqual(P.instrument_tags(ids), ["piano", "saxophone"])
        self.assertEqual(P.instrument_tags(["nope"]), [])
        self.assertEqual(P.instrument_objects("piano"), [])


class TestPresetsJsMirror(_Base):
    def test_presets_js_contains_all_instrument_ids(self):
        text = (BASE_DIR / "presets.js").read_text(encoding="utf-8")
        for item in P.INSTRUMENTS:
            with self.subTest(instrument=item["id"]):
                self.assertIn(f"id: '{item['id']}'", text)
        for group in P.INSTRUMENT_GROUPS:
            with self.subTest(group=group["id"]):
                self.assertIn(f"id: '{group['id']}'", text)
        self.assertIn("instrument_limit: 4", text)


class TestValidSettingsInstruments(_Base):
    def v(self, settings, base=None):
        return server._valid_settings(settings, dict(base or P.DEFAULT_SETTINGS))

    def test_default_is_empty_list(self):
        self.assertEqual(P.DEFAULT_SETTINGS["instruments"], [])
        self.assertEqual(P.DEFAULT_MODE["settings"]["instruments"], [])
        self.assertEqual(self.v({})["instruments"], [])
        self.assertIsInstance(self.v({})["instruments"], list)

    def test_valid_ids_pass_and_unknown_dropped(self):
        out = self.v({"instruments": [" Piano ", "kazoo", "SAXOPHONE", "piano"]})
        self.assertEqual(out["instruments"], ["piano", "saxophone"])

    def test_limit_enforced(self):
        out = self.v({"instruments": ["piano", "saxophone", "violin",
                                      "flute", "cello", "harp"]})
        self.assertEqual(out["instruments"],
                         ["piano", "saxophone", "violin", "flute"])

    def test_garbage_in_payload_clears(self):
        for bad in ("piano", None, 5, {}, "piano,saxophone"):
            with self.subTest(value=bad):
                self.assertEqual(
                    self.v({"instruments": bad},
                           base=dict(P.DEFAULT_SETTINGS, instruments=["organ"]))
                    ["instruments"], [])

    def test_absent_key_keeps_cleaned_base(self):
        base = dict(P.DEFAULT_SETTINGS, instruments=["ORGAN", " junk ", "organ",
                                                     "harp"])
        self.assertEqual(self.v({"steps": 20}, base=base)["instruments"],
                         ["organ", "harp"])
        self.assertNotIn("nonsense", self.v({"nonsense": 1}))

    def test_non_dict_settings_still_normalizes_base(self):
        out = server._valid_settings("junk",
                                     dict(P.DEFAULT_SETTINGS,
                                          instruments=[" Piano ", "bad"]))
        self.assertEqual(out["instruments"], ["piano"])


class TestServerFallbackIdea(_Base):
    def test_caption_and_idea_carry_instruments(self):
        goal = P.GOAL_BY_ID["chill"]
        genre = P.GENRE_BY_ID["lofi"]
        idea = server.fallback_idea(goal, genre, "ru", "female",
                                    instruments=["piano", "saxophone"])
        self.assertIn("piano", idea["caption"].lower())
        self.assertIn("saxophone", idea["caption"].lower())
        self.assertIn("featuring", idea["caption"].lower())
        self.assertEqual(idea["instruments"], ["piano", "saxophone"])

    def test_without_instruments_caption_is_unchanged(self):
        goal = P.GOAL_BY_ID["chill"]
        genre = P.GENRE_BY_ID["lofi"]
        plain = server.fallback_idea(goal, genre, "ru", "female")
        self.assertEqual(plain["instruments"], [])
        self.assertNotIn("featuring", plain["caption"].lower())
        self.assertIn(genre["caption_tags"], plain["caption"])

    def test_ensure_instrument_caption_is_idempotent(self):
        once = server._ensure_instrument_caption("lo-fi, calm", ["piano"])
        self.assertIn("piano", once)
        self.assertEqual(server._ensure_instrument_caption(once, ["piano"]), once)
        # Case-insensitive substring already present -> no suffix added.
        self.assertEqual(
            server._ensure_instrument_caption("Piano solo, calm", ["piano"]),
            "Piano solo, calm")


class TestNeuralDeepInstruments(_Base):
    def _generate(self, **overrides):
        kwargs = dict(
            goal_id="chill",
            goal_label="Отдых и релакс",
            genre_id="lofi",
            genre_label_ru="Лоу-фай",
            genre_label_en="lo-fi",
            lang="ru",
            vocal_gender="female",
        )
        kwargs.update(overrides)
        return neuraldeep.generate_idea(**kwargs)

    def _use_chat(self, *responses):
        calls = []

        def fake_call(api_key, **kwargs):
            calls.append(kwargs)
            reply = responses[min(len(calls) - 1, len(responses) - 1)]
            if isinstance(reply, Exception):
                raise reply
            return dict(reply)

        patcher = mock.patch.object(neuraldeep, "_call_chat", fake_call)
        patcher.start()
        self.addCleanup(patcher.stop)
        key_patcher = mock.patch.object(neuraldeep, "load_key", lambda: FAKE_KEY)
        key_patcher.start()
        self.addCleanup(key_patcher.stop)
        return calls

    def _no_caption_rewrite(self):
        return mock.patch.multiple(neuraldeep, CAPTION_VOCAL_MIN_CHARS=10,
                                   CAPTION_VOCAL_MAX_CHARS=10000)

    def test_model_caption_without_tags_gets_featuring_suffix(self):
        good_lyrics = ("[Verse]\nСвет ложится тихо на стол\n"
                       "День течёт спокойно и тепло\n" * 2)
        calls = self._use_chat({
            "title": "Тихая лампа",
            "caption": "lo-fi, calm, female Russian vocals",
            "lyrics": good_lyrics,
            "truncated": False,
        })
        with self._no_caption_rewrite():
            result = self._generate(instruments=["piano", "saxophone"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["instruments"], ["piano", "saxophone"])
        self.assertEqual(result["source"], "neuraldeep")
        self.assertIn("piano", result["caption"])
        self.assertIn("saxophone", result["caption"])
        self.assertEqual(result["instruments"], ["piano", "saxophone"])

    def test_existing_tags_are_not_duplicated(self):
        good_lyrics = ("[Verse]\nСвет ложится тихо на стол\n"
                       "День течёт спокойно и тепло\n" * 2)
        caption = "lo-fi, piano, saxophone, calm, female Russian vocals"
        self._use_chat({"title": "Тихая лампа", "caption": caption,
                        "lyrics": good_lyrics, "truncated": False})
        with self._no_caption_rewrite():
            result = self._generate(instruments=["piano", "saxophone"])
        self.assertEqual(result["caption"], caption)
        self.assertNotIn("featuring", result["caption"])

    def test_no_instruments_keeps_old_shape_and_caption(self):
        good_lyrics = ("[Verse]\nСвет ложится тихо на стол\n"
                       "День течёт спокойно и тепло\n" * 2)
        caption = "lo-fi, calm, female Russian vocals"
        for value in (None, []):
            with self.subTest(instruments=value):
                self._use_chat({"title": "Тихая лампа", "caption": caption,
                                "lyrics": good_lyrics, "truncated": False})
                with self._no_caption_rewrite():
                    result = self._generate(instruments=value)
                self.assertEqual(set(result), EXPECTED_IDEA_KEYS)
                self.assertNotIn("featuring", result["caption"])

    def test_offline_fallback_covers_instrument_tags(self):
        result = self._generate(lang="instrumental", vocal_gender=None,
                                instruments=["piano", "saxophone"])
        self.assertEqual(result["source"], "fallback")
        self.assertIn("piano", result["caption"])
        self.assertIn("saxophone", result["caption"])
        self.assertEqual(result["instruments"], ["piano", "saxophone"])

    def test_offline_fallback_without_instruments_unchanged(self):
        result = self._generate(lang="instrumental", vocal_gender=None)
        self.assertEqual(set(result), EXPECTED_IDEA_KEYS)
        self.assertNotIn("featuring", result["caption"])

    def test_api_error_fallback_branch_carries_instruments(self):
        self._use_chat(neuraldeep.NeuralDeepError("transport failed"))
        result = self._generate(instruments=["organ", "nope", "ORGAN"])
        self.assertEqual(result["source"], "fallback")
        self.assertIn("hammond organ", result["caption"])
        self.assertEqual(result["instruments"], ["organ"])

    def test_prompt_lists_instruments_ru_with_en_tags(self):
        prompt = neuraldeep._user_prompt(
            goal_label="Отдых", genre_label_en="lo-fi", lang="ru",
            vocal_gender="female", goal_id="chill",
            instruments=["piano", "saxophone"])
        self.assertIn("Фортепиано (piano)", prompt)
        self.assertIn("Саксофон (saxophone)", prompt)
        self.assertIn('"piano"', prompt)
        self.assertIn('"saxophone"', prompt)

    def test_prompt_has_no_instrument_requirement_when_empty(self):
        for value in (None, []):
            with self.subTest(instruments=value):
                prompt = neuraldeep._user_prompt(
                    goal_label="Отдых", genre_label_en="lo-fi", lang="ru",
                    vocal_gender="female", goal_id="chill",
                    instruments=value)
                self.assertNotIn("Required instruments", prompt)

    def test_ensure_instrument_tags_idempotent(self):
        ids = ["piano", "saxophone"]
        once = neuraldeep._ensure_instrument_tags("lo-fi, calm", ids)
        self.assertIn("piano", once)
        self.assertIn("saxophone", once)
        self.assertEqual(neuraldeep._ensure_instrument_tags(once, ids), once)
        self.assertEqual(
            neuraldeep._ensure_instrument_tags("Piano solo, calm", ["piano"]),
            "Piano solo, calm")
        self.assertEqual(neuraldeep._ensure_instrument_tags("lo-fi, calm", None),
                         "lo-fi, calm")


if __name__ == "__main__":
    unittest.main(verbosity=2)
