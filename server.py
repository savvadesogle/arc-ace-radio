#!/usr/bin/env python3
"""«Нейро радио» backend — producer ahead-of-playback + radio API.

Stdlib only. Serves the static front (index.html / app.js / styles.css /
presets.js), exposes the frozen radio contract (/api/presets,
/api/radio/state, /api/radio/mode, /api/radio/played, /audio/<id>.wav),
proxies /api/ace/* to the local AceMusic backend, and runs a background
producer thread that pre-generates tracks on the GPU (AceMusic on
127.0.0.1:23765) keeping `buffer` finished WAVs ready.

NeuralDeep idea generation is used *only* from here (ace-radio/server.py via
ace-radio/neuraldeep.py, key in ace-radio/.env) and is imported defensively:
if neuraldeep.py is missing/broken the server still starts and uses an
internal fallback caption/lyrics generator.

Run:  python server.py            (port $RADIO_PORT or 23800, bind 127.0.0.1)
Stop: Ctrl+C in its console, or  Stop-Process -Id <pid>
"""

import datetime
import copy
import ctypes
import json
import mimetypes
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Physical GPU map (DO NOT "fix" indices — Vulkan and XPU numbering differ):
#   A770 UUID …8500 = Vulkan0 = xpu:1 (with monitor)
#   A770 UUID …0500 = Vulkan1 = xpu:0 (no monitor)
# Inside EACH AceMusic process the Vulkan/XPU pair must match by UUID:
#   pool0/23765 (Vulkan1, no monitor): GGML_VK_VISIBLE_DEVICES=1 + --audio-device xpu:0
#   pool1/23766 (Vulkan0, monitor):    GGML_VK_VISIBLE_DEVICES=0 + --audio-device xpu:1
# Mixing GGML=0 with default audio xpu:0 splits LM and audio across cards.

# AceMusic pool. Default: two local backends (23765 = Vulkan1/A770-2 primary,
# 23766 = Vulkan0/A770-1 secondary). Override with ACE_POOL (comma-separated
# URLs) or a single ACE_BASE. Proxy /api/ace/* always goes to pool[0].
PORT_LABELS = {23765: "Vulkan1 · A770-2", 23766: "Vulkan0 · A770-1"}


def _parse_pools():
    raw = os.environ.get("ACE_POOL") or os.environ.get("ACE_BASE") \
        or "http://127.0.0.1:23765,http://127.0.0.1:23766"
    pools, seen = [], set()
    for part in raw.split(","):
        url = part.strip().rstrip("/")
        if not url or url in seen:
            continue
        seen.add(url)
        parsed = urllib.parse.urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        pools.append({
            "id": f"pool-{port}",
            "label": PORT_LABELS.get(port, f"ACE {parsed.hostname or url}:{port}"),
            "url": url,
            "port": port,
        })
    return pools or [{"id": "pool-23765", "label": PORT_LABELS[23765],
                      "url": "http://127.0.0.1:23765", "port": 23765}]


ACE_POOLS = _parse_pools()
ACE_BASE = ACE_POOLS[0]["url"]  # primary pool (proxy target, legacy name)
PORT_ENV = int(os.environ.get("RADIO_PORT", "23800"))

# ------------------------------------------------------------ tracks storage --
# Mutable tracks directory. Priority: settings.tracks_dir > settings.tracks_drive
# (=> <drive>:\ACE-Radio-Tracks) > env TRACKS_DIR > <ace-radio>/tracks.
# All consumers MUST call get_tracks_dir() so an in-flight download lands in
# the NEW directory after a mid-generation switch.
_storage_lock = threading.Lock()


def _is_unc_path(p):
    return isinstance(p, str) and (p.startswith("\\\\") or p.startswith("//"))


def _drive_letter(path):
    drive = os.path.splitdrive(os.path.normpath(path))[0]
    return drive[:1].upper() if drive else ""


def _fixed_drive_letters():
    """Letters of local FIXED drives (Windows DRIVE_FIXED=3)."""
    letters = []
    try:
        gdt = ctypes.windll.kernel32.GetDriveTypeW
        for i in range(26):
            letter = chr(ord("A") + i)
            if gdt(f"{letter}:\\") == 3:
                letters.append(letter)
    except Exception:
        letters = []
    if not letters:
        cur = _drive_letter(os.environ.get("TRACKS_DIR") or BASE_DIR)
        letters = [cur] if cur else ["C"]
    return letters


def _validate_tracks_path(path):
    """Validate an absolute LOCAL path on an allowed fixed drive.

    Returns (normalized_path, error). error is None on success.
    """
    if not isinstance(path, str) or not path.strip():
        return None, "tracks_dir must be a non-empty absolute local path"
    p = path.strip()
    if _is_unc_path(p):
        return None, "UNC paths are not allowed for tracks_dir"
    if not os.path.isabs(p):
        return None, "tracks_dir must be an absolute path"
    norm = os.path.normpath(p)
    letter = _drive_letter(norm)
    if not letter:
        return None, "tracks_dir must be on a local drive (e.g. E:\\...)"
    if letter not in _fixed_drive_letters():
        return None, f"drive {letter}: is not an allowed local fixed disk"
    return norm, None


def _ensure_writable_dir(path):
    os.makedirs(path, exist_ok=True)
    probe = os.path.join(path, ".radio_write_test.tmp")
    with open(probe, "wb") as f:
        f.write(b"ok")
    os.remove(probe)


def _initial_tracks_dir():
    env = os.environ.get("TRACKS_DIR")
    if env:
        norm, err = _validate_tracks_path(env)
        if not err:
            return norm
        print(f"[storage] env TRACKS_DIR ignored ({err}); using default", flush=True)
    return os.path.join(BASE_DIR, "tracks")


_current_tracks_dir = _initial_tracks_dir()
_prev_tracks_dir = None
os.makedirs(_current_tracks_dir, exist_ok=True)


def get_tracks_dir():
    with _storage_lock:
        return _current_tracks_dir


def get_prev_tracks_dir():
    with _storage_lock:
        return _prev_tracks_dir


def _resolve_storage_choice(settings):
    """Resolve settings.tracks_dir / tracks_drive to a validated path.

    Returns (path_or_None, error_or_None). (None, None) = no storage fields.
    """
    if not isinstance(settings, dict):
        return None, None
    td = settings.get("tracks_dir")
    if isinstance(td, str) and td.strip():
        return _validate_tracks_path(td)
    if td is not None and not isinstance(td, str):
        return None, "tracks_dir must be a string path"
    drv = settings.get("tracks_drive")
    if drv is None:
        return None, None
    if not isinstance(drv, str):
        return None, "tracks_drive must be a string like 'E:'"
    m = re.match(r"^([A-Za-z]):\\?$", drv.strip())
    if not m:
        return None, "tracks_drive must look like 'E:'"
    letter = m.group(1).upper()
    if letter not in _fixed_drive_letters():
        return None, f"drive {letter}: is not an allowed local fixed disk"
    return f"{letter}:\\ACE-Radio-Tracks", None


def set_tracks_dir(new_dir):
    """Switch the active tracks directory, migrating existing WAVs.

    Creates + probes the new dir, switches the global, then copies every
    *.wav old->new (verify size) and deletes the original only on success.
    Same directory = no-op. Returns (ok, error).
    """
    global _current_tracks_dir, _prev_tracks_dir
    norm, err = _validate_tracks_path(new_dir)
    if err:
        return False, err
    with _storage_lock:
        if os.path.normcase(norm) == os.path.normcase(_current_tracks_dir):
            try:
                _ensure_writable_dir(norm)
            except Exception as e:
                return False, "tracks_dir not writable"
            return True, None
        try:
            _ensure_writable_dir(norm)
        except Exception as e:
            return False, "tracks_dir not writable"
        old = _current_tracks_dir
        _prev_tracks_dir = old
        _current_tracks_dir = norm
    # Migrate outside the lock so downloads/prune keep flowing into the new dir.
    try:
        names = [f for f in os.listdir(old) if f.lower().endswith(".wav")]
    except Exception:
        names = []
    moved = 0
    for name in names:
        src = os.path.join(old, name)
        dst = os.path.join(norm, name)
        try:
            if os.path.normcase(src) == os.path.normcase(dst):
                continue
            shutil.copy2(src, dst)
            if os.path.getsize(src) != os.path.getsize(dst):
                raise IOError(f"size mismatch migrating {name}")
            os.remove(src)
            moved += 1
        except Exception as e:
            print(f"[storage] migrate {name} failed ({type(e).__name__}); original kept", flush=True)
    print(f"[storage] tracks_dir switched {old} -> {norm} (migrated {moved} wav)", flush=True)
    return True, None


def storage_drives_list():
    """Fixed local drives for GET /api/presets storage.drives."""
    current = _drive_letter(get_tracks_dir())
    out = []
    for letter in _fixed_drive_letters():
        root = f"{letter}:\\"
        try:
            usage = shutil.disk_usage(root)
            free_gib = round(usage.free / (1024 ** 3), 2)
            used_gib = round(usage.used / (1024 ** 3), 2)
        except Exception:
            free_gib = used_gib = 0.0
        out.append({
            "drive": f"{letter}:",
            "root": root,
            "free_gib": free_gib,
            "used_gib": used_gib,
            "is_default": letter == current,
        })
    return out


