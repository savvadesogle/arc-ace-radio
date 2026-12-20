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
    {"id": "metal", "label": "Метал", "label_en": "metal",
     "caption_tags": "metal, distorted electric guitars, double bass drums, aggressive energy"},
    {"id": "punk", "label": "Панк", "label_en": "punk",
     "caption_tags": "punk rock, raw power chords, fast tempo, rebellious energy"},
    {"id": "indiealt", "label": "Инди и альтернатива", "label_en": "indie alternative",
     "caption_tags": "indie alternative, jangly guitars, melancholic melody"},
    {"id": "rnb", "label": "R&B и соул", "label_en": "R&B and soul",
     "caption_tags": "R&B and soul, smooth groove, silky vocals, warm bass"},
    {"id": "funkdisco", "label": "Фанк и диско", "label_en": "funk and disco",
     "caption_tags": "funk and disco, slap bass, brass stabs, danceable groove"},
    {"id": "reggae", "label": "Регги", "label_en": "reggae",
     "caption_tags": "reggae, offbeat guitar skank, deep dub bass, laid-back"},
    {"id": "blues", "label": "Блюз", "label_en": "blues",
     "caption_tags": "blues, soulful guitar bends, harmonica, swinging shuffle"},
    {"id": "country", "label": "Кантри", "label_en": "country",
     "caption_tags": "country, acoustic guitar, pedal steel, storytelling lyrics"},
    {"id": "chanson", "label": "Шансон", "label_en": "chanson",
     "caption_tags": "chanson, accordion and strings, dramatic vocals, Parisian cabaret mood"},
    {"id": "authorsong", "label": "Авторская песня", "label_en": "author song / bard song",
     "caption_tags": "author song, bard song, acoustic guitar, intimate spoken-sung vocals"},
    {"id": "children", "label": "Детская", "label_en": "children's song",
     "caption_tags": "children's song, playful melody, bright xylophone, innocent cheerful vocals"},
    {"id": "techno", "label": "Техно", "label_en": "techno",
     "caption_tags": "techno, four-on-the-floor kick, hypnotic synth loops, warehouse energy"},
    {"id": "trance", "label": "Транс", "label_en": "trance",
     "caption_tags": "trance, uplifting melodies, supersaw pads, driving beat"},
    {"id": "dubstep", "label": "Дабстеп", "label_en": "dubstep",
     "caption_tags": "dubstep, wobble bass, half-time drops, heavy synths"},
    {"id": "classical", "label": "Классика", "label_en": "classical",
     "caption_tags": "classical, full orchestra, strings and woodwinds, timeless melody"},
    {"id": "latin", "label": "Латина", "label_en": "latin",
     "caption_tags": "latin, reggaeton rhythm, brass and percussion, sunny dance groove"},
    {"id": "piano", "label": "Классическое фортепиано", "label_en": "classical piano solo",
     "caption_tags": "classical piano solo, expressive grand piano, gentle dynamics"},
]

GENRE_BY_ID = {g["id"]: g for g in GENRES}

# --- Instruments -------------------------------------------------------------
# User-picked instrument accents (up to INSTRUMENT_LIMIT per track). The `tag`
# is the English phrase that must appear verbatim in the AceMusic caption;
# `label` is what the UI/prompt shows in Russian.
INSTRUMENT_LIMIT = 4

INSTRUMENT_GROUPS = [
    {"id": "keys",    "label": "Клавишные"},
    {"id": "strings", "label": "Струнные"},
    {"id": "guitars", "label": "Гитары и бас"},
    {"id": "winds",   "label": "Духовые"},
    {"id": "drums",   "label": "Ударные и перкуссия"},
    {"id": "synths",  "label": "Синтезаторы и электроника"},
]

INSTRUMENTS = [
    {"id": "piano",          "label": "Фортепиано",             "tag": "piano",              "group": "keys"},
    {"id": "epiano",         "label": "Электропиано",           "tag": "electric piano",     "group": "keys"},
    {"id": "organ",          "label": "Орган Хаммонда",         "tag": "hammond organ",      "group": "keys"},
    {"id": "pipe_organ",     "label": "Церковный орган",        "tag": "pipe organ",         "group": "keys"},
    {"id": "synth_pad",      "label": "Синт-пэд",               "tag": "synth pad",          "group": "keys"},
    {"id": "harpsichord",    "label": "Клавесин",               "tag": "harpsichord",        "group": "keys"},
    {"id": "accordion",      "label": "Аккордеон",              "tag": "accordion",          "group": "keys"},
    {"id": "violin",         "label": "Скрипка",                "tag": "violin",             "group": "strings"},
    {"id": "cello",          "label": "Виолончель",             "tag": "cello",              "group": "strings"},
    {"id": "string_section", "label": "Струнный оркестр",       "tag": "string section",     "group": "strings"},
    {"id": "harp",           "label": "Арфа",                   "tag": "harp",               "group": "strings"},
    {"id": "pizzicato",      "label": "Пиццикато",              "tag": "pizzicato strings",  "group": "strings"},
    {"id": "acoustic_guitar","label": "Акустическая гитара",    "tag": "acoustic guitar",    "group": "guitars"},
    {"id": "electric_guitar","label": "Электрогитара",          "tag": "electric guitar",    "group": "guitars"},
    {"id": "clean_guitar",   "label": "Чистая электрогитара",   "tag": "clean electric guitar", "group": "guitars"},
    {"id": "bass_guitar",    "label": "Бас-гитара",             "tag": "bass guitar",        "group": "guitars"},
    {"id": "upright_bass",   "label": "Контрабас",              "tag": "upright bass",       "group": "guitars"},
    {"id": "synth_bass",     "label": "Синт-бас",               "tag": "synth bass",         "group": "guitars"},
    {"id": "saxophone",      "label": "Саксофон",               "tag": "saxophone",          "group": "winds"},
    {"id": "trumpet",        "label": "Труба",                  "tag": "trumpet",            "group": "winds"},
    {"id": "flute",          "label": "Флейта",                 "tag": "flute",              "group": "winds"},
    {"id": "clarinet",       "label": "Кларнет",                "tag": "clarinet",           "group": "winds"},
    {"id": "harmonica",      "label": "Губная гармоника",       "tag": "harmonica",          "group": "winds"},
    {"id": "drum_kit",       "label": "Барабанная установка",   "tag": "drum kit",           "group": "drums"},
    {"id": "brushed_drums",  "label": "Щётки (brushed drums)",  "tag": "brushed drums",      "group": "drums"},
    {"id": "hand_drums",     "label": "Перкуссия (конги, бонги)","tag": "hand percussion",   "group": "drums"},
    {"id": "tambourine",     "label": "Бубен-тамбурин",         "tag": "tambourine",         "group": "drums"},
    {"id": "electronic_drums","label": "Электронные барабаны",  "tag": "electronic drums",   "group": "drums"},
    {"id": "synth_lead",     "label": "Синт-лид",               "tag": "synth lead",         "group": "synths"},
    {"id": "arpeggiator",    "label": "Арпеджиатор",            "tag": "arpeggiated synth",  "group": "synths"},
    {"id": "synth_pluck",    "label": "Синт-плак",              "tag": "synth pluck",        "group": "synths"},
    {"id": "choir_synth",    "label": "Хоровой синт",           "tag": "choir synth",        "group": "synths"},
    {"id": "theremin",       "label": "Терменвокс",             "tag": "theremin",           "group": "synths"},
]

