"""NeuralDeep generation of song ideas for AceMusic radio.

Contract
--------
generate_idea(*, goal_id, goal_label, genre_id, genre_label_ru, genre_label_en,
              lang, vocal_gender=None, duration_sec=None, bpm_hint=None) -> {
    "title": str,
    "caption": str,          # English ACE Music Flash style tags (comma list)
    "lyrics": str,           # structured lyrics, "" for instrumental
    "language": "ru" | "en" | "instrumental",
    "source": "neuraldeep" | "fallback",
}

API (per https://neuraldeep.ru/docs): OpenAI-compatible
    POST https://api.neuraldeep.ru/v1/chat/completions
    Authorization: Bearer <key>   (key from NEURALDEEP_API_KEY env or .env)
Free tier models: qwen4-35b-a3b and qwen4-35b-a3b-noreason.
We use the -noreason variant (fastest / cheapest, no reasoning tokens burned).

Stdlib only (urllib) so the server needs no extra dependencies.
Python 3.13.
"""
from __future__ import annotations

import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

__all__ = [
    "generate_idea",
    "generate_fallback",
    "load_key",
    "NeuralDeepError",
    "MODEL",
    "BASE_URL",
]

BASE_URL = "https://api.neuraldeep.ru/v1"
CHAT_URL = BASE_URL + "/chat/completions"
# Cheapest/fastest free-tier model per docs (no reasoning tokens).
MODEL = os.environ.get("NEURALDEEP_MODEL", "qwen4-35b-a3b-noreason")
TIMEOUT = float(os.environ.get("NEURALDEEP_TIMEOUT", "45"))
MAX_TOKENS = 1100          # base/floor budget (60s bucket); longer durations scale up via _max_tokens_for_duration
MAX_ATTEMPTS = 3           # initial + 2 retries on 429/5xx/network errors
BACKOFF = (1.0, 3.0)       # seconds between attempts (last value reused)