def storage_state():
    """GET /api/radio/state storage block: {tracks_dir, drive, free_gib}."""
    td = get_tracks_dir()
    try:
        free_gib = round(shutil.disk_usage(td).free / (1024 ** 3), 2)
    except Exception:
        free_gib = 0.0
    return {"tracks_dir": td, "drive": f"{_drive_letter(td)}:", "free_gib": free_gib}


def storage_presets():
    """GET /api/presets storage block."""
    return {"default_tracks_dir": get_tracks_dir(), "drives": storage_drives_list()}

# --- Managed secondary (turbo) lifecycle -----------------------------------
# GPU UUID pairs (never mix Vulkan/XPU indices):
#   A770 UUID ...0500 = Vulkan1 = xpu:0 (no monitor) -> pool0 23765: GGML=1 + xpu:0 (external, launcher-owned)
#   A770 UUID ...8500 = Vulkan0 = xpu:1 (monitor)    -> pool1 23766: GGML=0 + xpu:1 (radio-owned, spawn only when turbo=true)
SECONDARY_PORT = ACE_POOLS[1]["port"] if len(ACE_POOLS) > 1 else 23766
ACE_EXE = os.environ.get("ACE_EXE", r"C:\Users\uuk\AppData\Local\ACE Music\acemusic.exe")
ACE_PYTHON = os.environ.get("ACE_PYTHON", r"C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Scripts\python.exe")
ACE_MODELS = os.environ.get("ACE_MODELS", r"C:\Users\uuk\.local\share\acemusic\models")
ACE2_OUT = os.path.join(BASE_DIR, "ace2-outputs")
_sec_lock = threading.Lock()
_sec = {"proc": None, "pid": None, "managed": False, "status": "stopped", "attempts": 0, "log_fh": None}

def secondary_status():
    with _sec_lock:
        return dict(_sec)

def _sec_set(**kw):
    with _sec_lock:
        _sec.update(kw)

def _pool_info_ok(pool):
    try:
        st, _ = _ace_json("GET", "/api/info", timeout=3, base=pool.get("url"))
        return st == 200
    except Exception:
        return False

