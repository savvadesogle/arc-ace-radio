"""Smoke tests for neuraldeep.py. Run: python test_neuraldeep.py [--live]"""
import sys
import time

from neuraldeep import MODEL, generate_fallback, generate_idea, load_key


def _check(name, cond):
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        raise SystemExit(1)


def check_fallback():
    ru = generate_fallback(goal_id="chill", goal_label="Отдых", genre_id="lofi",
                           genre_label_ru="Лоу-фай", genre_label_en="lo-fi",
                           lang="ru", vocal_gender="female")
    _check("fallback ru shape", set(ru) == {"title", "caption", "lyrics", "language", "source"})
    _check("fallback ru source/lang", ru["source"] == "fallback" and ru["language"] == "ru")
    _check("fallback ru has structure", "[Verse]" in ru["lyrics"] and "[Chorus]" in ru["lyrics"])
    _check("fallback ru caption english vocal", "female Russian vocals" in ru["caption"])

    en = generate_fallback(goal_id="party", goal_label="Вечеринка", genre_id="pop",
                           genre_label_ru="Поп", genre_label_en="pop",
                           lang="en", vocal_gender="male")
    _check("fallback en vocal", "male English vocals" in en["caption"])
    _check("fallback en lyrics", "[Chorus]" in en["lyrics"])

    inst = generate_fallback(goal_id="drive", goal_label="Дорога", genre_id="electronic",
                             genre_label_ru="Электроника", genre_label_en="electronic",
                             lang="instrumental")
    _check("fallback instrumental", inst["lyrics"] == "" and "instrumental" in inst["caption"])


def check_live():
    key = load_key()
    print(f"key: {'sk-...' + key[-4:] if key else 'NOT FOUND'}  model: {MODEL}")
    _check("key loaded", bool(key))

    t0 = time.time()
    ru = generate_idea(goal_id="chill", goal_label="Отдых и релакс", genre_id="pop",
                       genre_label_ru="Поп", genre_label_en="pop",
                       lang="ru", vocal_gender="female")
    print(f"[{time.time()-t0:.1f}s] RU source={ru['source']} title={ru['title']!r}")
    print(f"  caption: {ru['caption']}")
    print("  lyrics head:\n" + "\n".join(ru["lyrics"].splitlines()[:6]))
    _check("live ru title/caption", bool(ru["title"]) and bool(ru["caption"]))
    _check("live ru lyrics structured", "[Chorus]" in ru["lyrics"] or ru["source"] == "fallback")

    t0 = time.time()
    inst = generate_idea(goal_id="focus", goal_label="Фокус и работа", genre_id="electronic",
                         genre_label_ru="Электроника", genre_label_en="electronic dance",
                         lang="instrumental")
    print(f"[{time.time()-t0:.1f}s] INST source={inst['source']} title={inst['title']!r}")
    print(f"  caption: {inst['caption']}")
    _check("live instrumental lyrics empty", inst["lyrics"] == "")
    _check("live instrumental caption", "instrumental" in inst["caption"].lower()
           or inst["source"] == "fallback")


if __name__ == "__main__":
    check_fallback()
    if "--live" in sys.argv:
        check_live()
    else:
        print("fallback checks OK (pass --live for real API calls)")
