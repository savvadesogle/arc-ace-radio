"""Fallback tests for neuraldeep.generate_idea (stdlib unittest, offline).

Run from ace-radio dir:
    python -m unittest tests.test_neuraldeep_fallback -v
or directly:
    python tests/test_neuraldeep_fallback.py

No real network, no quota spent: NEURALDEEP_API_KEY is removed from env,
neuraldeep.load_key is patched (so a real .env beside the module is never
read either), urllib.request.urlopen is patched to raise, and time.sleep
(retry backoff) is neutralised.

Adaptations to the actual module (ace-radio/neuraldeep.py):
- Transport is stdlib urllib (urllib.request.urlopen), MAX_ATTEMPTS=3 with
  time.sleep backoff -> patched to a raising fake + no-op sleep.
- load_key(): env first, else .env next to the module -> patched in tests.
- generate_idea returns local-template fallback (source="fallback") on a
  missing key or on NeuralDeepError; it does not propagate API failures.
"""
from __future__ import annotations

import os
import re
import sys
import urllib.error
from pathlib import Path
from unittest import TestCase, main, mock

ACE_RADIO_DIR = Path(__file__).resolve().parent.parent
if str(ACE_RADIO_DIR) not in sys.path:
    sys.path.insert(0, str(ACE_RADIO_DIR))

import neuraldeep  # noqa: E402

CYRILLIC = re.compile(r"[А-Яа-яЁё]")
FAKE_KEY = "sk-" + "FAKE-7f3a9c51b2d84e06aa71-test-marker"
EXPECTED_KEYS = {"title", "caption", "lyrics", "language", "source"}