def _port_listening(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        s.close()

def ensure_secondary_async():
    threading.Thread(target=_ensure_secondary, name="ensure-secondary", daemon=True).start()

def _ensure_secondary():
    if len(ACE_POOLS) < 2:
        return
    pool = ACE_POOLS[1]
    with _sec_lock:
        if _sec["status"] in ("starting", "ready", "external"):
            return
        _sec["status"] = "starting"
    try:
        if _pool_info_ok(pool):
            _sec_set(managed=False, status="external", pid=None)
            _log(f"[turbo] secondary :{SECONDARY_PORT} already up (external, managed=False); will not kill it")
            return
        if _port_listening(SECONDARY_PORT):
            _sec_set(managed=False, status="external", pid=None)
            _log(f"[turbo] secondary :{SECONDARY_PORT} busy by foreign process -> external (managed=False)")
            return
        logs = os.path.join(ACE2_OUT, "logs")
        os.makedirs(logs, exist_ok=True)
        log_path = os.path.join(logs, "acemusic-23766.log")
        fh = open(log_path, "ab")
        env = dict(
            os.environ,
            GGML_VK_VISIBLE_DEVICES="0",
            ACEMUSIC_PYTHON=ACE_PYTHON,
            # Cap CPU thread pools before AceMusic starts (36 threads per GPU worker).
            OMP_WAIT_POLICY="PASSIVE",
            OMP_NUM_THREADS="36",
            MKL_NUM_THREADS="36",
        )
        args = [ACE_EXE, "serve", "--port", str(SECONDARY_PORT), "--backend", "pytorch", "--lm-backend", "cpp", "--bits", "4", "--models", ACE_MODELS, "--audio-device", "xpu:1", "--out", ACE2_OUT]
        proc = subprocess.Popen(args, stdout=fh, stderr=subprocess.STDOUT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _sec_set(proc=proc, pid=proc.pid, managed=True, status="starting", log_fh=fh, attempts=_sec.get("attempts", 0) + 1)
        _log(f"[turbo] spawned owned secondary pid={proc.pid} port={SECONDARY_PORT} GGML=0 xpu:1 log={log_path}")
        deadline = time.time() + 180
        while time.time() < deadline:
            if proc.poll() is not None:
                _sec_set(status="down", proc=None, pid=None)
                _log(f"[turbo] owned secondary exited early rc={proc.returncode}")
                return
            if _pool_info_ok(pool):
                _sec_set(status="ready")
                _log("[turbo] secondary ready")
                STATE.wake.set()
                return
            time.sleep(3)
        _sec_set(status="down")
        _log("[turbo] secondary readiness timeout (180s) -> down")
    except Exception as e:
        _sec_set(status="down")
        _log(f"[turbo] ensure_secondary failed ({type(e).__name__})")

def stop_secondary(reason="turbo-off"):
    with _sec_lock:
        proc, pid, managed = _sec.get("proc"), _sec.get("pid"), _sec.get("managed")
        fh = _sec.get("log_fh")
        _sec.update({"proc": None, "pid": None, "managed": False, "status": "stopped", "log_fh": None, "attempts": 0})
    if managed and pid:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _log(f"[turbo] stopped owned secondary pid={pid} ({reason})")
        except Exception as e:
            _log(f"[turbo] taskkill owned secondary failed ({type(e).__name__})")
    elif not managed:
        _log(f"[turbo] secondary is external/not-owned; not killing ({reason})")
    if fh:
        try: fh.close()
        except Exception: pass
    STATE.wake.set()

def normalize_sampler(v):
    s = str(v).strip().lower() if v is not None else ""
    return s if s in {"ab3", "midpoint", "euler16", "euler", "euler50"} else "ab3"

SETTLED_STATUSES = {"complete", "paused", "stopped", "failed"}
TRACK_TIMEOUT_SEC = 25 * 60          # per-track generation timeout (25 min)
POLL_INTERVAL_SEC = 0.7
ERROR_PAUSE_SEC = 5
MAX_PLAYED_KEPT = 30                 # cleanup trigger: played > 30 or files > ~30
MAX_FILES_KEPT = 30
HISTORY_KEEP = 60                    # in-memory history cap (records only, files pruned)

# ---------------------------------------------------------------- NeuralDeep --
# Imported defensively. Only this server calls it (and only via neuraldeep.py).
try:
    import neuraldeep as _neuraldeep  # noqa: E402
    NEURALDEEP_OK = True
except Exception as _e:  # pragma: no cover - depends on agent A's file
    _neuraldeep = None
    NEURALDEEP_OK = False
    print(f"[neuraldeep] import failed ({type(_e).__name__}); using internal fallback generator",
          flush=True)


_SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{4,}")


def _mask_secrets(text):
    return _SECRET_RE.sub("sk-***", str(text))


def _safe_error_text(e):
    return _mask_secrets(e)[:300]


def _log(msg):
    msg = _mask_secrets(msg)
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    try:
        print(f"[{ts}] {msg}", flush=True)
    except (UnicodeEncodeError, UnicodeError):
        safe = str(msg).encode("utf-8", "backslashreplace").decode("ascii", "backslashreplace")
        print(f"[{ts}] {safe}", flush=True)


# ------------------------------------------------------------------- presets --
sys.path.insert(0, BASE_DIR)
try:
    import presets as P
except Exception as _e:  # should not happen; keep server bootable anyway
    print(f"[presets] import failed ({type(_e).__name__})", flush=True)
    raise

# ------------------------------------------------------------ AceMusic HTTP --

def _ace_request(method, path, body=None, timeout=30, base=None):
    """One HTTP call to an AceMusic backend. Returns (status, bytes).

    `base` defaults to the primary pool (pool[0]).
    """
    url = (base or ACE_BASE) + path
    data = None
    headers = {}
    if body is not None:
        data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() if hasattr(e, "read") else b""
    except Exception:
        raise


def _ace_json(method, path, body=None, timeout=30, base=None):
    status, raw = _ace_request(method, path, body, timeout, base=base)
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except Exception:
        return status, {}


# ------------------------------------------------------------- idea fallback --

def fallback_idea(goal, genre, lang, vocal_gender):
    """Internal caption/lyrics when NeuralDeep is unavailable.

    Lyrics stay empty for vocal tracks on purpose: a half-baked template
    produces crooked text. The caption carries all musical direction, and
    AceMusic still writes its own lyrics from the caption/genre/lang.
    """
    energy = goal.get("energy_en", "")
    tags = genre.get("caption_tags", "")
    parts = [p for p in (energy, tags) if p]
    lang_hint = {"ru": "Russian language", "en": "English language",
                 "instrumental": "instrumental, no vocals"}.get(lang, "")
    if lang_hint:
        parts.append(lang_hint)
    if lang != "instrumental" and vocal_gender:
        parts.append(f"{vocal_gender} vocal" if vocal_gender == "female"
                     else f"{vocal_gender} vocal")
    caption = ", ".join(parts).strip(", ")
    title = f"{genre.get('label', genre.get('id', ''))} · {_fallback_phrase()}"
    return {"title": title, "caption": caption, "lyrics": "",
            "language": lang, "source": "fallback"}


def _fallback_phrase():
    return random.choice(P.TITLE_FALLBACK_PHRASES)


def build_idea(goal_id, genre_id, lang, vocal_gender, duration_sec=None, bpm_hint=None):
    """Ask NeuralDeep (if present), else the fallback. Never raises."""
    goal = P.GOAL_BY_ID.get(goal_id, P.GOAL_BY_ID["mix"])
    genre = P.GENRE_BY_ID.get(genre_id, P.GENRES[0])
    if NEURALDEEP_OK and _neuraldeep is not None:
        try:
            _nd_kwargs = {}
            if duration_sec is not None:
                _nd_kwargs["duration_sec"] = duration_sec
            if bpm_hint is not None:
                _nd_kwargs["bpm_hint"] = bpm_hint
            try:
                idea = _neuraldeep.generate_idea(
                    goal_id=goal_id,
                    goal_label=goal.get("label", goal_id),
                    genre_id=genre_id,
                    genre_label_ru=genre.get("label", genre_id),
                    genre_label_en=genre.get("label_en", genre_id),
                    lang=lang,
                    vocal_gender=vocal_gender,
                    **_nd_kwargs,
                )
            except TypeError:
                # Old neuraldeep signature without duration_sec/bpm_hint.
                idea = _neuraldeep.generate_idea(
                    goal_id=goal_id,
                    goal_label=goal.get("label", goal_id),
                    genre_id=genre_id,
                    genre_label_ru=genre.get("label", genre_id),
                    genre_label_en=genre.get("label_en", genre_id),
                    lang=lang,
                    vocal_gender=vocal_gender,
                )
            if isinstance(idea, dict) and idea.get("caption"):
                idea.setdefault("source", "neuraldeep")
                idea.setdefault("language", lang)
                return idea
            _log("[neuraldeep] returned no caption; falling back")
        except Exception as e:
            _log(f"[neuraldeep] generate_idea failed ({type(e).__name__}); falling back")
    return fallback_idea(goal, genre, lang, vocal_gender)


# ------------------------------------------------------------------ choices --

def pick_genre(mode):
    pinned = mode.get("genre_id")
    if pinned and pinned in P.GENRE_BY_ID:
        return pinned
    goal = P.GOAL_BY_ID.get(mode.get("goal", "mix"), P.GOAL_BY_ID["mix"])
    pool = [g for g in goal.get("pool") or [] if g in P.GENRE_BY_ID] or [g["id"] for g in P.GENRES]
    # weighted: first pool entry gets a small bias so runs feel coherent
    weights = [3 if i == 0 else 1 for i in range(len(pool))]
    return random.choices(pool, weights=weights, k=1)[0]


def pick_lang(mode):
    lang = mode.get("lang") or "all"
    if lang in ("ru", "en", "instrumental"):
        return lang
    goal = P.GOAL_BY_ID.get(mode.get("goal", "mix"), P.GOAL_BY_ID["mix"])
    allowed = [l for l in (goal.get("langs") or ["ru", "en", "instrumental"])
               if l in ("ru", "en", "instrumental")]
    if not allowed:
        allowed = ["ru", "en", "instrumental"]
    weights_map = goal.get("lang_weights") or {}
    # focus/sleep: instrumental-preferring already encoded in lang_weights;
    # falls back to equal weights otherwise.
    weights = [weights_map.get(l, 1) for l in allowed]
    return random.choices(allowed, weights=weights, k=1)[0]


def pick_vocal_gender(lang):
    if lang == "instrumental":
        return None
    return random.choice(["female", "male", None])


# ------------------------------------------------------------- diversity --
# Sequencing per sequencing/PLAYBOOK.md: anti-repeats, genre cooldown,
# energy arcs per goal, language mixer for lang=all. Controlled by
# mode.settings.diversity = {"enabled", "cooldown" 0..4, "strict"};
# enabled=false falls back to the plain random pick_* functions above.

GENRE_ENERGY = {
    "ambient": 0, "piano": 0,
    "lofi": 1, "jazz": 1, "reggae": 1, "blues": 1, "chanson": 1,
    "authorsong": 1, "classical": 1,
    "indiefolk": 2, "orchestral": 2, "country": 2, "rnb": 2,
    "indiealt": 2, "children": 2,
    "pop": 3, "hiphop": 3, "synthwave": 3, "funkdisco": 3, "latin": 3,
    "rock": 4, "house": 4, "dnb": 4, "metal": 4, "punk": 4,
    "techno": 4, "trance": 4, "dubstep": 4,
}

# (lo, hi) BPM range per genre; bpm hint is clamped into it.
GENRE_BPM = {
    "pop": (98, 115), "rock": (115, 140), "hiphop": (85, 100),
    "synthwave": (95, 115), "lofi": (70, 82), "house": (120, 128),
    "dnb": (168, 180), "jazz": (80, 100), "indiefolk": (90, 110),
    "ambient": (55, 70), "orchestral": (75, 100),
    "metal": (110, 145), "punk": (140, 175), "indiealt": (95, 125),
    "rnb": (75, 100), "funkdisco": (100, 122), "reggae": (65, 82),
    "blues": (75, 100), "country": (85, 115), "chanson": (70, 95),
    "authorsong": (70, 95), "children": (95, 125), "techno": (120, 135),
    "trance": (128, 145), "dubstep": (135, 150), "classical": (60, 90),
    "latin": (85, 105), "piano": (55, 85),
}

# Goal -> {genre: base weight} (PLAYBOOK §5, extended to all 28 genres;
# weights are normalized by _weighted, exact sums are not required).
GENRE_POOLS = {
    "mix": {"pop": .09, "rock": .08, "hiphop": .06, "synthwave": .08,
            "lofi": .08, "house": .07, "dnb": .05, "jazz": .06,
            "indiefolk": .06, "ambient": .04, "orchestral": .03,
            "metal": .025, "punk": .015, "indiealt": .035, "rnb": .035,
            "funkdisco": .035, "reggae": .025, "blues": .025,
            "country": .025, "chanson": .015, "authorsong": .015,
            "children": .01, "techno": .035, "trance": .025,
            "dubstep": .015, "classical": .035, "latin": .025, "piano": .025},
    "workout": {"pop": .14, "rock": .16, "hiphop": .10, "synthwave": .12,
                "house": .14, "dnb": .10, "metal": .10, "punk": .05,
                "techno": .05, "trance": .03, "dubstep": .01},
    "focus": {"lofi": .22, "ambient": .18, "jazz": .15, "orchestral": .09,
              "indiefolk": .10, "classical": .10, "piano": .08,
              "blues": .05, "indiealt": .03},
    "chill": {"lofi": .17, "jazz": .14, "indiefolk": .14, "ambient": .10,
              "pop": .08, "synthwave": .06, "reggae": .06, "blues": .06,
              "country": .05, "rnb": .06, "funkdisco": .04, "piano": .02,
              "classical": .01, "chanson": .005, "authorsong": .005},
    "drive": {"rock": .22, "synthwave": .24, "pop": .14, "house": .09,
              "indiefolk": .10, "country": .08, "blues": .05,
              "indiealt": .05, "funkdisco": .03},
    "party": {"pop": .20, "house": .20, "dnb": .09, "hiphop": .12,
              "synthwave": .15, "funkdisco": .08, "latin": .07, "rnb": .04,
              "techno": .03, "trance": .02},
    "sleep": {"ambient": .30, "lofi": .22, "orchestral": .16, "jazz": .14,
              "classical": .10, "piano": .08},
}

# (ru, en, instrumental) weights for lang=all (PLAYBOOK §3).
LANG_MIX = {
    "mix": (.40, .40, .20), "workout": (.45, .45, .10),
    "focus": (.15, .15, .70), "chill": (.40, .40, .20),
    "drive": (.54, .36, .10), "party": (.50, .50, 0.0), "sleep": (0.0, 0.0, 1.0),
}

# Energy arcs, 8 steps cyclic (PLAYBOOK §2). "mix" is a random walk instead.
ENERGY_ARCS = {
    "workout": [2, 3, 4, 4, 4, 2, 3, 4],
    "party": [3, 4, 4, 3, 2, 4, 4, 3],
    "focus": [1, 1, 2, 1, 1, 2, 1, 1],
    "chill": [2, 1, 1, 1, 0, 0, 1, 0],
    "drive": [2, 3, 2, 2, 3, 2, 2, 3],
    "sleep": [1, 1, 0, 0, 0, 0, 0, 0],
}

BAND_FRAC = {0: .15, 1: .35, 2: .50, 3: .70, 4: .85}
BAND_FACTOR = [1.0, 0.55, 0.25, 0.08, 0.08]  # by |genre_energy - target|


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _weighted(rng, weights):
    """Random key by weights in declared order; None if all weights <= 0."""
    total = sum(weights.values())
    if total <= 0:
        return None
    r = rng.random() * total
    acc = 0.0
    last = None
    for key, w in weights.items():
        last = key
        acc += w
        if r < acc:
            return key
    return last


def _valid_diversity(raw, base=None):
    """Validate mode.settings.diversity; unknown/garbage fields are ignored."""
    out = dict(base) if isinstance(base, dict) else {
        "enabled": True, "cooldown": 2, "strict": True}
    if isinstance(raw, dict):
        if isinstance(raw.get("enabled"), bool):
            out["enabled"] = raw["enabled"]
        cd = raw.get("cooldown")
        if isinstance(cd, bool):
            pass
        elif isinstance(cd, int):
            out["cooldown"] = _clamp(cd, 0, 4)
        elif isinstance(cd, float) and float(cd).is_integer():
            out["cooldown"] = _clamp(int(cd), 0, 4)
        if isinstance(raw.get("strict"), bool):
            out["strict"] = raw["strict"]
    return out


def _as_int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _valid_settings(settings, base):
    """Invalid values keep base (old/default); sampler normalized as before."""
    out = dict(base) if isinstance(base, dict) else {}
    if not isinstance(settings, dict):
        return out
    if settings.get("seed") is not None:
        v = _as_int(settings["seed"])
        if v is not None and (v == -1 or 0 <= v <= 2**31 - 1):
            out["seed"] = v
    if settings.get("steps") is not None:
        v = _as_int(settings["steps"])
        if v is not None and 1 <= v <= 100:
            out["steps"] = v
    if settings.get("duration") is not None:
        v = _as_int(settings["duration"])
        if v is not None and 60 <= v <= 240:
            out["duration"] = v
    if settings.get("redo") is not None:
        v = _as_int(settings["redo"])
        if v in (12, 16, 32):
            out["redo"] = v
    if settings.get("score_batch") is not None:
        v = _as_int(settings["score_batch"])
        if v in (4, 8):
            out["score_batch"] = v
    if settings.get("cfg_scale") is not None:
        v = settings["cfg_scale"]
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 5:
            out["cfg_scale"] = float(v)
    if settings.get("sampler") is not None:
        out["sampler"] = normalize_sampler(settings["sampler"])
    # crossfade_sec: int/float 0..12 (clamped); garbage -> default 6.
    if settings.get("crossfade_sec") is not None:
        v = settings["crossfade_sec"]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            out["crossfade_sec"] = 6
        else:
            try:
                fv = float(v)
            except Exception:
                out["crossfade_sec"] = 6
            else:
                if fv != fv:  # NaN
                    out["crossfade_sec"] = 6
                else:  # +/-inf clamp to bounds via _clamp
                    cf = _clamp(fv, 0, 12)
                    out["crossfade_sec"] = int(cf) if float(cf).is_integer() else cf
    if out.get("crossfade_sec") is None:
        out["crossfade_sec"] = 6
    return out


def next_pick(state, mode):
    """PLAYBOOK next_pick: returns {genre_id, lang, vocal_gender, bpm,
    target_energy} and records the pick in the state's sequencing history
    (last ~12 picks, arc_pos always advances). Caller must hold no lock;
    state fields are only touched here and in RadioState.update_mode."""
    rng = state.rng
    goal_id = mode.get("goal", "mix")
    if goal_id not in P.GOAL_BY_ID:
        goal_id = "mix"
    goal = P.GOAL_BY_ID[goal_id]
    div = _valid_diversity((mode.get("settings") or {}).get("diversity"))
    cooldown = div["cooldown"]
    strict = div["strict"]
    pinned = mode.get("genre_id") if mode.get("genre_id") in P.GENRE_BY_ID else None

    hist = state.seq_history
    hist_g = [h["genre"] for h in hist]

    # 1) Target energy from the goal arc (mix = random walk).
    if goal_id == "mix":
        prev_e = hist[-1]["energy"] if hist else 2
        target = _clamp(prev_e + rng.choice([-1, 0, 0, 1]), 0, 4)
    else:
        target = ENERGY_ARCS[goal_id][state.arc_pos % 8]

    # 2) Genre: pinned bypasses pool/bans/cooldown; arc still advances below.
    if pinned:
        genre = pinned
    else:
        pool = GENRE_POOLS.get(goal_id) or {}
        weights = {}
        for g, base_w in pool.items():
            w = base_w * BAND_FACTOR[min(abs(GENRE_ENERGY.get(g, 2) - target), 4)]
            if hist_g and g == hist_g[-1]:
                if strict or goal_id != "focus":
                    w = 0  # hard ban on immediate repeat (focus incl. when strict)
                else:
                    w *= 0.55  # focus exception: one repeat allowed
                    if len(hist_g) >= 2 and hist_g[-2] == g:
                        w = 0  # third in a row banned
            else:
                # Cooldown by distance: [-2] x0.15, [-3..] x0.45 (PLAYBOOK §1.2);
                # cooldown=N enables distances 2..N+1.
                for dist in (2, 3, 4, 5):
                    if cooldown >= dist - 1 and len(hist_g) >= dist \
                            and g == hist_g[-dist]:
                        w *= 0.15 if dist == 2 else 0.45
                        break
            weights[g] = w
        genre = _weighted(rng, weights)
        if genre is None:  # fallback: raw goal pool (air never stops)
            genre = _weighted(rng, dict(pool)) \
                or random.choice(list(pool) or [g["id"] for g in P.GENRES])

    # 3) Language: fixed user lang wins; lang=all uses the goal mixer.
    mode_lang = mode.get("lang") or "all"
    if mode_lang in ("ru", "en", "instrumental"):
        lang = mode_lang
    else:
        mix_w = dict(zip(["ru", "en", "instrumental"], LANG_MIX.get(goal_id, (.4, .4, .2))))
        allowed = set(goal.get("langs") or ["ru", "en", "instrumental"])
        for l in list(mix_w):
            if l not in allowed:
                mix_w[l] = 0
        hist_l = [h["lang"] for h in hist]
        if len(hist_l) >= 2 and hist_l[-1] == hist_l[-2] \
                and hist_l[-1] in ("ru", "en"):
            mix_w[hist_l[-1]] = 0  # third same vocal language in a row banned
        positive = {k: v for k, v in mix_w.items() if v > 0}
        lang = _weighted(rng, positive)
        if lang is None:
            raw = dict(zip(["ru", "en", "instrumental"],
                           LANG_MIX.get(goal_id, (.4, .4, .2))))
            lang = _weighted(rng, {k: v for k, v in raw.items()
                                   if v > 0 and k in allowed}) \
                or random.choice(sorted(allowed & {"ru", "en", "instrumental"})
                                 or ["instrumental"])

    # 4) Vocal gender: soft alternation .85/.15; instrumental doesn't touch it.
    if lang == "instrumental":
        gender = None
    else:
        if state.last_vocal_gender is None:
            gw = {"f": .5, "m": .5}
        else:
            other = "m" if state.last_vocal_gender == "f" else "f"
            gw = {other: .85, state.last_vocal_gender: .15}
        g = _weighted(rng, gw) or "f"
        state.last_vocal_gender = g
        gender = "female" if g == "f" else "male"

    # 5) BPM hint: frac of the genre range by target energy (sleep capped).
    lo, hi = GENRE_BPM.get(genre, (80, 120))
    frac = BAND_FRAC[target]
    if goal_id == "sleep":
        frac = min(frac, 0.35)
    if goal_id in ("workout", "party") and target == 4:
        frac = 0.92
    bpm_val = lo + frac * (hi - lo) + rng.uniform(-3, 3)
    if goal_id == "sleep" and state.sleep_prev_bpm is not None:
        bpm_val = min(bpm_val, state.sleep_prev_bpm)
    bpm = int(_clamp(round(bpm_val), lo, hi))
    if goal_id == "sleep":
        state.sleep_prev_bpm = bpm

    # 6) Record the pick; the arc advances always (pinned included).
    energy = GENRE_ENERGY.get(genre, 2)
    hist.append({"genre": genre, "lang": lang, "gender": gender,
                 "energy": energy, "bpm": bpm, "target_energy": target})
    state.seq_history = hist[-12:]
    state.arc_pos += 1
    return {"genre_id": genre, "lang": lang, "vocal_gender": gender,
            "bpm": bpm, "target_energy": target, "energy": energy}


def record_pick_legacy(state, genre, lang, gender):
    """History bookkeeping for the diversity-off plain-random path."""
    if gender in ("female", "male"):
        state.last_vocal_gender = "f" if gender == "female" else "m"
    energy = GENRE_ENERGY.get(genre, 2)
    state.seq_history = (state.seq_history + [{
        "genre": genre, "lang": lang, "gender": gender,
        "energy": energy, "bpm": None, "target_energy": energy,
    }])[-12:]
    state.arc_pos += 1


# -------------------------------------------------------------------- state --

class RadioState:
    def __init__(self):
        self.lock = threading.Lock()
        self.mode = {
            "goal": P.DEFAULT_MODE["goal"],
            "lang": P.DEFAULT_MODE["lang"],
            "genre_id": P.DEFAULT_MODE["genre_id"],
            "buffer": P.DEFAULT_MODE["buffer"],
            "turbo": P.DEFAULT_MODE.get("turbo", False),
            "settings": dict(P.DEFAULT_MODE["settings"]),
        }
        self.ready = []        # track dicts, status=ready, oldest first
        self.generating = None  # legacy primary ref (see generating_by_id)
        self.generating_by_id = {}  # track_id -> track (turbo: one per pool)
        self.pool_busy = {p["id"]: None for p in ACE_POOLS}  # pool_id -> track_id
        self._starting = 0       # pools claimed but track not yet published
        self.history = []      # played (and failed) tracks, newest last
        self.wake = threading.Event()
        # Sequencing state (PLAYBOOK): last picks + arc position.
        self.seq_lock = threading.Lock()
        self.seq_history = []        # [{genre,lang,gender,energy,bpm,target_energy}]
        self.arc_pos = 0
        self.last_vocal_gender = None  # 'f' | 'm' | None
        self.sleep_prev_bpm = None
        _seed = (self.mode.get("settings") or {}).get("seed", -1)
        self.rng = random.Random(_seed if isinstance(_seed, int) and _seed >= 0 else None)

    # -- snapshots ---------------------------------------------------------
    def snapshot(self):
        with self.lock:
            turbo_on = bool(self.mode.get("turbo", False))
            try:
                buf_target = max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                buf_target = 3
            gen_tracks = list(self.generating_by_id.values()) or (
                [self.generating] if self.generating else [])
            primary_id = self.pool_busy.get(ACE_POOLS[0]["id"])
            gen_primary = self.generating_by_id.get(primary_id) or (
                gen_tracks[0] if gen_tracks else None)

            def _copy(obj):
                for _ in range(3):
                    try:
                        return copy.deepcopy(obj)
                    except Exception:
                        time.sleep(0.01)
                return obj

            sec = secondary_status() if len(ACE_POOLS) > 1 else {"status": "stopped", "managed": False, "proc": None}
            sec_status = sec.get("status") or "stopped"
            sec_managed = bool(sec.get("managed"))
            _proc = sec.get("proc")
            if sec_managed and _proc is not None:
                try:
                    if _proc.poll() is not None:
                        sec_managed = False
                        if sec_status not in ("starting", "ready"):
                            sec_status = "down"
                except Exception:
                    pass
            if sec_status == "stopped" and len(ACE_POOLS) > 1 and _port_listening(ACE_POOLS[1]["port"]):
                sec_status, sec_managed = "external", False
            if sec_status == "external" and len(ACE_POOLS) > 1 and not _port_listening(ACE_POOLS[1]["port"]):
                sec_status, sec_managed = "stopped", False
            pools_out = []
            for idx, p in enumerate(ACE_POOLS if turbo_on else ACE_POOLS[:1]):
                cur = self.pool_busy.get(p["id"])
                busy = cur is not None and cur in self.generating_by_id
                if idx == 0:
                    pstatus, pmanaged = ("ready" if _port_listening(p["port"]) else "down"), False
                else:
                    pstatus, pmanaged = sec_status, sec_managed
                pools_out.append({
                    "id": p["id"], "label": p["label"], "port": p["port"],
                    "busy": busy, "current_track_id": cur if busy else None,
                    "status": pstatus, "managed": pmanaged,
                })
            return {
                "mode": {
                    "goal": self.mode["goal"],
                    "lang": self.mode["lang"],
                    "genre_id": self.mode["genre_id"],
                    "buffer": self.mode["buffer"],
                    "turbo": turbo_on,
                    "settings": copy.deepcopy(self.mode["settings"]),
                },
                "cache": {
                    "ready_count": len(self.ready),
                    "generating_count": len(gen_tracks),
                    "buffer_target": buf_target,
                    "pools_secondary_status": sec_status,
                },
                "pools": pools_out,
                "storage": storage_state(),
                "now_playing": _copy(self.ready[0]) if self.ready else None,
                "ready": _copy(list(self.ready)),
                "generating": _copy(gen_primary),
                "generating_tracks": _copy(gen_tracks),
                "history": _copy(list(self.history[-HISTORY_KEEP:])),
            }

    def ready_plus_generating(self):
        with self.lock:
            gen_n = len(self.generating_by_id) if self.generating_by_id \
                else (1 if self.generating else 0)
            return len(self.ready) + gen_n

    def buffer_target(self):
        with self.lock:
            try:
                return max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                return 3

    def is_turbo(self):
        with self.lock:
            return bool(self.mode.get("turbo", False))

    def pool_current_track_id(self, pool_id):
        with self.lock:
            return self.pool_busy.get(pool_id)

    def try_claim_pool_start(self, pool_id):
        """Atomically claim a free pool slot if still below buffer target.

        Prevents two turbo workers from both passing the buffer check at
        the same moment and overshooting the target. The claim is released
        once the real track is published via set_generating (or on failure).
        """
        with self.lock:
            if self.pool_busy.get(pool_id) is not None:
                return False
            try:
                target = max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                target = 3
            in_flight = len(self.ready) + len(self.generating_by_id) + self._starting
            if in_flight >= target:
                return False
            self._starting += 1
            self.pool_busy[pool_id] = "__starting__"
            return True

    def release_pool_start(self, pool_id):
        with self.lock:
            if self.pool_busy.get(pool_id) == "__starting__":
                if self._starting > 0:
                    self._starting -= 1
                self.pool_busy[pool_id] = None

    def current_mode(self):
        with self.lock:
            return {
                "goal": self.mode.get("goal", "mix"),
                "lang": self.mode.get("lang", "all"),
                "genre_id": self.mode.get("genre_id"),
                "buffer": self.mode.get("buffer", 3),
                "turbo": bool(self.mode.get("turbo", False)),
                "settings": copy.deepcopy(self.mode.get("settings") or {}),
            }

    # -- mutations ---------------------------------------------------------
    def update_mode(self, payload):
        with self.lock:
            m = self.mode
            old_goal = m.get("goal")
            old_seed = (m.get("settings") or {}).get("seed")
            old_turbo = bool(m.get("turbo", False))
            if isinstance(payload, dict):
                if payload.get("goal") in P.GOAL_BY_ID:
                    m["goal"] = payload["goal"]
                if payload.get("lang") in ("all", "ru", "en", "instrumental"):
                    m["lang"] = payload["lang"]
                if "genre_id" in payload:
                    gid = payload.get("genre_id")
                    m["genre_id"] = gid if (gid is None or gid in P.GENRE_BY_ID) else m["genre_id"]
                if isinstance(payload.get("turbo"), bool):
                    m["turbo"] = payload["turbo"]
                if payload.get("buffer") is not None:
                    _buf = _as_int(payload.get("buffer"))
                    if _buf is not None:
                        m["buffer"] = max(1, min(5, _buf))
                settings = payload.get("settings")
                if isinstance(settings, dict):
                    merged = _valid_settings(settings, m.get("settings") or {})
                    if "diversity" in settings:
                        merged["diversity"] = _valid_diversity(
                            settings.get("diversity"), base=merged.get("diversity"))
                    m["settings"] = merged
                # Storage: tracks_dir/tracks_drive at top level OR in settings.
                # Bad values keep the previous directory (server never falls).
                _st = {}
                if isinstance(payload.get("settings"), dict):
                    _st = payload["settings"]
                _choice = {
                    "tracks_dir": payload.get("tracks_dir", _st.get("tracks_dir")),
                    "tracks_drive": payload.get("tracks_drive", _st.get("tracks_drive")),
                }
                if _choice.get("tracks_dir") is not None or _choice.get("tracks_drive") is not None:
                    _path, _err = _resolve_storage_choice(_choice)
                    if _err:
                        _log(f"[storage] mode tracks ignored ({_err}); keeping {get_tracks_dir()}")
                    elif _path:
                        _ok, _e2 = set_tracks_dir(_path)  # migration inside
                        if not _ok:
                            _log(f"[storage] switch failed ({_e2}); keeping {get_tracks_dir()}")
            # Turbo lifecycle transitions (never block the HTTP handler).
            new_turbo = bool(m.get("turbo", False))
            if new_turbo and not old_turbo:
                ensure_secondary_async()
            elif old_turbo and not new_turbo:
                threading.Thread(target=stop_secondary,
                                 args=("turbo-off",), name="stop-secondary",
                                 daemon=True).start()
            # Sequencing resets (PLAYBOOK §4): ready/generating are NEVER
            # touched here — new rules apply from the next generation start.
            new_seed = (m.get("settings") or {}).get("seed")
            seed_changed = new_seed != old_seed and isinstance(new_seed, int) \
                and not isinstance(new_seed, bool) and new_seed >= 0
            if m.get("goal") != old_goal or seed_changed:
                with self.seq_lock:
                    self.arc_pos = 0
                    self.sleep_prev_bpm = None
                    if seed_changed:
                        self.rng = random.Random(new_seed)
        self.wake.set()

    def mark_played(self, track_id):
        with self.lock:
            for i, t in enumerate(self.ready):
                if t.get("id") == track_id:
                    t = self.ready.pop(i)
                    t["status"] = "played"
                    self.history.append(t)
                    break
            else:
                # idempotent: already played / unknown id -> no-op
                pass
        self.wake.set()

    def set_generating(self, track, pool_id=None):
        with self.lock:
            pid = pool_id or track.get("pool_id") or ACE_POOLS[0]["id"]
            self.generating_by_id[track["id"]] = track
            # Published: the claim sentinel is replaced by the real track, so
            # stop counting this slot in _starting (avoid double-counting the
            # same in-flight track in try_claim_pool_start).
            if self.pool_busy.get(pid) == "__starting__" and self._starting > 0:
                self._starting -= 1
            self.pool_busy[pid] = track["id"]
            if pid == ACE_POOLS[0]["id"] or self.generating is None:
                self.generating = track

    def set_progress(self, track_id, progress):
        """Publish live AceMusic progress on a generating track (spec:
        progress {stage,current,total,label} | null)."""
        with self.lock:
            t = self.generating_by_id.get(track_id)
            if t is None and self.generating is not None \
                    and self.generating.get("id") == track_id:
                t = self.generating
            if t is not None:
                t["progress"] = copy.deepcopy(progress)

    def finish_generating(self, track):
        with self.lock:
            tid = track.get("id")
            self.generating_by_id.pop(tid, None)
            for pid, cur in list(self.pool_busy.items()):
                if cur == tid:
                    self.pool_busy[pid] = None
            if self.generating is not None and self.generating.get("id") == tid:
                self.generating = self.generating_by_id.get(
                    self.pool_busy.get(ACE_POOLS[0]["id"])) or (
                    next(iter(self.generating_by_id.values()), None))
            track["progress"] = None
            if track.get("status") == "ready":
                self.ready.append(track)
            elif track.get("status") in ("failed", "played"):
                self.history.append(track)

    def prune(self):
        """Delete oldest played WAVs when played>30 or files>30. Records stay."""
        tdir = get_tracks_dir()
        pdir = get_prev_tracks_dir()
        with self.lock:
            played = [t for t in self.history if t.get("status") == "played"]
            over_played = max(0, len(played) - MAX_PLAYED_KEPT)
            victims = played[:over_played] if over_played else []
            # count files on disk (cheap, small dir)
            try:
                files = [f for f in os.listdir(tdir) if f.endswith(".wav")]
            except Exception:
                files = []
            over_files = len(files) - MAX_FILES_KEPT
            if over_files > 0:
                # oldest played records first, then oldest files by mtime
                extra = [t for t in played if t not in victims]
                victims += extra[:over_files]
        for t in victims:
            tid = t.get("id")
            if tid:
                for _d in (tdir, pdir):
                    if not _d:
                        continue
                    try:
                        os.remove(os.path.join(_d, f"{tid}.wav"))
                        break
                    except Exception:
                        continue
            with self.lock:
                t["audio_url"] = None
        # also trim any stray oldest files with no record overlap (rare)
        try:
            files = [f for f in os.listdir(tdir) if f.endswith(".wav")]
            if len(files) > MAX_FILES_KEPT:
                paths = sorted((os.path.join(tdir, f) for f in files),
                               key=lambda p: _safe_mtime(p))
                for p in paths[:len(paths) - MAX_FILES_KEPT]:
                    try:
                        os.remove(p)
                    except Exception:
                        pass
        except Exception:
            pass


def _safe_mtime(path):
    try:
        return os.path.getmtime(path)
    except Exception:
        return 0


STATE = RadioState()


# ------------------------------------------------------------------ producer --

def _wav_duration_sec(path):
    try:
        with wave.open(path, "rb") as w:
            frames = w.getnframes()
            rate = w.getframerate() or 1
            return round(frames / rate, 2)
    except Exception:
        return None


def _metadata_value(meta, *keys):
    for k in keys:
        v = meta.get(k)
        if v is not None:
            return v
    return None


def _normalize_progress(raw):
    """Normalize an AceMusic `progress` payload to the frozen track shape
    {stage, current, total, label} | None. Live format is
    {event:'generation_progress', stage:'music', current:int, total:int,
    elapsed:float}; be liberal about missing/odd fields."""
    if not isinstance(raw, dict):
        return None
    stage = str(raw.get("stage") or raw.get("event") or "generation")
    try:
        current = int(raw.get("current")) if raw.get("current") is not None else None
    except Exception:
        current = None
    try:
        total = int(raw.get("total")) if raw.get("total") is not None else None
    except Exception:
        total = None
    label = str(raw.get("label") or stage)
    if current is not None and total:
        label = f"{stage}: {current}/{total}"
    elif current is not None:
        label = f"{stage}: {current}"
    return {"stage": stage, "current": current, "total": total, "label": label}


def generate_one_track(mode, track=None, pool=None, pick=None):
    """Generate a single track end-to-end, mutating/returning `track`.

    The producer passes a provisional dict it already published as
    `generating`, so the track keeps ONE id from generating -> ready
    (the front-end never sees a phantom id swap).
    `pool` is the AceMusic pool entry to generate on (default pool[0]);
    `pick` is an optional diversity next_pick result already recorded.
    """
    pool = pool or ACE_POOLS[0]
    base = pool.get("url") or ACE_BASE
    goal_id = mode.get("goal", "mix")
    if pick:
        genre_id = pick.get("genre_id") or pick_genre(mode)
        lang = pick.get("lang") or pick_lang(mode)
        vocal_gender = pick.get("vocal_gender")
        if lang == "instrumental":
            vocal_gender = None
        pick_bpm = pick.get("bpm")
        pick_target_energy = pick.get("target_energy")
    else:
        genre_id = pick_genre(mode)
        lang = pick_lang(mode)
        vocal_gender = pick_vocal_gender(lang)
        pick_bpm = None
        pick_target_energy = None
    genre = P.GENRE_BY_ID.get(genre_id, P.GENRES[0])
    settings = _valid_settings(mode.get("settings") or {}, dict(P.DEFAULT_SETTINGS))

    try:
        _duration_sec = int(settings.get("duration") or mode.get("duration") or 120)
    except Exception:
        _duration_sec = 120
    idea = build_idea(
        goal_id, genre_id, lang, vocal_gender,
        duration_sec=_duration_sec,
        bpm_hint=int(pick_bpm) if pick_bpm else None,
    )
    caption = (idea.get("caption") or "").strip()
    if pick_bpm:
        _bpm_int = int(pick_bpm)
        if re.search(r"\d+\s*BPM", caption, re.I):
            caption = re.sub(r"\d+(\s*BPM)", f"{_bpm_int}\\1", caption, count=1, flags=re.I)
        else:
            caption = f"{caption}, {_bpm_int} BPM" if caption else f"{_bpm_int} BPM"
    lyrics = (idea.get("lyrics") or "").strip()
    title = (idea.get("title") or "").strip()
    source_lang = idea.get("language") or lang
    if source_lang not in ("ru", "en", "instrumental"):
        source_lang = lang

    if track is None:
        track = {}
    track_id = track.get("id") or uuid.uuid4().hex[:12]
    track.update({
        "id": track_id,
        "title": title or f"{genre.get('label', genre_id)} · {_fallback_phrase()}",
        "genre_id": genre_id,
        "genre_label": genre.get("label", genre_id),
        "goal": goal_id,
        "lang": source_lang,
        "vocal_gender": vocal_gender,
        "bpm": int(pick_bpm) if pick_bpm else None,
        "duration_sec": None,
        "caption": caption,
        "lyrics": lyrics,
        "audio_url": None,
        "status": "generating",
        "created_at": track.get("created_at") or datetime.datetime.now().isoformat(timespec="seconds"),
        "ace_id": None,
        "error": None,
        "source": idea.get("source", "fallback"),
        "pool_id": pool.get("id"),
        "pool_port": pool.get("port"),
        "target_energy": pick_target_energy,
        "progress": track.get("progress"),
    })
    _log(f"gen start id={track_id} pool={pool.get('id')}:{pool.get('port')} genre={genre_id} lang={lang} "
         f"title={track['title'][:60]!r} caption={caption[:90]!r}")

    # ---- create AceMusic session -------------------------------------------
    try:
        duration = int(settings.get("duration") or 120)
    except Exception:
        duration = 120
    payload = {
        "caption": caption,
        "lyrics": lyrics,
        "abc": False,
        "music": True,
        "streaming": False,
        "duration": duration,
        "seed": settings.get("seed", -1),
        "sampler": normalize_sampler(settings.get("sampler", "ab3")),
        "steps": settings.get("steps", 15),
        "redo": settings.get("redo", 16),
        "score_batch": settings.get("score_batch", 4),
        "cfg_scale": 1.0,
        "concurrency": 1,
        "batch": 1,
    }
    if source_lang in ("ru", "en"):
        payload["language"] = source_lang
    if pick_bpm:
        payload["bpm"] = int(pick_bpm)
    # plan_caption intentionally NOT sent.
    status, sess = _ace_json("POST", "/api/sessions", payload, timeout=60, base=base)
    ace_id = sess.get("id") if isinstance(sess, dict) else None
    if status >= 400 or not ace_id:
        raise RuntimeError(f"AceMusic session create failed HTTP {status}")
    track["ace_id"] = ace_id
    song = (sess.get("song") or {}) if isinstance(sess, dict) else {}
    if not title and song.get("title"):
        track["title"] = str(song["title"]).strip() or track["title"]

    # ---- poll events until settled -----------------------------------------
    since = 0
    meta = {}
    final_status = None
    deadline = time.time() + TRACK_TIMEOUT_SEC
    while True:
        if time.time() > deadline:
            raise TimeoutError(f"generation timeout after {TRACK_TIMEOUT_SEC}s (ace {ace_id})")
        status, data = _ace_json(
            "GET", f"/api/sessions/{ace_id}/events?since={since}&progress=1", timeout=30, base=base)
        if status >= 400:
            raise RuntimeError(f"events poll HTTP {status}")
        live_prog = _normalize_progress(data.get("progress") if isinstance(data, dict) else None)
        if live_prog is not None:
            track["progress"] = live_prog
            STATE.set_progress(track_id, live_prog)
        events = data.get("events") or []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            seq = ev.get("seq")
            if isinstance(seq, int) and seq >= since:
                since = seq + 1
            kind = ev.get("event")
            ev_prog = _normalize_progress(ev.get("progress")) if ev.get("progress") else None
            if ev_prog is not None:
                track["progress"] = ev_prog
                STATE.set_progress(track_id, ev_prog)
            if kind == "metadata":
                meta = ev
            elif kind == "error":
                raise RuntimeError(f"AceMusic error event (ace {ace_id})")
        # settled?
        st = (data.get("status") or "").lower()
        if st in SETTLED_STATUSES:
            final_status = st
            break
        # also check session snapshot occasionally via last seen status above;
        # sleep between polls
        time.sleep(POLL_INTERVAL_SEC)

    if final_status != "complete":
        raise RuntimeError("AceMusic session did not complete")
    track["progress"] = None

    # ---- metadata -> bpm/duration/title ------------------------------------
    if meta:
        bpm = _metadata_value(meta, "bpm", "BPM", "tempo")
        try:
            track["bpm"] = int(float(bpm)) if bpm is not None else None
        except Exception:
            track["bpm"] = None
        dur = _metadata_value(meta, "duration", "duration_sec", "durationSec", "length")
        try:
            track["duration_sec"] = float(dur) if dur is not None else None
        except Exception:
            track["duration_sec"] = None
        # metadata may carry title/caption overrides (camel or snake)
        m_title = _metadata_value(meta, "title", "song_title", "songTitle")
        if m_title and not idea.get("title"):
            track["title"] = str(m_title).strip() or track["title"]
        m_caption = _metadata_value(meta, "caption")
        if m_caption and not caption:
            track["caption"] = str(m_caption)
    if not track["title"]:
        track["title"] = f"{genre.get('label', genre_id)} · {_fallback_phrase()}"

    # ---- download WAV (retry a couple of times on 404/409) ------------------
    out_path = os.path.join(get_tracks_dir(), f"{track_id}.wav")
    last_err = None
    for attempt in range(5):
        try:
            status, raw = _ace_request("GET", f"/api/sessions/{ace_id}/wav", timeout=120, base=base)
        except Exception as e:
            last_err = e
            time.sleep(2)
            continue
        if status == 200 and raw:
            with open(out_path, "wb") as f:
                f.write(raw)
            break
        last_err = RuntimeError(f"wav HTTP {status}")
        if status in (404, 409) and attempt < 4:
            time.sleep(2)
            continue
        raise RuntimeError(f"wav download failed HTTP {status}")
    else:
        raise RuntimeError("wav download failed")

    if track["duration_sec"] is None:
        track["duration_sec"] = _wav_duration_sec(out_path)
    track["audio_url"] = f"/audio/{track_id}.wav"
    track["status"] = "ready"
    _log(f"gen done  id={track_id} pool={pool.get('id')}:{pool.get('port')} ace={ace_id} bpm={track['bpm']} "
         f"dur={track['duration_sec']} title={track['title'][:60]!r}")
    return track


def _make_pick(mode):
    """Choose genre/lang/gender for the next track.

    With diversity enabled (default) this is PLAYBOOK next_pick, which also
    records the pick in sequencing history. With it disabled, fall back to
    the original plain-random choices (still recorded for continuity).
    """
    div = _valid_diversity((mode.get("settings") or {}).get("diversity"))
    if div.get("enabled", True):
        with STATE.seq_lock:
            return next_pick(STATE, mode)
    genre = pick_genre(mode)
    lang = pick_lang(mode)
    gender = pick_vocal_gender(lang)
    with STATE.seq_lock:
        record_pick_legacy(STATE, genre, lang, gender)
    lo, hi = GENRE_BPM.get(genre, (80, 120))
    target = GENRE_ENERGY.get(genre, 2)
    bpm = int(_clamp(round(lo + BAND_FRAC.get(target, .5) * (hi - lo)), lo, hi))
    return {"genre_id": genre, "lang": lang, "vocal_gender": gender,
            "bpm": bpm, "target_energy": target,
            "energy": GENRE_ENERGY.get(genre, 2)}


def _run_one_on_pool(pool, mode):
    prov = None
    try:
        pick = _make_pick(mode)
        prov = {
            "id": uuid.uuid4().hex[:12], "title": "Генерация…",
            "genre_id": pick.get("genre_id"), "genre_label": "", "goal": mode.get("goal", "mix"),
            "lang": pick.get("lang"), "vocal_gender": pick.get("vocal_gender"),
            "bpm": pick.get("bpm"), "duration_sec": None, "caption": "", "lyrics": "",
            "audio_url": None, "status": "generating", "progress": None,
            "target_energy": pick.get("target_energy"),
            "pool_id": pool.get("id"), "pool_port": pool.get("port"),
            "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "ace_id": None,
        }
        # Label comes from presets when available; generation fills the rest.
        g = P.GENRE_BY_ID.get(prov["genre_id"]) if hasattr(P, "GENRE_BY_ID") else None
        if g:
            prov["genre_label"] = g.get("label", prov["genre_id"]) or prov["genre_id"]
        STATE.set_generating(prov, pool_id=pool.get("id"))
        finished = generate_one_track(mode, prov, pool=pool, pick=pick)
        STATE.finish_generating(finished)
        return finished
    except Exception as e:
        if prov is not None:
            prov["status"] = "failed"
            prov["error"] = _safe_error_text(e)
            prov["progress"] = None
            STATE.finish_generating(prov)
        raise
    finally:
        STATE.release_pool_start(pool.get("id"))


def pool_worker(pool):
    """One producer worker per AceMusic pool.

    Non-turbo: only pool[0]'s worker generates. Turbo: every pool worker
    generates on its own backend; whichever finishes immediately takes the
    next track while total ready+generating < buffer.
    """
    _log(f"pool worker started id={pool.get('id')} port={pool.get('port')} url={pool.get('url')}")
    _backoff = 2.0
    while True:
        try:
            is_primary = pool.get("id") == ACE_POOLS[0]["id"]
            active = STATE.is_turbo() or is_primary
            if not active:
                STATE.wake.wait(timeout=1.0)
                STATE.wake.clear()
                continue
            if not _pool_info_ok(pool):
                if not is_primary and STATE.is_turbo():
                    _sec_st = secondary_status().get("status")
                    if _sec_st in ("stopped", "down"):
                        ensure_secondary_async()
                STATE.wake.wait(timeout=_backoff)
                STATE.wake.clear()
                _backoff = min(10.0, _backoff * 1.5 if _backoff else 2.0)
                continue
            _backoff = 2.0
            if STATE.ready_plus_generating() >= STATE.buffer_target():
                STATE.wake.wait(timeout=1.0)
                STATE.wake.clear()
                continue

            # Atomically claim this pool (and a buffer slot) before the
            # potentially slow idea call, so turbo workers cannot overshoot.
            if not STATE.try_claim_pool_start(pool.get("id")):
                STATE.wake.wait(timeout=1.0)
                STATE.wake.clear()
                continue
            try:
                mode = STATE.current_mode()
                _run_one_on_pool(pool, mode)
            except Exception:
                raise
            STATE.prune()
        except Exception as e:
            _log(f"pool worker {pool.get('id')}: track failed ({type(e).__name__}); pausing {ERROR_PAUSE_SEC}s")
            STATE.wake.wait(timeout=ERROR_PAUSE_SEC)
            STATE.wake.clear()
            try:
                STATE.prune()
            except Exception:
                pass


def producer_loop():
    """Legacy entry point kept for compatibility: run pool[0] worker."""
    pool_worker(ACE_POOLS[0])


def start_all_workers():
    """Dispatcher model: try_claim_pool_start is the atomic reservation;
    _make_pick runs only after a successful claim. One worker thread per pool."""
    threads = []
    for p in ACE_POOLS:
        t = threading.Thread(target=pool_worker, args=(p,),
                             name=f"pool-{p.get('port')}", daemon=True)
        t.start()
        threads.append(t)
    return threads


# -------------------------------------------------------------- HTTP handler --

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}
STATIC_ALLOWED = {"index.html", "app.js", "styles.css", "presets.js"}


class Handler(BaseHTTPRequestHandler):
    server_version = "NeuroRadio/1.0"
    protocol_version = "HTTP/1.1"

    # silence default stderr access log (our _log goes to stdout)
    def log_message(self, fmt, *args):
        pass

    # -- helpers -------------------------------------------------------------
    def _host_allowed(self):
        host = (self.headers.get("Host") or "").strip()
        if not host:
            return True
        try:
            hostname = urllib.parse.urlparse(f"//{host}").hostname
        except Exception:
            return False
        return (hostname or "").lower() in ("127.0.0.1", "localhost")

    def _allowed_origin(self):
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return None
        try:
            p = urllib.parse.urlparse(origin)
        except Exception:
            return None
        if p.scheme != "http" or (p.hostname or "").lower() not in ("127.0.0.1", "localhost"):
            return None
        if p.path not in ("", "/") or p.query or p.fragment:
            return None
        return origin

    def _cors_headers(self):
        origin = self._allowed_origin()
        return {"Access-Control-Allow-Origin": origin} if origin else {}

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self, limit):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or str(raw_len).strip() == "":
            return b"", None
        try:
            length = int(str(raw_len).strip())
        except Exception:
            self.close_connection = True
            return None, 400
        if length < 0:
            self.close_connection = True
            return None, 400
        if length > limit:
            self.close_connection = True
            return None, 413
        if length == 0:
            return b"", None
        return self.rfile.read(length), None

    def _read_json_body(self):
        raw, err = self._read_body(64 * 1024)
        if err:
            return None, err
        if not raw:
            return {}, None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            return None, 400
        if not isinstance(parsed, dict):
            return None, 400
        return parsed, None

    def _send_bytes(self, body, content_type, status=200, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -- routing ---------------------------------------------------------------
    def do_OPTIONS(self):
        if not self._host_allowed():
            self._send_json({"error": "forbidden host"}, 403)
            return
        self.send_response(204)
        origin = self._allowed_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if not self._host_allowed():
            self._send_json({"error": "forbidden host"}, 403)
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/presets":
            self._send_json({"goals": P.GOALS, "genres": P.GENRES, "langs": P.LANGS,
                             "storage": storage_presets()})
        elif path == "/api/radio/state":
            self._send_json(STATE.snapshot())
        elif path.startswith("/api/ace/"):
            self._proxy(path, parsed.query)
        elif path.startswith("/audio/"):
            self._serve_audio(path)
        elif path == "/api/info":
            self._send_json({"service": "neuro-radio", "neuraldeep": NEURALDEEP_OK,
                             "ace_base": ACE_BASE})
        elif path in ("/", "/index.html") or path[1:] in STATIC_ALLOWED:
            name = "index.html" if path in ("/", "/index.html") else path[1:]
            self._serve_static(name)
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._host_allowed():
            self._send_json({"error": "forbidden host"}, 403)
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/radio/mode":
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            STATE.update_mode(payload)
            STATE.wake.set()
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/played":
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            tid = payload.get("id") or payload.get("track_id")
            if tid:
                STATE.mark_played(str(tid))
            STATE.wake.set()
            self._send_json(STATE.snapshot())
        elif path.startswith("/api/ace/"):
            self._proxy(path, parsed.query)
        else:
            self._send_json({"error": "not found"}, 404)

    # -- static / audio / proxy ------------------------------------------------
    def _serve_static(self, name):
        if name not in STATIC_ALLOWED:
            self._send_json({"error": "forbidden"}, 403)
            return
        fpath = os.path.join(BASE_DIR, name)
        # path-traversal guard: resolved path must stay inside BASE_DIR
        real = os.path.realpath(fpath)
        if os.path.commonpath([real, os.path.realpath(BASE_DIR)]) != os.path.realpath(BASE_DIR):
            self._send_json({"error": "forbidden"}, 403)
            return
        if not os.path.isfile(real):
            self._send_json({"error": "not found"}, 404)
            return
        ext = os.path.splitext(real)[1].lower()
        with open(real, "rb") as f:
            body = f.read()
        self._send_bytes(body, MIME.get(ext, "application/octet-stream"))

    def _serve_audio(self, path):
        # /audio/<track_id>.wav — track_id is our own 12-hex, never a path
        m = re.match(r"^/audio/([A-Za-z0-9_-]+)\.wav$", path)
        if not m:
            self._send_json({"error": "bad audio path"}, 400)
            return
        track_id = m.group(1)
        fpath = os.path.join(get_tracks_dir(), f"{track_id}.wav")
        if not os.path.isfile(fpath):
            _prev = get_prev_tracks_dir()
            if _prev:
                _cand = os.path.join(_prev, f"{track_id}.wav")
                if os.path.isfile(_cand):
                    fpath = _cand
        if not os.path.isfile(fpath):
            self._send_json({"error": "audio not found"}, 404)
            return
        size = os.path.getsize(fpath)
        range_hdr = (self.headers.get("Range") or "").strip()
        start, end, partial = 0, size - 1, False
        if range_hdr:
            m_range = re.match(r"^bytes=(\d*)-(\d*)$", range_hdr)
            bad_range = False
            if not m_range or size == 0:
                bad_range = True
            else:
                a, b = m_range.group(1), m_range.group(2)
                if a == "" and b == "":
                    bad_range = True
                elif a == "":
                    n = int(b)
                    if n <= 0:
                        bad_range = True
                    else:
                        start, end, partial = max(0, size - n), size - 1, True
                else:
                    start = int(a)
                    end = int(b) if b else size - 1
                    if start >= size or start > end:
                        bad_range = True
                    else:
                        end = min(end, size - 1)
                        partial = True
            if bad_range:
                body = b'{"error": "range not satisfiable"}'
                self._send_bytes(body, "application/json; charset=utf-8", status=416,
                                 extra_headers={"Content-Range": f"bytes */{size}",
                                                "Accept-Ranges": "bytes"})
                return
        length = max(0, end - start + 1) if size > 0 else 0
        with open(fpath, "rb") as f:
            f.seek(start)
            body = f.read(length)
        headers = {"Accept-Ranges": "bytes"}
        status = 206 if partial else 200
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        self._send_bytes(body, "audio/wav", status=status, extra_headers=headers)

    def _proxy(self, path, query):
        # /api/ace/<rest>?<qs> -> ACE_BASE/api/<rest>?<qs>
        rest = path[len("/api/ace"):]  # starts with /
        target = "/api" + rest + (f"?{query}" if query else "")
        body = None
        if self.command in ("POST", "PUT", "PATCH"):
            body, err = self._read_body(1024 * 1024)
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
        try:
            status, raw = _ace_request(self.command, target, body, timeout=120)
        except Exception as e:
            self._send_json({"error": "proxy to AceMusic failed"}, 502)
            return
        ctype = "application/octet-stream"
        try:
            obj = json.loads(raw.decode("utf-8"))
            ctype = "application/json; charset=utf-8"
            self._send_bytes(raw, ctype, status=status)
            return
        except Exception:
            pass
        ext = os.path.splitext(urllib.parse.urlparse(target).path)[1].lower()
        ctype = MIME.get(ext, "application/octet-stream")
        self._send_bytes(raw, ctype, status=status)


def find_free_port(start):
    port = start
    for _ in range(50):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            port += 1
        finally:
            try:
                s.close()
            except Exception:
                pass
    return start


def main():
    port = find_free_port(PORT_ENV)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    # Optional turbo default from env; radio never spawns secondary otherwise.
    _turbo_default = os.environ.get("RADIO_TURBO_DEFAULT", "").strip() in ("1", "true", "True")
    if _turbo_default:
        with STATE.lock:
            STATE.mode["turbo"] = True
        ensure_secondary_async()
    start_all_workers()
    _log(f"neuro-radio listening on http://127.0.0.1:{port}  "
         f"(ace={ACE_BASE}, neuraldeep={'on' if NEURALDEEP_OK else 'fallback'}, "
         f"tracks={get_tracks_dir()})")
    print(f"RADIO_PORT={port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log("shutting down (Ctrl+C)")
    finally:
        try:
            stop_secondary("radio-shutdown")
        except Exception:
            pass
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
