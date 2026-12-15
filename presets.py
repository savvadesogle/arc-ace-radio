"""Presets for «Нейро радио» (Python-side source of truth).

Served verbatim by GET /api/presets. The front-end (agent B) has its own
presets.js mirror; this file is what the producer uses to pick genre/lang
and to build AceMusic captions.
"""

# --- Languages ---------------------------------------------------------------
# id "all" is a UI choice only (producer picks randomly); real track langs are
# ru / en / instrumental.
LANGS = [
    {"id": "all", "label": "Все языки", "label_en": "All languages"},
    {"id": "ru", "label": "Русский", "label_en": "Russian"},
    {"id": "en", "label": "English", "label_en": "English"},
    {"id": "instrumental", "label": "Без вокала", "label_en": "Instrumental"},
]

# --- Genres ------------------------------------------------------------------
# caption_tags are appended to the goal energy hint when building a caption.
GENRES = [
    {"id": "pop", "label": "Поп", "label_en": "pop",
     "caption_tags": "pop, catchy chorus, bright synths"},
    {"id": "rock", "label": "Рок", "label_en": "rock",
     "caption_tags": "rock, electric guitars, live drums"},
    {"id": "hiphop", "label": "Хип-хоп", "label_en": "hip-hop",
     "caption_tags": "hip-hop, boom bap beat, deep bass"},
    {"id": "synthwave", "label": "Синтвейв", "label_en": "synthwave",
     "caption_tags": "synthwave, retro arpeggios, neon night drive"},
    {"id": "lofi", "label": "Лоу-фай", "label_en": "lo-fi",
     "caption_tags": "lo-fi, dusty vinyl warmth, mellow chords"},
    {"id": "house", "label": "Хаус", "label_en": "house",
     "caption_tags": "house, four on the floor, piano stabs, 120-128 BPM"},
    {"id": "dnb", "label": "Drum & Bass", "label_en": "drum and bass",
     "caption_tags": "drum and bass, 174 BPM, rolling breaks"},
    {"id": "jazz", "label": "Джаз", "label_en": "jazz",
     "caption_tags": "jazz, walking bass, brushed drums, piano trio"},
    {"id": "indiefolk", "label": "Инди-фолк", "label_en": "indie folk",
     "caption_tags": "indie folk, acoustic guitar, intimate vocals"},
    {"id": "ambient", "label": "Эмбиент", "label_en": "ambient",
     "caption_tags": "ambient, airy pads, spacious reverb, slow evolving textures"},
    {"id": "orchestral", "label": "Оркестр", "label_en": "orchestral",
     "caption_tags": "orchestral, strings and brass, cinematic sweep"},
]

GENRE_BY_ID = {g["id"]: g for g in GENRES}

# --- Goals -------------------------------------------------------------------
# pool: genre ids the producer may randomly pick from (when genre not pinned).
# langs: languages allowed for this goal (producer random-picks among them when
#        mode.lang == "all"; "instrumental" is weighted heavier for focus/sleep
#        via lang_weights).
# energy_en: caption hint for AceMusic.
# vocal_mode: mixed | instrumental | instrumental-preferring
GOALS = [
    {
        "id": "mix",
        "label": "Всё подряд",
        "label_en": "Everything",
        "pool": [g["id"] for g in GENRES],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "mixed styles, varied energy, natural dynamics",
        "vocal_mode": "mixed",
    },
    {
        "id": "workout",
        "label": "Тренировка",
        "label_en": "Workout",
        "pool": ["pop", "rock", "house", "dnb", "hiphop", "synthwave"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "high energy, driving beat, 130-150 BPM",
        "vocal_mode": "mixed",
    },
    {
        "id": "focus",
        "label": "Фокус и работа",
        "label_en": "Focus & work",
        "pool": ["lofi", "ambient", "jazz", "orchestral", "indiefolk"],
        "langs": ["instrumental", "ru", "en"],
        "lang_weights": {"instrumental": 3, "ru": 1, "en": 1},
        "energy_en": "calm, steady, no distracting peaks, 90-110 BPM",
        "vocal_mode": "instrumental-preferring",
    },
    {
        "id": "chill",
        "label": "Вечер и релакс",
        "label_en": "Evening & chill",
        "pool": ["lofi", "jazz", "indiefolk", "ambient", "pop", "synthwave"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "relaxed evening mood, warm and unhurried",
        "vocal_mode": "mixed",
    },
    {
        "id": "drive",
        "label": "Дорога",
        "label_en": "On the road",
        "pool": ["rock", "synthwave", "pop", "house", "indiefolk"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "forward motion, mid tempo, road energy",
        "vocal_mode": "mixed",
    },
    {
        "id": "party",
        "label": "Вечеринка",
        "label_en": "Party",
        "pool": ["pop", "house", "dnb", "hiphop", "synthwave"],
        "langs": ["ru", "en"],
        "energy_en": "dancefloor, catchy hooks, hands-up choruses",
        "vocal_mode": "mixed",
    },
    {
        "id": "sleep",
        "label": "Сон",
        "label_en": "Sleep",
        "pool": ["ambient", "lofi", "orchestral", "jazz"],
        "langs": ["instrumental", "ru", "en"],
        "lang_weights": {"instrumental": 4, "ru": 1, "en": 1},
        "energy_en": "very calm, soft pads, slow, 60-80 BPM",
        "vocal_mode": "instrumental",
    },
]

GOAL_BY_ID = {g["id"]: g for g in GOALS}

# Default AceMusic generation settings (overridable via POST /api/radio/mode).
DEFAULT_SETTINGS = {
    "seed": -1,
    "sampler": "ab3",
    "steps": 15,
    "redo": 16,
    "score_batch": 4,
    "cfg_scale": 1.0,
    "duration": 120,
}

DEFAULT_MODE = {
    "goal": "mix",
    "lang": "all",
    "genre_id": None,
    "buffer": 3,
    "settings": dict(DEFAULT_SETTINGS),
}

# Fallback title fragments (used when both NeuralDeep and AceMusic song title
# are empty) — "<Genre> <phrase>", kept non-empty and short.
TITLE_FALLBACK_PHRASES = [
    "вечерний эфир",
    "ночная волна",
    "утренний заряд",
    "тихий час",
    "движение вперёд",
    "тёплая волна",
]