class TestNeuralDeepFallback(TestCase):
    def setUp(self):
        self.network_requests = []

        # 1) No API key in env for the duration of the test.
        self._env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        os.environ.pop("NEURALDEEP_API_KEY", None)

        # 2) load_key() must not fall back to a real .env on disk.
        if hasattr(neuraldeep, "load_key"):
            patcher = mock.patch.object(neuraldeep, "load_key", lambda: "")
            patcher.start()
            self.addCleanup(patcher.stop)

        # 3) Transport safety net: any attempted HTTP call raises immediately.
        urllib_request = getattr(getattr(neuraldeep, "urllib", None), "request", None)
        if urllib_request is not None and hasattr(urllib_request, "urlopen"):
            patcher = mock.patch.object(urllib_request, "urlopen", self._blocking_urlopen)
            patcher.start()
            self.addCleanup(patcher.stop)

        # 4) Retry backoff must not slow the tests down.
        time_mod = getattr(neuraldeep, "time", None)
        if time_mod is not None and hasattr(time_mod, "sleep"):
            patcher = mock.patch.object(time_mod, "sleep", lambda *_a, **_k: None)
            patcher.start()
            self.addCleanup(patcher.stop)

    # -- helpers -------------------------------------------------------------
    def _blocking_urlopen(self, req, timeout=None, **kwargs):
        self.network_requests.append(req)
        raise urllib.error.URLError("network disabled by fallback tests")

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

    def _use_fake_key(self, urlopen_side_effect):
        """Re-patch load_key to return FAKE_KEY and transport to the given raiser."""
        os.environ["NEURALDEEP_API_KEY"] = FAKE_KEY
        load_key_patcher = mock.patch.object(neuraldeep, "load_key", lambda: FAKE_KEY)
        load_key_patcher.start()
        self.addCleanup(load_key_patcher.stop)

        def fake_urlopen(req, timeout=None, **kwargs):
            self.network_requests.append(req)
            raise urlopen_side_effect

        urlopen_patcher = mock.patch.object(
            neuraldeep.urllib.request, "urlopen", fake_urlopen
        )
        urlopen_patcher.start()
        self.addCleanup(urlopen_patcher.stop)

    # -- 1) lang="ru" ---------------------------------------------------------
    def test_ru_fallback_shape_and_russian_lyrics(self):
        result = self._generate(lang="ru")
        self.assertEqual(set(result), EXPECTED_KEYS)
        for key in EXPECTED_KEYS:
            self.assertIsInstance(result[key], str, key)
        self.assertTrue(result["title"].strip())
        self.assertTrue(result["caption"].strip())
        self.assertTrue(result["lyrics"].strip())
        self.assertEqual(result["language"], "ru")
        self.assertIsNotNone(CYRILLIC.search(result["lyrics"]))
        # Caption carries the English genre tag.
        self.assertIn("lo-fi", result["caption"].lower())

    # -- 2) lang="en" ---------------------------------------------------------
    def test_en_fallback_no_cyrillic(self):
        result = self._generate(
            lang="en", genre_id="pop", genre_label_ru="Поп",
            genre_label_en="pop", vocal_gender="male",
        )
        self.assertEqual(set(result), EXPECTED_KEYS)
        self.assertTrue(result["title"].strip())
        self.assertTrue(result["caption"].strip())
        self.assertTrue(result["lyrics"].strip())
        self.assertEqual(result["language"], "en")
        self.assertIsNone(CYRILLIC.search(result["lyrics"]))

    # -- 3) lang="instrumental" ----------------------------------------------
    def test_instrumental_fallback_empty_lyrics(self):
        result = self._generate(
            lang="instrumental", goal_id="sleep", goal_label="Сон",
            genre_id="orchestral", genre_label_ru="Оркестровая",
            genre_label_en="orchestral", vocal_gender=None,
        )
        self.assertEqual(set(result), EXPECTED_KEYS)
        self.assertTrue(result["title"].strip())
        self.assertTrue(result["caption"].strip())
        self.assertEqual(result["lyrics"], "")
        self.assertEqual(result["language"], "instrumental")
        caption_lower = result["caption"].lower()
        self.assertTrue(
            "instrumental" in caption_lower or "no vocals" in caption_lower,
            result["caption"],
        )

    # -- 4) source="fallback" with no key / no network ------------------------
    def test_source_fallback_and_no_network_without_key(self):
        for lang in ("ru", "en", "instrumental"):
            with self.subTest(lang=lang):
                result = self._generate(lang=lang)
                self.assertEqual(result["source"], "fallback")
                self.assertEqual(result["language"], lang)
        # Without a key the module must not even attempt an HTTP call.
        self.assertEqual(self.network_requests, [])

    # -- 5) various genre_id / goal_id: no raise, deterministic ---------------
    def test_various_genres_and_goals_do_not_raise(self):
        genres = {
            "pop": ("Поп", "pop"),
            "lofi": ("Лоу-фай", "lo-fi"),
            "orchestral": ("Оркестровая", "orchestral"),
        }
        for genre_id, (label_ru, label_en) in genres.items():
            for goal_id in ("workout", "sleep"):
                with self.subTest(genre_id=genre_id, goal_id=goal_id):
                    result = self._generate(
                        genre_id=genre_id, genre_label_ru=label_ru,
                        genre_label_en=label_en, goal_id=goal_id,
                        goal_label="Цель", lang="ru",
                    )
                    self.assertEqual(set(result), EXPECTED_KEYS)
                    self.assertEqual(result["source"], "fallback")
                    self.assertEqual(result["language"], "ru")
                    self.assertTrue(result["title"].strip())
                    self.assertTrue(result["lyrics"].strip())

    def test_deterministic_same_input_same_output(self):
        kwargs = dict(genre_id="pop", genre_label_ru="Поп", genre_label_en="pop",
                      goal_id="workout", goal_label="Тренировка", lang="en")
        first = self._generate(**kwargs)
        second = self._generate(**kwargs)
        self.assertEqual(first, second)

    # -- 6) fake key never leaks into result or raised errors -----------------
    def test_fake_key_not_leaked_on_transport_failure(self):
        self._use_fake_key(urllib.error.URLError("connection refused"))
        result = self._generate(lang="ru")
        # Transport really was exercised (with the fake key attached)...
        self.assertTrue(self.network_requests)
        auth = self.network_requests[0].get_header("Authorization")
        self.assertEqual(auth, f"Bearer {FAKE_KEY}")
        # ...API failure degrades to fallback, and the key is nowhere in it.
        self.assertEqual(result["source"], "fallback")
        self.assertNotIn(FAKE_KEY, repr(result))

    def test_fake_key_not_leaked_when_transport_error_echoes_key(self):
        # Worst case: the transport exception itself contains the key string.
        # generate_idea must still not surface it in the returned fallback.
        self._use_fake_key(urllib.error.URLError(f"server echoed {FAKE_KEY}"))
        result = self._generate(lang="en", vocal_gender=None)
        self.assertTrue(self.network_requests)
        self.assertEqual(result["source"], "fallback")
        self.assertNotIn(FAKE_KEY, repr(result))
        for key, value in result.items():
            self.assertNotIn(FAKE_KEY, value, key)

    def test_fake_key_not_in_raised_validation_error(self):
        self._use_fake_key(urllib.error.URLError("connection refused"))
        with self.assertRaises(ValueError) as cm:
            self._generate(lang="fr")
        self.assertNotIn(FAKE_KEY, str(cm.exception))
        self.assertNotIn(FAKE_KEY, repr(cm.exception))


if __name__ == "__main__":
    main(verbosity=2)