INSTRUMENTS_BY_ID = {i["id"]: i for i in INSTRUMENTS}


def instrument_index():
    """id -> instrument item mapping (same object as INSTRUMENTS_BY_ID)."""
    return INSTRUMENTS_BY_ID


def normalize_instruments(value) -> list[str]:
    """Any input -> ordered list of up to INSTRUMENT_LIMIT known ids.

    Non list/tuple (including strings) -> []. Items are stripped,
    case-folded, unknown/non-string entries dropped, duplicates removed
    (first occurrence wins) and the result is capped at INSTRUMENT_LIMIT.
    """
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            continue
        item_id = raw.strip().lower()
        if item_id in INSTRUMENTS_BY_ID and item_id not in out:
            out.append(item_id)
            if len(out) >= INSTRUMENT_LIMIT:
                break
    return out


def instrument_objects(ids) -> list[dict]:
    """Instrument dicts for the valid ids, in the given order (unknown skipped)."""
    return [INSTRUMENTS_BY_ID[i] for i in normalize_instruments(ids)]


def instrument_tags(ids) -> list[str]:
    """English caption tags for the valid ids, in the given order."""
    return [INSTRUMENTS_BY_ID[i]["tag"] for i in normalize_instruments(ids)]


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
        "pool": ["pop", "rock", "house", "dnb", "hiphop", "synthwave",
                 "metal", "punk", "techno", "trance", "dubstep"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "high energy, driving beat, 130-150 BPM",
        "vocal_mode": "mixed",
    },
    {
        "id": "focus",
        "label": "Фокус и работа",
        "label_en": "Focus & work",
        "pool": ["lofi", "ambient", "jazz", "orchestral", "indiefolk",
                 "classical", "piano", "blues", "indiealt"],
        "langs": ["instrumental", "ru", "en"],
        "lang_weights": {"instrumental": 3, "ru": 1, "en": 1},
        "energy_en": "calm, steady, no distracting peaks, 90-110 BPM",
        "vocal_mode": "instrumental-preferring",
    },
    {
        "id": "chill",
        "label": "Вечер и релакс",
        "label_en": "Evening & chill",
        "pool": ["lofi", "jazz", "indiefolk", "ambient", "pop", "synthwave",
                 "reggae", "blues", "country", "rnb", "funkdisco",
                 "piano", "classical", "chanson", "authorsong"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "relaxed evening mood, warm and unhurried",
        "vocal_mode": "mixed",
    },
    {
        "id": "drive",
        "label": "Дорога",
        "label_en": "On the road",
        "pool": ["rock", "synthwave", "pop", "house", "indiefolk",
                 "country", "blues", "indiealt", "funkdisco"],
        "langs": ["ru", "en", "instrumental"],
        "energy_en": "forward motion, mid tempo, road energy",
        "vocal_mode": "mixed",
    },
    {
        "id": "party",
        "label": "Вечеринка",
        "label_en": "Party",
        "pool": ["pop", "house", "dnb", "hiphop", "synthwave",
                 "funkdisco", "latin", "rnb", "techno", "trance"],
        "langs": ["ru", "en"],
        "energy_en": "dancefloor, catchy hooks, hands-up choruses",
        "vocal_mode": "mixed",
    },
    {
        "id": "sleep",
        "label": "Сон",
        "label_en": "Sleep",
        "pool": ["ambient", "lofi", "orchestral", "jazz", "classical", "piano"],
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
    "duration": 180,
    "crossfade_sec": 3,
    "diversity": {"enabled": True, "cooldown": 2, "strict": True},
    # User-picked instrument accents (ids from INSTRUMENTS, at most 4).
    "instruments": [],
}

DEFAULT_MODE = {
    "goal": "mix",
    "lang": "all",
    "genre_id": None,
    "buffer": 2,
    "turbo": False,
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