def _coerce_positive_number(value) -> float | None:
    """float(value) if it parses to a positive number, else None (None/invalid-safe)."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _max_tokens_for_duration(duration_sec=None) -> int:
    """Duration-aware idea budget: 60s:1100 90s:1300 120s:1600 150s:1900 180s:2200 >180s:3000."""
    d = _coerce_positive_number(duration_sec)
    if d is None:
        return MAX_TOKENS
    if d <= 60:
        return 1100
    if d <= 90:
        return 1300
    if d <= 120:
        return 1600
    if d <= 150:
        return 1900
    if d <= 180:
        return 2200
    return 3000


class NeuralDeepError(RuntimeError):
    """Raised on API/network failure. Never contains the API key or auth headers."""


# --------------------------------------------------------------------------- key
def load_key() -> str:
    """NEURALDEEP_API_KEY env first, else .env next to this file. '' if absent."""
    key = os.environ.get("NEURALDEEP_API_KEY", "").strip()
    if key:
        return key
    env_file = Path(__file__).resolve().parent / ".env"
    try:
        text = env_file.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        if name.strip() == "NEURALDEEP_API_KEY":
            return value.strip().strip('"').strip("'")
    return ""


def _mask(key: str) -> str:
    return (key[:3] + "..." + key[-4:]) if len(key) >= 7 else "***"


# --------------------------------------------------------------------------- prompts
# Goal -> mood/energy/tempo hint (English, goes into caption + prompt).
_GOAL_HINTS: dict[str, str] = {
    "wake": ("uplifting, energetic, bright morning mood", "uptempo, 120 BPM"),
    "focus": ("calm, focused, steady mood", "mid-tempo, 95 BPM"),
    "chill": ("relaxed, dreamy, laid-back mood", "slow tempo, 75 BPM"),
    "party": ("joyful, danceable, high-energy mood", "fast tempo, 128 BPM"),
    "drive": ("driving, confident, forward-moving mood", "driving tempo, 115 BPM"),
    "sleep": ("soft, soothing, sleepy mood", "very slow tempo, 60 BPM"),
    "workout": ("powerful, motivating, high-energy mood", "fast tempo, 130 BPM"),
    "romance": ("tender, romantic, heartfelt mood", "slow tempo, 70 BPM"),
}
_DEFAULT_GOAL_HINT = ("pleasant, engaging mood", "mid-tempo, 100 BPM")


def _goal_hint(goal_id: str) -> tuple[str, str]:
    return _GOAL_HINTS.get((goal_id or "").lower(), _DEFAULT_GOAL_HINT)


def _vocal_desc(lang: str, vocal_gender: str | None) -> str:
    if lang == "instrumental":
        return "instrumental, no vocals"
    gender = (vocal_gender or "").strip().lower()
    if gender.startswith("f"):
        return "female English vocals, breathy" if lang == "en" else "female Russian vocals, breathy"
    if gender.startswith("m"):
        return "male English vocals" if lang == "en" else "male Russian vocals"
    return "English vocals" if lang == "en" else "Russian vocals"


_SYSTEM = (
    "You generate song ideas for an AI music radio. "
    "Reply with ONE JSON object only, no markdown fences, no commentary. "
    'Schema: {"title": string, "caption": string, "lyrics": string}. '
    "caption: ONE single-line English comma-separated hybrid tag+clause list, "
    "220-380 characters for vocal songs (150-280 for instrumental), no markdown. "
    "Fill the slots in this order: "
    "(1) subgenre + era-by-sound (describe the era by its sound, never name artists), "
    "(2) groove engine (how drums/bass play: shuffle, swing, half-time, four-on-the-floor, syncopation), "
    "(3) 3-5 carrier instruments each with a role (carries/answers/swells/drops out; a colour "
    "instrument gets a section scope like 'only in the final chorus'), "
    "(4) exactly ONE vocal slot: language + gender/register + manner + behaviour "
    "(e.g. 'female Russian alto, breathy intimate verses, belted open chorus'), "
    "(5) mood WITH its audible mechanism (e.g. 'tender: minor-key piano, breathy alto, half-time drums') "
    "-- never bare generic praise: no unsupported 'beautiful/amazing/emotional/epic/cinematic/powerful/soaring'; "
    "at most one such word and only when a concrete mechanism in the caption justifies it, "
    "(6) one arrangement arc clause (start -> turn -> end), "
    "(7) exactly one production cue (e.g. 'warm tape saturation, dry close vocal'). "
    "Optional: end with ONE tempo number only if a BPM hint is given in the user prompt, "
    "and then exactly that number, at most once. "
    "No negative lists: never write 'no singing', 'no rap', 'no autotune' etc.; the ONLY allowed "
    "negation is 'instrumental, no vocals' for instrumental tracks, which then contain no vocal words at all. "
    "lyrics (vocal songs only): structured with [Intro], [Verse], [Chorus], [Bridge], [Outro] "
    "tags on their own lines, strictly in the target language. "
    "Write the chorus ONCE in full and repeat it VERBATIM (identical words and line breaks) at every "
    "return -- never write a variant chorus. Keep lines short and singable (see the duration budgets "
    "in the user prompt); normal capitalisation, minimal punctuation, no explanations or meta/genre "
    "words inside sung lines. title: short song title in the language of the lyrics "
    "(English for instrumental)."
)


def _duration_budget_note(duration_sec, lang: str) -> str:
    """Duration-aware structure/syllable budget line for the user prompt (research 03 S12)."""
    if lang == "instrumental":
        return ""
    d = _coerce_positive_number(duration_sec)
    if d is None or d > 135:
        # Default/unknown duration follows the compact ~2-3 minute (120s) form.
        bucket = "120 s" if d is None or d <= 135 else None
    else:
        bucket = None
    if bucket is None:
        if d <= 70:
            bucket = "60 s"
        elif d <= 105:
            bucket = "90 s"
        elif d <= 165:
            bucket = "150 s"
        elif d <= 210:
            bucket = "180 s"
        else:
            bucket = "240 s"
    table = {
        "60 s": ("Intro(tag) Verse8 Pre4 Chorus4-6 Outro2", "14-18 written lines", "120-160", "130-175"),
        "90 s": ("Intro2 Verse8 Pre4 Chorus4-6 Outro2", "20-26 written lines", "185-250", "200-270"),
        "120 s": ("Intro Verse8 Pre4 Chorus Verse(4-8 short) Chorus Outro", "32-42 written lines", "290-390", "320-430"),
        "150 s": ("Intro Verse8 Pre4 Chorus Verse8 Chorus Bridge4 FinalChorus Outro", "38-50 written lines", "350-465", "385-515"),
        "180 s": ("Intro Verse8 Pre4 Chorus Verse8 Chorus Bridge4 FinalChorus Outro (+1 tag-only break)", "44-58 written lines", "410-540", "450-600"),
        "240 s": ("180 s form + extra Verse or 2nd bridge, chorus x3", "58-74 written lines", "550-720", "600-800"),
    }
    structure, lines_note, ru_syll, en_syll = table[bucket]
    if lang == "ru":
        per_line = ("RU lines: count syllables by vowels; verse 7-9 syllables/line (5-6 words), "
                    "chorus <=9 syllables/line (4-5 words) and the shortest section; "
                    "stressed open-vowel line endings; no 3+ consonant clusters in hooks; "
                    "one consistent yo-spelling.")
        total = f"Total RU syllables: {ru_syll}."
    elif lang == "en":
        per_line = ("EN lines: verse 7-10 syllables/line, chorus 5-10 (short last line) and the "
                    "shortest section; stressed syllables on beats; no numbers or heteronyms in hooks.")
        total = f"Total EN syllables: {en_syll}."
    else:
        return ""
    return (f"Duration ~{bucket}: write EXACTLY this structure: {structure} ({lines_note}). "
            f"{total} {per_line} Lines inside a section within +-2 syllables of each other. "
            "Repeat the chorus VERBATIM (identical words and line breaks) at every return.")


def _user_prompt(*, goal_label: str, genre_label_en: str, lang: str,
                 vocal_gender: str | None, goal_id: str,
                 duration_sec=None, bpm_hint=None) -> str:
    mood, tempo = _goal_hint(goal_id)
    vocal = _vocal_desc(lang, vocal_gender)
    bpm = _coerce_positive_number(bpm_hint)
    if bpm is not None:
        bpm_text = format(bpm, "g")
        tempo_clean = re.sub(r",?\s*\d+(?:\.\d+)?\s*BPM", "", tempo).strip().rstrip(",")
        tempo_part = f"{tempo_clean}, {bpm_text} BPM" if tempo_clean else f"{bpm_text} BPM"
        bpm_line = (f"BPM hint: {bpm_text} BPM - mention this tempo number at most once "
                    "in caption, never any other BPM/tempo number.")
    else:
        tempo_part = tempo
        bpm_line = ("No BPM hint: if you put a tempo number in caption use only the goal "
                    "tempo above, at most once.")
    if lang == "ru":
        lang_line = "Lyrics language: Russian only (every line in Russian)."
    elif lang == "en":
        lang_line = "Lyrics language: English only (every line in English)."
    else:
        lang_line = 'No lyrics: set "lyrics" to an empty string (instrumental track).'
    lines = [
        f"Goal: {goal_label} ({mood}; {tempo_part}).",
        f"Genre: {genre_label_en} ({vocal}).",
        lang_line,
        bpm_line,
    ]
    note = _duration_budget_note(duration_sec, lang)
    if note:
        lines.append(note)
    lines.append('Return JSON: {"title": ..., "caption": "English tags only", "lyrics": ...}.')
    return "\n".join(lines)


# --------------------------------------------------------------------------- HTTP
def _call_chat(api_key: str, *, goal_id: str, goal_label: str, genre_label_en: str,
               lang: str, vocal_gender: str | None,
               duration_sec=None, bpm_hint=None) -> dict:
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _user_prompt(
                goal_label=goal_label, genre_label_en=genre_label_en, lang=lang,
                vocal_gender=vocal_gender, goal_id=goal_id,
                duration_sec=duration_sec, bpm_hint=bpm_hint)},
        ],
        "temperature": 0.85,
        "max_tokens": _max_tokens_for_duration(duration_sec),
    }
    data = json.dumps(body).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        req = urllib.request.Request(
            CHAT_URL, data=data, method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return _parse_response(payload)
        except urllib.error.HTTPError as exc:
            detail = _error_detail(exc)
            if exc.code == 429 or exc.code >= 500:
                last_error = NeuralDeepError(
                    f"NeuralDeep HTTP {exc.code} (attempt {attempt + 1}/{MAX_ATTEMPTS}): {detail}")
                _sleep_backoff(attempt, exc)
                continue
            raise NeuralDeepError(f"NeuralDeep HTTP {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = NeuralDeepError(
                f"NeuralDeep request failed (attempt {attempt + 1}/{MAX_ATTEMPTS}): {exc!r}")
            _sleep_backoff(attempt, None)
    raise last_error or NeuralDeepError("NeuralDeep request failed")


def _sleep_backoff(attempt: int, exc: urllib.error.HTTPError | None) -> None:
    if attempt >= MAX_ATTEMPTS - 1:
        return
    delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
    if exc is not None:  # honour Retry-After when it is sane
        try:
            retry_after = float(exc.headers.get("Retry-After", "") or 0)
        except ValueError:
            retry_after = 0.0
        if 0 < retry_after <= 60:
            delay = retry_after
    time.sleep(delay)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")[:300]
    except Exception:
        return ""
    try:
        parsed = json.loads(raw)
        err = parsed.get("error") or {}
        msg = err.get("message") or parsed.get("detail") or raw
        return str(msg)[:300]
    except (ValueError, AttributeError):
        return raw


def _content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # tolerate OpenAI-style part lists
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return "" if content is None else str(content)


def _extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        obj = json.loads(text[start:end + 1])
        if isinstance(obj, dict):
            return obj
    raise NeuralDeepError("NeuralDeep response is not a JSON object")


def _parse_response(payload: dict) -> dict:
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise NeuralDeepError(f"NeuralDeep response has no choices[0].message: {exc!r}") from None
    obj = _extract_json(_content_to_text(content))
    title = str(obj.get("title") or "").strip()
    caption = " ".join(str(obj.get("caption") or "").split()).strip()
    lyrics = str(obj.get("lyrics") or "").strip().replace("\\r\\n", "\n").replace("\\n", "\n")
    if not title or not caption:
        raise NeuralDeepError("NeuralDeep response missing title/caption")
    return {"title": title, "caption": caption, "lyrics": lyrics}


# --------------------------------------------------------------------------- fallback
# Local templates per genre (matched on genre_id fallbacks + label keywords).
_TITLES_EN = [
    "Neon Horizon", "Golden Hour Drive", "Midnight Signal", "Paper Sky",
    "Electric Bloom", "Slow Motion City", "Velvet Thunder", "Afterglow",
    "Northern Lights", "Summer Static",
]
_TITLES_RU = [
    "Неоновый горизонт", "Золотой час", "Сигнал полуночи", "Бумажное небо",
    "Электрический рассвет", "Медленный город", "Бархатный гром", "Северное сияние",
    "Летняя статика", "Тёплый ветер",
]
_LINES_EN = {
    "general": [
        "we chase the light down an endless road",
        "every heartbeat finds its rhythm here",
        "sing it loud until the morning comes",
        "hold on tight, we are almost home",
        "stars above are writing our story",
        "turn it up and let the feeling flow",
    ],
    "pop": [
        "dancing through the city lights tonight",
        "your smile makes the whole world bright",
        "we could run away and never look back",
        "every moment with you feels right",
    ],
    "rock": [
        "breaking walls with every single scream",
        "fire in our veins, lightning in our eyes",
        "we were born to shake the ground",
        "no one stops the storm we bring",
    ],
    "electronic": [
        "pulse of the night in neon and chrome",
        "losing myself in the electric glow",
        "bassline rising like a heartbeat sound",
        "we fade into the endless now",
    ],
    "lofi": [
        "rain on the window, coffee going cold",
        "soft piano playing stories untold",
        "slow days drifting like a lazy stream",
        "quiet evenings feel like a dream",
    ],
    "jazz": [
        "blue notes dancing through the smoky air",
        "saxophone whispering secrets everywhere",
        "moonlight swings in a velvet tune",
        "time moves slow under a paper moon",
    ],
    "classical": [
        "strings awaken in the morning light",
        "melodies rising gentle and bright",
        "every note a prayer in the air",
        "graceful harmonies everywhere",
    ],
    "chanson": [
        "a lonely streetlight hums a tired tune",
        "old guitars cry beneath the moon",
        "we promised love and broke it soon",
        "smoke and memories fill the room",
    ],
}
_LINES_RU = {
    "general": [
        "мы ловим свет на дороге без конца",
        "каждое сердце находит свой ритм",
        "пой громче, пока не придёт рассвет",
        "держи меня крепче — мы почти дома",
        "звёзды над нами пишут нашу историю",
        "включи погромче и отпусти чувства",
    ],
    "pop": [
        "танцуем под огни ночного города",
        "твоя улыбка освещает весь мир",
        "мы могли бы убежать и не оглянуться",
        "каждое мгновенье с тобой — правильно",
    ],
    "rock": [
        "ломаем стены каждым криком ввысь",
        "огонь в крови, молния в глазах",
        "мы рождены, чтобы трясти землю",
        "никто не остановит нашу бурю",
    ],
    "electronic": [
        "пульс ночи в неоне и хроме",
        "теряюсь в электрическом свечении",
        "бас поднимается, как сердцебиение",
        "мы растворяемся в бесконечности",
    ],
    "lofi": [
        "дождь стучит в окно, кофе остывает",
        "тихий рояль играет нерассказанные истории",
        "медленные дни текут, как ленивая река",
        "тихие вечера похожи на сон",
    ],
    "jazz": [
        "синие ноты кружат в дымном воздухе",
        "саксофон шепчет секреты повсюду",
        "лунный свет качается в бархатной мелодии",
        "время идёт медленно под бумажной луной",
    ],
    "classical": [
        "струны просыпаются в утреннем свете",
        "мелодии поднимаются нежно и ясно",
        "каждая нота — молитва в воздухе",
        "изящные гармонии повсюду",
    ],
    "chanson": [
        "одинокий фонарь мурлычет усталую мелодию",
        "старые гитары плачут под луной",
        "мы обещали любовь и скоро нарушили слово",
        "дым и воспоминания наполняют комнату",
    ],
}
_GENRE_KEYS = ("pop", "rock", "electronic", "lofi", "jazz", "classical", "chanson")


def _genre_key(genre_id: str, genre_label_en: str, genre_label_ru: str) -> str:
    haystack = f"{genre_id} {genre_label_en} {genre_label_ru}".lower()
    for key in _GENRE_KEYS:
        if key in haystack:
            return key
    if any(w in haystack for w in ("шансон", "chanson", "bard", "авторск")):
        return "chanson"
    if any(w in haystack for w in ("классич", "classical", "orchestr", "симфон")):
        return "classical"
    if any(w in haystack for w in ("джаз", "jazz", "блюз", "blues")):
        return "jazz"
    if any(w in haystack for w in ("lo-fi", "lofi", "чилау", "chill", "эмбиент", "ambient")):
        return "lofi"
    if any(w in haystack for w in ("электро", "electronic", "данс", "dance", "edm", "house", "techno", "синт")):
        return "electronic"
    if any(w in haystack for w in ("рок", "rock", "метал", "metal")):
        return "rock"
    if any(w in haystack for w in ("поп", "pop")):
        return "pop"
    return "general"


def _fallback_lyrics(lang: str, key: str, rng: random.Random, duration_sec=None) -> str:
    if lang == "instrumental":
        return ""
    lines = (_LINES_RU if lang == "ru" else _LINES_EN)
    pool = lines.get(key) or lines["general"]
    general = lines["general"]
    both = pool + general
    rng.shuffle(both)
    pick = both[:8]
    verse, chorus = pick[:4], pick[4:8] or pick[:4]
    bridge = (pool + general)[:4]
    # Hook title line is handled by caller-independent generic closing lines.
    outro = (general[:2]) if lang == "en" else (general[:2])
    d = _coerce_positive_number(duration_sec)
    sections = [
        "[Intro]", *(verse[:2]),
        "", "[Verse]", *verse,
        "", "[Chorus]", *chorus,
    ]
    if d is not None and d > 120:
        # Long form: repeat the chorus block verbatim a second time (same lines).
        sections += ["", "[Chorus]", *chorus]
    sections += [
        "", "[Bridge]", *bridge,
        "", "[Outro]", *outro,
    ]
    return "\n".join(sections)


def generate_fallback(*, goal_id, goal_label, genre_id, genre_label_ru,
                      genre_label_en, lang, vocal_gender=None, duration_sec=None) -> dict:
    """Fully offline song idea from local templates (same shape as generate_idea)."""
    if lang not in ("ru", "en", "instrumental"):
        raise ValueError(f"lang must be 'ru' | 'en' | 'instrumental', got {lang!r}")
    rng = random.Random(f"{genre_id}|{lang}|{goal_id}|{vocal_gender or ''}")
    key = _genre_key(genre_id, genre_label_en, genre_label_ru)
    mood, tempo = _goal_hint(goal_id)
    vocal = _vocal_desc(lang, vocal_gender)
    genre_en = (genre_label_en or genre_id or "music").strip()
    caption = f"{genre_en}, {mood}, {tempo}, {vocal}"
    if lang == "ru":
        title = rng.choice(_TITLES_RU)
    else:  # en + instrumental titles are English
        title = rng.choice(_TITLES_EN)
    return {
        "title": title,
        "caption": caption,
        "lyrics": _fallback_lyrics(lang, key, rng, duration_sec=duration_sec),
        "language": lang,
        "source": "fallback",
    }


# --------------------------------------------------------------------------- entry point
_INSTRUMENTAL_RUN_RE = re.compile(
    r"\b(?:instrumental|no\s+vocals?|no\s+singing)"
    r"(?:\s*,\s*(?:instrumental|no\s+vocals?|no\s+singing))*\b",
    re.IGNORECASE,
)
_VOCAL_SLOT_RE = re.compile(
    r"\b(?:female|male)\b[^,.;\n]{0,30}?"
    r"\b(?:vocals?|vocal|alto|tenor|baritone|soprano|mezzo[-\s]?soprano|contralto|countertenor)\b"
    r"|\b(?:vocals?|vocal)\b[^,.;\n]{0,30}?\b(?:female|male|alto|tenor|baritone|soprano)\b"
    r"|\b(?:breathy|raspy|belted|whispered)\b[^,.;\n]{0,30}?"
    r"\b(?:vocals?|vocal|alto|tenor|baritone|soprano)\b"
    r"|\b(?:russian|english)\b[^,.;\n]{0,30}?"
    r"\b(?:vocals?|vocal|alto|tenor|baritone|soprano)\b"
    r"|\b(?:alto|tenor|baritone|soprano)\b[^,.;\n]{0,20}?\b(?:vocals?|vocal)\b",
    re.IGNORECASE,
)


def _ensure_vocal_tag(caption: str, lang: str, vocal_gender: str | None) -> str:
    """Guarantee exactly one vocal/instrumental slot in caption.

    Vocal: a rich slot (gender/register/language/manner + vocals/alto/tenor/...)
    is detected by regex and left untouched -- appending the canonical phrase
    would duplicate the slot. Only when no slot is present is the canonical
    phrase appended.
    Instrumental: every variant run normalises to exactly
    'instrumental, no vocals' (appended only when absent).
    """
    clean = caption.strip().rstrip(".").strip()
    if lang == "instrumental":
        cleaned = _INSTRUMENTAL_RUN_RE.sub("instrumental, no vocals", clean)
        cleaned = re.sub(r"(?:,\s*instrumental,\s*no\s+vocals){2,}",
                         ", instrumental, no vocals", cleaned, flags=re.IGNORECASE)
        cleaned = cleaned.strip().rstrip(",").strip()
        if "instrumental, no vocals" not in cleaned.lower():
            cleaned = f"{cleaned}, instrumental, no vocals" if cleaned else "instrumental, no vocals"
        return cleaned
    if _VOCAL_SLOT_RE.search(clean):
        return clean
    canonical = _vocal_desc(lang, vocal_gender)
    if canonical.lower() in clean.lower():
        return clean
    return f"{clean}, {canonical}" if clean else canonical


def generate_idea(*, goal_id, goal_label, genre_id, genre_label_ru, genre_label_en,
                  lang, vocal_gender=None, duration_sec=None, bpm_hint=None) -> dict:
    """Generate a song idea via NeuralDeep; on ANY API failure return offline fallback.

    lang: "ru" | "en" | "instrumental" (validated; ValueError otherwise).
    Result keys: title, caption, lyrics, language, source
    ("neuraldeep" on API success, "fallback" otherwise).
    """
    if lang not in ("ru", "en", "instrumental"):
        raise ValueError(f"lang must be 'ru' | 'en' | 'instrumental', got {lang!r}")
    fallback_kwargs = dict(
        goal_id=goal_id, goal_label=goal_label, genre_id=genre_id,
        genre_label_ru=genre_label_ru, genre_label_en=genre_label_en,
        lang=lang, vocal_gender=vocal_gender, duration_sec=duration_sec,
    )
    api_key = load_key()
    if not api_key:
        return generate_fallback(**fallback_kwargs)
    try:
        parsed = _call_chat(
            api_key, goal_id=goal_id, goal_label=goal_label,
            genre_label_en=genre_label_en, lang=lang, vocal_gender=vocal_gender,
            duration_sec=duration_sec, bpm_hint=bpm_hint,
        )
    except NeuralDeepError:
        return generate_fallback(**fallback_kwargs)
    return {
        "title": parsed["title"],
        "caption": _ensure_vocal_tag(parsed["caption"], lang, vocal_gender),
        "lyrics": "" if lang == "instrumental" else parsed["lyrics"],
        "language": lang,
        "source": "neuraldeep",
    }
