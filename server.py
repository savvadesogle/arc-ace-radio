#!/usr/bin/env python3
"""«Нейро радио» backend — producer ahead-of-playback + radio API.

Stdlib only. Serves the static front (index.html / app.js / styles.css /
presets.js), exposes the frozen radio contract (/api/presets,
/api/radio/state, /api/radio/mode, /api/radio/played, POST /api/radio/generate
— manual one-shot generation beyond `buffer`, POST /api/radio/generation/pause +
/api/radio/generation/stop — pause/suspend or cancel active generation,
/audio/<id>.<ext>),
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
import inspect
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


# Persistent state DB (history/ready/mode/tracks_dir), atomically rewritten
# on finish/mark_played/update_mode so a server restart does not lose the
# "Сегодня в эфире" history or the user's chosen tracks folder.
STATE_DB_PATH = os.path.join(BASE_DIR, "state_db.json")
_STATE_DB_LOCK = threading.Lock()


def _pool_gpu_fields(port, index):
    """Map a pool to its physical GPU (Vulkan/XPU pair must stay on one card).

    A770 ...0500 (no monitor)  = Vulkan1 = xpu:0 -> pool0 (23765): GGML_VK_VISIBLE_DEVICES=1
    A770 ...8500 (with monitor)= Vulkan0 = xpu:1 -> pool1 (23766): GGML_VK_VISIBLE_DEVICES=0
    """
    if port == 23766:
        gpu = 1
    elif port == 23765:
        gpu = 0
    else:
        gpu = 1 if index == 1 else 0
    if gpu == 1:
        return {"gpu_index": 1, "audio_device": "xpu:1", "ggml_visible": "0"}
    return {"gpu_index": 0, "audio_device": "xpu:0", "ggml_visible": "1"}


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
            **_pool_gpu_fields(port, len(pools)),
        })
    return pools or [{"id": "pool-23765", "label": PORT_LABELS[23765],
                      "url": "http://127.0.0.1:23765", "port": 23765,
                      **_pool_gpu_fields(23765, 0)}]


ACE_POOLS = _parse_pools()
ACE_BASE = ACE_POOLS[0]["url"]  # primary pool (proxy target, legacy name)
# ACE_PROXY_ALLOWLIST_F05
ACE_PROXY_EXACT_PATHS = frozenset({
    "/api/info", "/api/presets", "/api/settings", "/api/launch",
    "/api/models/installed", "/api/model/initialize", "/api/model/wake",
    "/api/library", "/api/sessions",
})
# /api/sessions/<hex-or-uuid id>[/events|song|pcm|audio|cover|metrics]
ACE_PROXY_SESSION_RE = re.compile(
    r"\A/api/sessions/[0-9a-fA-F][0-9a-fA-F-]{0,127}"
    r"(?:/(?:events|song|pcm|audio|cover|metrics))?\Z")
PORT_ENV = int(os.environ.get("RADIO_PORT", "23800"))

# ------------------------------------------------------------ track audio ----
# Finished tracks live in the tracks dir as Ogg Opus (256 kbps by default):
# perceptual-quality transparent, ~10x smaller than the 24-bit/48 kHz WAV the
# generator writes (a 9-minute track is ~11 MB instead of ~150 MB). The worker
# still produces music.wav inside its session dir; the server transcodes it
# with ffmpeg while publishing. No ffmpeg => the WAV is kept as-is.
# Env: TRACK_AUDIO_FORMAT=opus|wav, TRACK_OPUS_BITRATE=<kbps 32..510>,
#      TRACK_FFMPEG / TRACK_FFPROBE (explicit tool paths).
AUDIO_EXT_WAV = ".wav"
AUDIO_EXT_OPUS = ".opus"
AUDIO_EXTS = (AUDIO_EXT_WAV, AUDIO_EXT_OPUS)
AUDIO_MIME = {AUDIO_EXT_WAV: "audio/wav", AUDIO_EXT_OPUS: "audio/ogg"}


def _env_int(name, default, lo, hi):
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except Exception:
        value = default
    return max(lo, min(hi, value))


TRACK_AUDIO_FORMAT = (os.environ.get("TRACK_AUDIO_FORMAT") or "opus").strip().lower()
TRACK_OPUS_BITRATE = _env_int("TRACK_OPUS_BITRATE", 256, 32, 510)
FFMPEG_FIXED = os.environ.get("TRACK_FFMPEG") or r"C:\ffmpeg\bin\ffmpeg.exe"
FFPROBE_FIXED = os.environ.get("TRACK_FFPROBE") or r"C:\ffmpeg\bin\ffprobe.exe"


def _find_tool(name, fixed):
    """ffmpeg/ffprobe lookup: PATH first, then the explicit fallback path."""
    found = shutil.which(name)
    if found:
        return found
    return fixed if fixed and os.path.isfile(fixed) else None


def _track_audio_ext():
    """Extension for NEW tracks: .opus unless WAV was explicitly requested."""
    return AUDIO_EXT_WAV if TRACK_AUDIO_FORMAT == "wav" else AUDIO_EXT_OPUS


def _audio_url(track_id, path):
    """URL of a stored track; the extension follows the file on disk."""
    return f"/audio/{track_id}{os.path.splitext(path)[1].lower()}"


def _track_file(track_id, dirs=None, prefer_ext=None):
    """Locate a stored track file in dirs (default: current tracks dir, then prev)."""
    exts = [e for e in (prefer_ext,) + AUDIO_EXTS if e in AUDIO_EXTS]
    for directory in ([get_tracks_dir(), get_prev_tracks_dir()] if dirs is None else dirs):
        if not directory:
            continue
        for ext in dict.fromkeys(exts):
            path = os.path.join(directory, f"{track_id}{ext}")
            if os.path.isfile(path):
                return path
    return None


def _transcode_to_opus(wav_src, out_path, bitrate_kbps=None):
    """Encode wav_src -> out_path (Ogg Opus) atomically; raises on failure."""
    ffmpeg = _find_tool("ffmpeg", FFMPEG_FIXED)
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")
    tmp = out_path + ".part"
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", wav_src, "-vn", "-map_metadata", "-1",
        "-c:a", "libopus", "-b:a", f"{bitrate_kbps or TRACK_OPUS_BITRATE}k",
        "-vbr", "on", "-f", "opus", tmp,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=900)
        if proc.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip()[-200:]
            raise RuntimeError(f"ffmpeg rc={proc.returncode}: {tail}")
        os.replace(tmp, out_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out_path


def _audio_duration_sec(path):
    """Duration in seconds of a stored track: WAV header, else ffprobe."""
    if path.lower().endswith(AUDIO_EXT_WAV):
        try:
            with wave.open(path, "rb") as w:
                return round(w.getnframes() / (w.getframerate() or 1), 2)
        except Exception:
            pass
    ffprobe = _find_tool("ffprobe", FFPROBE_FIXED)
    if not ffprobe:
        return None
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, timeout=60)
        if proc.returncode != 0:
            return None
        return round(float(proc.stdout.decode("utf-8", "replace").strip()), 2)
    except Exception:
        return None


# ------------------------------------------------------ track metadata ------
# Every track keeps its full generation recipe forever: the exact worker
# payload, the idea (source/model/args), the pick, the mode settings snapshot,
# the worker result and the published audio facts. It lives in the track
# record under `generation` (so the API shows it) and durably in a small
# `<tracks_dir>/<id>.json` sidecar next to the audio file. Sidecars are never
# pruned: they outlive audio pruning, the HISTORY_KEEP window and a lost
# state_db, and orphan recovery rebuilds full records from them instead of
# synthetic id stubs.
TRACK_META_EXT = ".json"
TRACK_META_SCHEMA = 1
TRACK_META_FILL_KEYS = (
    "seed", "finished_at", "caption", "lyrics", "genre_label", "vocal_gender", "bpm",
    "duration_sec", "requested_duration_sec", "target_energy", "title", "source",
    "ace_id", "pick_seq",
)


def _sidecar_path(track_id, directory=None):
    return os.path.join(directory or get_tracks_dir(), f"{track_id}{TRACK_META_EXT}")


def _write_track_sidecar(record, directory=None):
    """Atomically persist one track's metadata record as <id>.json. Never raises."""
    tid = record.get("id") if isinstance(record, dict) else None
    if not tid:
        return False
    path = _sidecar_path(tid, directory)
    try:
        payload = copy.deepcopy(record)
        payload["meta_schema"] = TRACK_META_SCHEMA
        payload["meta_saved_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        tmp = path + ".tmp"
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        with open(tmp, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except Exception as exc:
        _log(f"[meta] sidecar write failed id={tid} ({type(exc).__name__}: {exc})")
        return False


def _read_track_sidecar(track_id, directory=None):
    """Load <id>.json metadata sidecar. Explicit directory or current, then prev."""
    for directory_path in ([directory] if directory else [get_tracks_dir(), get_prev_tracks_dir()]):
        if not directory_path:
            continue
        path = os.path.join(directory_path, f"{track_id}{TRACK_META_EXT}")
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("id"):
                return data
        except Exception:
            continue
    return None


def _sync_record_with_audio(record, tdir=None):
    """Point audio_url at the file on disk; mark audio_missing when it is gone."""
    tid = record.get("id")
    path = _track_file(tid, dirs=[tdir or get_tracks_dir()]) if tid else None
    if path:
        record["audio_url"] = _audio_url(tid, path)
        record.pop("audio_missing", None)
    else:
        record["audio_url"] = None
        if record.get("status") in ("ready", "played"):
            record["audio_missing"] = True
    return record


def _enrich_record_from_sidecar(record, tdir=None):
    """Fill a db record's missing metadata from its <id>.json sidecar."""
    tid = record.get("id")
    if not tid:
        return record
    side = _read_track_sidecar(tid, directory=tdir or get_tracks_dir())
    if not side:
        return record
    if not record.get("generation") and isinstance(side.get("generation"), dict):
        record["generation"] = copy.deepcopy(side["generation"])
    stub_title = f"Трек {tid}"
    for key in TRACK_META_FILL_KEYS:
        current = record.get(key)
        is_stub = ((key == "title" and current == stub_title)
                   or (key == "source" and current == "orphan-wav"))
        if (current in (None, "") or is_stub) and side.get(key) not in (None, ""):
            record[key] = copy.deepcopy(side[key])
    return record


def _backfill_sidecars(tdir, ready, history):
    """Write <id>.json for every known track that does not have one yet."""
    written = 0
    for record in list(ready) + list(history):
        if not isinstance(record, dict) or not record.get("id"):
            continue
        if os.path.isfile(_sidecar_path(record["id"], tdir)):
            continue
        if _write_track_sidecar(record, tdir):
            written += 1
    return written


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


def _load_state_db():
    """Load state_db.json ({} on any error). The tracks_dir stored there is
    validated like any user choice; it only wins if the dir exists."""
    try:
        with open(STATE_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return data


_PERSISTED_DB = _load_state_db()
_saved_tracks_dir = _PERSISTED_DB.get("tracks_dir")
if isinstance(_saved_tracks_dir, str) and _saved_tracks_dir.strip():
    _norm, _err = _validate_tracks_path(_saved_tracks_dir)
    if not _err and os.path.isdir(_norm):
        _prev_tracks_dir = _current_tracks_dir
        _current_tracks_dir = _norm
        print(f"[storage] tracks_dir restored from state_db: {_norm}", flush=True)
    elif not _err:
        print(f"[storage] saved tracks_dir {_norm} missing; keeping {_current_tracks_dir}", flush=True)
    else:
        print(f"[storage] saved tracks_dir ignored ({_err})", flush=True)
_db_turbo = _PERSISTED_DB.get("turbo")
if isinstance(_db_turbo, bool):
    _db_turbo_default = os.environ.get("RADIO_TURBO_DEFAULT", "").strip() in ("1", "true", "True")
    if _db_turbo != _db_turbo_default:
        print(f"[turbo] state_db turbo={_db_turbo} differs from env/default "
              f"{_db_turbo_default}; keeping env/default (process not auto-spawned)", flush=True)
os.makedirs(_current_tracks_dir, exist_ok=True)
if _track_audio_ext() == AUDIO_EXT_OPUS:
    if _find_tool("ffmpeg", FFMPEG_FIXED):
        print(f"[storage] new tracks: opus {TRACK_OPUS_BITRATE} kbps "
              f"(ffmpeg: {_find_tool('ffmpeg', FFMPEG_FIXED)})", flush=True)
    else:
        print("[storage] ffmpeg not found: new tracks stay WAV "
              "(set TRACK_FFMPEG to enable opus)", flush=True)
else:
    print("[storage] new tracks: wav (TRACK_AUDIO_FORMAT=wav)", flush=True)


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
    """Switch the active tracks directory, migrating existing track files.

    Creates + probes the new dir, switches the global, then copies every
    *.wav / *.opus old->new (verify size) and deletes the original only on
    success. Same directory = no-op. Returns (ok, error).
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
        names = [f for f in os.listdir(old) if f.lower().endswith(AUDIO_EXTS + (TRACK_META_EXT,))]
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
    print(f"[storage] tracks_dir switched {old} -> {norm} (migrated {moved} file(s))", flush=True)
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
ACE_PYTHON = os.environ.get("ACE_PYTHON", os.path.join(BASE_DIR, ".venv", "Scripts", "python.exe"))
ACE_MODELS = os.environ.get("ACE_MODELS", r"T:\models\acemusic")
# Flash precision the worker loads the models with (options.flash_precision:
# BF16/8-bit/4-bit/FP8/MXFP8); empty leaves the runtime default. Pinned in the
# track's generation recipe so a silent change in a runtime update stays visible.
FLASH_PRECISION = (os.environ.get("RADIO_FLASH_PRECISION") or "").strip()
if FLASH_PRECISION not in ("BF16", "8-bit", "4-bit", "FP8", "MXFP8"):
    FLASH_PRECISION = ""
_RUNTIME_VERSION = {}


def runtime_package_version(package="acemusic"):
    """Version the worker venv has installed for `package`, or None.

    The server runs on the system interpreter while the package lives next to
    ACE_PYTHON, so its dist-info is read instead of imported. Cached: the
    runtime does not change while the radio runs.
    """
    if package in _RUNTIME_VERSION:
        return _RUNTIME_VERSION[package]
    version = None
    venv = os.path.dirname(os.path.dirname(os.path.abspath(ACE_PYTHON)))
    roots = [os.path.join(venv, "Lib", "site-packages")]
    lib = os.path.join(venv, "lib")
    if os.path.isdir(lib):
        roots.extend(os.path.join(lib, name, "site-packages") for name in sorted(os.listdir(lib)))
    for root in roots:
        if not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            if not (entry.startswith(package + "-") and entry.endswith(".dist-info")):
                continue
            try:
                with open(os.path.join(root, entry, "METADATA"), encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.lower().startswith("version:"):
                            version = line.split(":", 1)[1].strip() or None
                            break
            except OSError:
                continue
            if version:
                break
        if version:
            break
    _RUNTIME_VERSION[package] = version
    return version


ACE2_OUT = os.path.join(BASE_DIR, "ace2-outputs")
_sec_lock = threading.Lock()
_sec = {"proc": None, "pid": None, "managed": False, "status": "stopped", "attempts": 0, "log_fh": None, "generation": 0}

def secondary_status():
    with _sec_lock:
        data = dict(_sec)
    proc = data.get("proc")
    if proc is not None and data.get("status") in ("ready", "starting"):
        try:
            if proc.poll() is not None:
                with _sec_lock:
                    if _sec.get("proc") is proc:
                        _sec.update({"status": "down", "proc": None, "pid": None, "managed": False})
                with _sec_lock:
                    data = dict(_sec)
        except Exception:
            pass
    return data

def _sec_set(**kw):
    with _sec_lock:
        _sec.update(kw)

def _pool_info_ok(pool):
    """Headless backend: a pool is usable while its per-GPU worker process is alive."""
    try:
        return GEN.is_alive(pool)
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
    """TURBO secondary: start the headless per-GPU worker for pool[1] (A770 with monitor:
    Vulkan0 / xpu:1, GGML_VK_VISIBLE_DEVICES=0). No acemusic.exe is involved."""
    if len(ACE_POOLS) < 2:
        return
    pool = ACE_POOLS[1]
    with _sec_lock:
        if _sec["status"] in ("starting", "ready", "external"):
            return
        _sec["status"] = "starting"
        my_gen = _sec.get("generation", 0)
    def _still_mine():
        with _sec_lock:
            return _sec.get("generation", 0) == my_gen and _sec.get("status") == "starting"
    try:
        if not _still_mine():
            return
        info = GEN.ensure_started(pool, timeout=180)
        if not _still_mine():
            try:
                GEN.stop(pool)
            except Exception:
                pass
            return
        proc = GEN.process(pool)
        with _sec_lock:
            if _sec.get("generation", 0) != my_gen or _sec.get("status") != "starting":
                try:
                    GEN.stop(pool)
                except Exception:
                    pass
                return
            _sec.update({
                "proc": proc, "pid": getattr(proc, "pid", None), "managed": True,
                "status": "ready", "log_fh": None,
                "attempts": _sec.get("attempts", 0) + 1,
            })
        _log(f"[turbo] headless worker ready pid={getattr(proc, 'pid', None)} pool={pool.get('id')} "
             f"GGML={pool.get('ggml_visible')} xpu={pool.get('audio_device')}")
        STATE.wake_all()
    except Exception as e:
        if _still_mine():
            _sec_set(status="down", proc=None, pid=None, managed=False)
        try:
            GEN.stop(pool)
        except Exception:
            pass
        _log(f"[turbo] ensure_secondary failed ({type(e).__name__}): {_safe_error_text(e)[:160]}")

def stop_secondary(reason="turbo-off"):
    """Stop the per-GPU headless worker of pool[1] (frees the second card)."""
    with _sec_lock:
        _sec["generation"] = _sec.get("generation", 0) + 1
        _sec["status"] = "stopped"
        proc, pid, managed = _sec.get("proc"), _sec.get("pid"), _sec.get("managed")
        fh = _sec.get("log_fh")
        _sec.update({"proc": None, "pid": None, "managed": False, "status": "stopped", "log_fh": None, "attempts": 0})
    if len(ACE_POOLS) > 1:
        pool = ACE_POOLS[1]
        try:
            if GEN.is_alive(pool):
                GEN.stop(pool)
                _log(f"[turbo] stopped headless worker pool={pool.get('id')} pid={pid} ({reason})")
        except Exception as e:
            _log(f"[turbo] stop headless worker failed ({type(e).__name__})")
    if fh:
        try: fh.close()
        except Exception: pass
    STATE.wake_all()

def normalize_sampler(v):
    s = str(v).strip().lower() if v is not None else ""
    return s if s in {"ab3", "midpoint", "euler16", "euler", "euler50"} else "ab3"

# Canonical steps per sampler: applied in update_mode when a sampler arrives
# without an explicit steps value.
SAMPLER_DEFAULT_STEPS = {"ab3": 15, "midpoint": 16, "euler16": 16,
                         "euler": 16, "euler50": 50}

SETTLED_STATUSES = {"complete", "paused", "stopped", "failed"}
TRACK_TIMEOUT_SEC = 25 * 60          # per-track generation timeout (25 min)
POLL_INTERVAL_SEC = 0.7
ERROR_PAUSE_SEC = 5
MAX_PLAYED_KEPT = 30                 # cleanup trigger: played > 30 or files > ~30
MAX_FILES_KEPT = 30
HISTORY_KEEP = 60                    # in-memory history cap (records only, files pruned)


# --------------------------------------------------------------- persistence --
# state_db.json: {"mode": {...}, "turbo": bool, "tracks_dir": str,
#                 "ready": [track...], "history": [track...]}
# Written atomically (tmp + os.replace) by RadioState._save_db() under the
# state lock, called at the end of finish_generating / mark_played /
# update_mode (and prune when it nulled audio_urls).

def _wav_duration_for_db(path):
    """Legacy alias: duration of a stored track file (WAV, Opus, ...)."""
    return _audio_duration_sec(path)


def _orphan_timestamp(tid, audio_path, side, tracks_dir):
    """Sort/created timestamp for a recovered record: sidecar time, else file mtime."""
    if isinstance(side, dict):
        for key in ("created_at", "started_at", "played_at"):
            raw = side.get(key)
            if isinstance(raw, str) and raw:
                try:
                    return datetime.datetime.fromisoformat(raw).timestamp()
                except Exception:
                    pass
    for path in (audio_path, os.path.join(tracks_dir, f"{tid}{TRACK_META_EXT}")):
        try:
            if path and os.path.isfile(path):
                return os.path.getmtime(path)
        except Exception:
            continue
    return 0.0


def _orphan_histories_from_dir(tracks_dir, known_ids):
    """On-disk track recovery for restarted servers / switched folders.

    Candidates are audio files (`<12hex>.opus` / `<12hex>.wav`) and metadata
    sidecars (`<12hex>.json`) in tracks_dir whose id is not in known_ids. A
    sidecar restores the FULL record saved when the track was generated
    (title, caption, lyrics, generation recipe, ...); an audio file without a
    sidecar falls back to an id-stub record. Recovered records join history as
    played (a sidecar marked failed stays failed), with audio_url=None and
    audio_missing=True when the audio file is gone. Ordered oldest first,
    matching live append order.
    """
    out = []
    try:
        names = os.listdir(tracks_dir)
    except Exception:
        return out
    audio_by_id = {}
    meta_by_id = {}
    for name in names:
        m = re.fullmatch(r"([0-9a-f]{12})\.(?:wav|opus)", name, re.IGNORECASE)
        if m:
            tid = m.group(1).lower()
            if tid in known_ids:
                continue
            path = os.path.join(tracks_dir, name)
            try:
                mtime = os.path.getmtime(path)
            except Exception:
                continue
            if tid not in audio_by_id or audio_by_id[tid][0] < mtime:
                audio_by_id[tid] = (mtime, path)
            continue
        m = re.fullmatch(r"([0-9a-f]{12})\.json", name, re.IGNORECASE)
        if m:
            tid = m.group(1).lower()
            if tid not in known_ids:
                meta_by_id[tid] = os.path.join(tracks_dir, name)

    for tid in sorted(set(audio_by_id) | set(meta_by_id)):
        audio_path = (audio_by_id.get(tid) or (None, None))[1]
        side = None
        if tid in meta_by_id:
            try:
                with open(meta_by_id[tid], "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict) and data.get("id"):
                    side = data
            except Exception:
                side = None
        base_ts = _orphan_timestamp(tid, audio_path, side, tracks_dir)
        base_iso = datetime.datetime.fromtimestamp(base_ts).isoformat(timespec="seconds")
        if side:
            rec = copy.deepcopy(side)
            rec.pop("meta_schema", None)
            rec.pop("meta_saved_at", None)
            rec["id"] = tid
            status = rec.get("status")
            rec["status"] = status if status in ("played", "failed") else "played"
            rec.setdefault("title", f"Трек {tid}")
            for key in ("genre_id", "genre_label", "goal", "lang", "vocal_gender", "bpm",
                        "requested_duration_sec", "started_at", "ace_id", "error",
                        "pool_id", "pool_port", "target_energy", "pick_seq"):
                rec.setdefault(key, None)
            rec.setdefault("caption", "")
            rec.setdefault("lyrics", "")
            rec.setdefault("created_at", base_iso)
            rec.setdefault("started_at", rec.get("created_at"))
            rec.setdefault("source", "sidecar")
            if rec["status"] == "played":
                rec["played_at"] = rec.get("played_at") or base_iso
        else:
            rec = {
                "id": tid,
                "title": f"Трек {tid}",
                "genre_id": None,
                "genre_label": None,
                "goal": None,
                "lang": None,
                "vocal_gender": None,
                "bpm": None,
                "duration_sec": None,
                "requested_duration_sec": None,
                "started_at": base_iso,
                "caption": "",
                "lyrics": "",
                "audio_url": None,
                "status": "played",
                "created_at": base_iso,
                "played_at": base_iso,
                "ace_id": None,
                "error": None,
                "source": "orphan-wav",
                "pool_id": None,
                "pool_port": None,
                "target_energy": None,
                "progress": None,
            }
        if audio_path:
            rec["audio_url"] = _audio_url(tid, audio_path)
            rec.pop("audio_missing", None)
            if rec.get("duration_sec") is None:
                rec["duration_sec"] = _audio_duration_sec(audio_path)
        else:
            rec["audio_url"] = None
            if rec.get("status") == "played":
                rec["audio_missing"] = True
        rec["progress"] = None
        out.append((base_ts, rec))
    out.sort(key=lambda kv: kv[0])
    return [rec for _, rec in out]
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


# Headless per-GPU generator manager (no acemusic.exe serve in the critical path).
sys.path.insert(0, BASE_DIR)
try:
    from headless_generator import (GeneratorManager, GeneratorError as _GeneratorError,  # noqa: E402
                                    GenerationCancelled)
    GEN = GeneratorManager(
        BASE_DIR, ACE_PYTHON, ACE_MODELS, os.path.join(BASE_DIR, "generator_worker.py"), log_fn=_log,
    )
except Exception as _e:  # pragma: no cover - keep server importable for tests
    _GeneratorError = RuntimeError
    class _MissingGen:
        def _fail(self, *a, **kw):
            raise RuntimeError(f"headless generator unavailable: {type(_e).__name__}: {_e}")
        is_alive = status = ensure_started = health = generate = stop = stop_all = discard = _fail
        process = lambda self, *a, **kw: None
    GEN = _MissingGen()
    print(f"[gen] headless generator import failed ({type(_e).__name__}); generation disabled", flush=True)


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

def fallback_idea(goal, genre, lang, vocal_gender, instruments=None):
    """Internal caption/lyrics when NeuralDeep is unavailable.

    Lyrics stay empty for vocal tracks on purpose: a half-baked template
    produces crooked text. The caption carries all musical direction, and
    AceMusic still writes its own lyrics from the caption/genre/lang.
    """
    energy = goal.get("energy_en", "")
    tags = genre.get("caption_tags", "")
    parts = [p for p in (energy, tags) if p]
    instrument_ids = P.normalize_instruments(instruments)
    instrument_tag_list = P.instrument_tags(instrument_ids)
    if instrument_tag_list:
        parts.append("featuring " + ", ".join(instrument_tag_list))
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
            "language": lang, "source": "fallback",
            "instruments": instrument_ids}


def _ensure_instrument_caption(caption, instruments):
    """Guarantee every requested instrument tag is in the English caption.

    Case-insensitive substring check; missing tags are appended once as
    ", featuring <tag>, <tag>" so a second pass is a no-op (idempotent).
    The caption is otherwise left as the planner wrote it — no forced
    lead-in prefix: which instrument carries the lead is the planner's call.
    """
    text = str(caption or "").strip()
    tags = P.instrument_tags(instruments)
    if not tags:
        return text
    low = text.lower()
    missing = [tag for tag in tags if tag.lower() not in low]
    if not missing:
        return text
    suffix = "featuring " + ", ".join(missing)
    return f"{text}, {suffix}" if text else suffix


def _plan_caption_option(caption):
    """`plan_caption` для acemusic или None (если значение непригодно).

    LM сначала пишет собственный «план» (CoT) со своим описанием, и без
    plan_caption DiT и музыкальные токены условливаются ИМ (caption_source
    "cot"), а не нашим caption — акценты инструментов и стиль терялись.
    plan_caption подставляет наш caption в план (replace_cot_caption).
    Ограничения acemusic/options.py: ≤2048 символов, без model-маркеров,
    не placeholder; пробелы схлопываются, как делает validate_options.
    """
    cap = " ".join(str(caption or "").split())
    if not cap or len(cap) > 2048:
        return None
    if cap.casefold() in ("n/a", "none", "null"):
        return None
    if re.search(r"</?think>|<\|[^|]*\|>", cap):
        return None
    return cap


def _fallback_phrase():
    return random.choice(P.TITLE_FALLBACK_PHRASES)


def _title_key(value):
    s = str(value or "").casefold().replace("ё", "е")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_TITLE_BANNED = {_title_key(x) for x in (
    "Focus and Work", "Deep Work", "Deep Current", "Golden Hour Drive",
    "Work and Focus", "Deep Focus", "Night Drive", "Morning Coffee",
    "Chill Vibes", "Lost in Thought", "City Lights", "Neon Dreams",
    "Фокус и работа", "Глубокая работа", "Глубокий поток",
)}
_TITLE_ADJ_EN = [
    "Velvet", "Amber", "Quiet", "Paper", "Silver", "Hollow", "Gentle",
    "Dusty", "Soft", "Faded", "Distant", "Slow", "Sunlit", "Muted", "Pale",
    "Copper", "Indigo", "Warm", "Lazy", "Drifting", "Crimson", "Hushed",
    "Low", "Afterglow", "Rainwashed", "Tender",
]
_TITLE_NOUN_EN = [
    "Static", "Lantern", "Avenue", "Window", "Garden", "Tide", "Echo",
    "Signal", "Letters", "Sidewalk", "Harbor", "Postcard", "Motel",
    "Skyline", "Cassette", "Bloom", "Horizon", "Ferry", "Attic", "Rooftop",
    "Orbit", "Meadow", "Lighthouse", "Cinema", "Station", "Feather",
]
_TITLE_ADJ_RU = [
    "Тихий", "Медленный", "Тёплый", "Вечерний", "Далёкий", "Лунный",
    "Бархатный", "Янтарный", "Бледный", "Мягкий", "Северный", "Ночной",
    "Старый", "Домашний", "Туманный", "Светлый", "Последний", "Ленивый",
    "Стеклянный", "Медовый", "Синий", "Розовый", "Уютный", "Забытый",
]
_TITLE_NOUN_RU = [
    "Огонь", "Дождь", "Ветер", "Город", "Дом", "Берег", "Снег", "Свет",
    "Сад", "Путь", "Мост", "Поезд", "Окно", "Двор", "Остров", "Трамвай",
    "Закат", "Рассвет", "Туман", "Плед", "Чай", "Пластинка", "Улица",
    "Река", "Тень", "Причал",
]


def _unique_title(title, genre, lang, recent_titles=None):
    used = set()
    for item in recent_titles or []:
        key = _title_key(item)
        if key:
            used.add(key)
    cleaned = str(title or "").strip().strip("\"'«»").strip()
    key = _title_key(cleaned)
    if cleaned and len(cleaned) <= 90 and key not in _TITLE_BANNED and key not in used:
        return cleaned
    adjs, nouns = (_TITLE_ADJ_RU, _TITLE_NOUN_RU) if lang == "ru" else (_TITLE_ADJ_EN, _TITLE_NOUN_EN)
    for _ in range(400):
        candidate = f"{random.choice(adjs)} {random.choice(nouns)}"
        ck = _title_key(candidate)
        if ck not in _TITLE_BANNED and ck not in used:
            return candidate
    base = f"{random.choice(adjs)} {random.choice(nouns)}"
    i = 2
    while _title_key(f"{base} {i}") in used:
        i += 1
    return f"{base} {i}"


def _recent_titles_for_prompt(limit=40):
    out = []
    with STATE.lock:
        gens = list(STATE.generating_by_id.values()) if STATE.generating_by_id else (
            [STATE.generating] if STATE.generating else [])
        for t in list(reversed(STATE.history[-limit:])) + STATE.ready + gens:
            if not isinstance(t, dict):
                continue
            title = str(t.get("title") or "").strip()
            if not title or title in ("Генерация…",) or title.startswith("Трек "):
                continue
            if title not in out:
                out.append(title)
            if len(out) >= limit:
                break
    return out


def build_idea(goal_id, genre_id, lang, vocal_gender, duration_sec=None, bpm_hint=None,
               recent_titles=None, instruments=None):
    """Ask NeuralDeep (if present), else the fallback. Never raises."""
    goal = P.GOAL_BY_ID.get(goal_id, P.GOAL_BY_ID["mix"])
    genre = P.GENRE_BY_ID.get(genre_id, P.GENRES[0])
    instrument_ids = P.normalize_instruments(instruments)
    if NEURALDEEP_OK and _neuraldeep is not None:
        try:
            _nd_kwargs = {}
            if duration_sec is not None:
                _nd_kwargs["duration_sec"] = duration_sec
            if bpm_hint is not None:
                _nd_kwargs["bpm_hint"] = bpm_hint
            if recent_titles:
                _nd_kwargs["recent_titles"] = list(recent_titles)
            if instrument_ids:
                _nd_kwargs["instruments"] = list(instrument_ids)
            _call_kwargs = dict(
                goal_id=goal_id,
                goal_label=goal.get("label", goal_id),
                genre_id=genre_id,
                genre_label_ru=genre.get("label", genre_id),
                genre_label_en=genre.get("label_en", genre_id),
                lang=lang,
                vocal_gender=vocal_gender,
            )
            # Check the signature once instead of catching TypeError, which
            # would repeat a live NeuralDeep call on an unrelated error.
            try:
                _sig = inspect.signature(_neuraldeep.generate_idea)
                _params = _sig.parameters
                _has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in _params.values())
                if not _has_var_kw:
                    _call_kwargs = {k: v for k, v in _call_kwargs.items() if k in _params}
                    _nd_kwargs = {k: v for k, v in _nd_kwargs.items() if k in _params}
            except (TypeError, ValueError):
                pass
            idea = _neuraldeep.generate_idea(**_call_kwargs, **_nd_kwargs)
            if isinstance(idea, dict) and idea.get("caption"):
                idea.setdefault("source", "neuraldeep")
                idea.setdefault("language", lang)
                idea["instruments"] = list(instrument_ids)
                # Safety net when an older neuraldeep module did not cover the tags.
                idea["caption"] = _ensure_instrument_caption(
                    idea.get("caption"), instrument_ids)
                return idea
            _log("[neuraldeep] returned no caption; falling back")
        except Exception as e:
            _log(f"[neuraldeep] generate_idea failed ({type(e).__name__}); falling back")
    return fallback_idea(goal, genre, lang, vocal_gender, instruments=instrument_ids)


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


MIN_TRACK_DURATION_SEC = 180
# Five minutes: the Flash DiT was evaluated on 768-frame windows (30.72 s) and
# whole-song renders over 8-9 minutes showed audible degradation, so the radio
# no longer asks for tracks past 300 s.
MAX_TRACK_DURATION_SEC = 300


def _min_duration_sec(settings):
    """settings.duration is a MINIMUM: clamp 180..300, junk/bool/missing -> 180."""
    v = _as_int(settings.get("duration")) if isinstance(settings, dict) else None
    return _clamp(v, MIN_TRACK_DURATION_SEC, MAX_TRACK_DURATION_SEC) if v is not None else MIN_TRACK_DURATION_SEC


def _choose_requested_duration_sec(settings, *sources, rng=None):
    """Uniform random int in [max(180, settings.duration), 300]; honours an
    already-chosen requested_duration_sec from track/pick (raised to minimum)."""
    lo = _min_duration_sec(settings)
    for src in sources:
        if isinstance(src, dict):
            v = _as_int(src.get("requested_duration_sec"))
            if v is not None:
                return _clamp(max(v, lo), MIN_TRACK_DURATION_SEC, MAX_TRACK_DURATION_SEC)
    r = rng if rng is not None else random
    return r.randint(lo, MAX_TRACK_DURATION_SEC)


def _valid_settings(settings, base):
    """Invalid values keep base (old/default); sampler normalized as before."""
    out = dict(base) if isinstance(base, dict) else {}
    if not isinstance(settings, dict):
        out["duration"] = _min_duration_sec(out)
        out["instruments"] = P.normalize_instruments(out.get("instruments", []))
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
        if v is not None:
            out["duration"] = _clamp(v, MIN_TRACK_DURATION_SEC, MAX_TRACK_DURATION_SEC)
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
    # Sampler/steps pairing is canonical everywhere (including restore):
    # ab3=15, midpoint/euler16/euler=16, euler50=50.
    out["sampler"] = normalize_sampler(out.get("sampler", "ab3"))
    out["steps"] = SAMPLER_DEFAULT_STEPS.get(out["sampler"], 15)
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
    # instruments: user-picked instrument accents (ids from presets.INSTRUMENTS).
    # An explicit key (even junk) is normalized; absent keeps the cleaned base.
    if "instruments" in settings:
        out["instruments"] = P.normalize_instruments(settings.get("instruments"))
    else:
        out["instruments"] = P.normalize_instruments(out.get("instruments", []))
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

# Manual «Сгенерировать»: how many one-shot extra slots (beyond `buffer`) may
# be queued at once. Each POST /api/radio/generate adds one; the slot is
# consumed when a worker claims it in RadioState.try_claim_pool_start.
EXTRA_GEN_LIMIT = 5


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
        self.extra_generations = 0  # manual «Сгенерировать» slots beyond buffer (pending)
        # Управление генерацией: пауза (активные заморожены, новые не стартуют)
        # и эпоха отмены для ручного «Стоп».
        self.generation_paused = False
        self._cancel_epoch = 0
        self.history = []      # played (and failed) tracks, newest last
        self._sidecars_backfilled = False
        try:
            self._restore_from_db(_PERSISTED_DB)
        except Exception as _e:
            print(f"[state] restore from state_db failed ({type(_e).__name__}); starting empty", flush=True)
        # Per-pool wake events: a single shared Event loses wakeups when
        # one worker clears it before the others re-check.
        self._wake_by_pool = {p["id"]: threading.Event() for p in ACE_POOLS}
        # Legacy alias (primary pool event); prefer wake_pool/wait_pool.
        self.wake = self._wake_by_pool[ACE_POOLS[0]["id"]]
        self._pick_counter = 0   # monotonic pick_seq source (under lock)
        # Resume pick_seq after a restart: restored ready/history keep their old
        # sequence numbers, so new picks must start above the highest one.
        for _t in list(self.ready) + list(self.history):
            _seq = _t.get("pick_seq") if isinstance(_t, dict) else None
            if isinstance(_seq, int) and not isinstance(_seq, bool) and _seq > self._pick_counter:
                self._pick_counter = _seq
        # Sequencing state (PLAYBOOK): last picks + arc position.
        self.seq_lock = threading.Lock()
        self.seq_history = []        # [{genre,lang,gender,energy,bpm,target_energy}]
        self.arc_pos = 0
        self.last_vocal_gender = None  # 'f' | 'm' | None
        self.sleep_prev_bpm = None
        _seed = (self.mode.get("settings") or {}).get("seed", -1)
        self.rng = random.Random(_seed if isinstance(_seed, int) and _seed >= 0 else None)

    # -- persistence ---------------------------------------------------------
    def _restore_from_db(self, db):
        """Restore mode/settings, ready (WAVs present in the CURRENT tracks_dir;
        missing audio is kept but marked unavailable) and history (played +
        failed) from state_db.json,
        then recover orphan WAVs on disk as played history records.
        Turbo is deliberately NOT restored: main() applies the
        env/default logic, so a saved turbo=True never silently spawns
        the secondary process on boot."""
        if not isinstance(db, dict):
            return
        # Пауза генерации переживает рестарт сервера (как и выбор треков dir).
        if db.get("generation_paused") is True:
            self.generation_paused = True
        mode = db.get("mode") if isinstance(db.get("mode"), dict) else {}
        if mode.get("goal") in P.GOAL_BY_ID:
            self.mode["goal"] = mode["goal"]
        if mode.get("lang") in ("all", "ru", "en", "instrumental"):
            self.mode["lang"] = mode["lang"]
        if "genre_id" in mode:
            gid = mode.get("genre_id")
            if gid is None or gid in P.GENRE_BY_ID:
                self.mode["genre_id"] = gid
        _buf = _as_int(mode.get("buffer"))
        if _buf is not None:
            self.mode["buffer"] = max(1, min(5, _buf))
        if isinstance(mode.get("settings"), dict):
            merged = _valid_settings(mode["settings"], dict(P.DEFAULT_MODE["settings"]))
            if "diversity" in mode["settings"]:
                merged["diversity"] = _valid_diversity(
                    mode["settings"].get("diversity"), base=merged.get("diversity"))
            self.mode["settings"] = merged
        tdir = get_tracks_dir()
        seen = set()
        for t in db.get("history") or []:
            if not isinstance(t, dict) or not t.get("id"):
                continue
            if t.get("status") not in ("played", "failed") or t["id"] in seen:
                continue
            seen.add(t["id"])
            rec = copy.deepcopy(t)
            _enrich_record_from_sidecar(rec, tdir)
            _sync_record_with_audio(rec, tdir)
            self.history.append(rec)
        restored_ready = 0
        for t in db.get("ready") or []:
            if not isinstance(t, dict) or not t.get("id") or t["id"] in seen:
                continue
            seen.add(t["id"])
            rec = copy.deepcopy(t)
            rec["status"] = "ready"
            _enrich_record_from_sidecar(rec, tdir)
            _ready_path = _track_file(t["id"], dirs=[tdir])
            if _ready_path:
                rec["audio_url"] = _audio_url(t["id"], _ready_path)
                rec.pop("audio_missing", None)
            else:
                # Keep the record, but mark it unavailable instead of silently losing it.
                rec["audio_url"] = None
                rec["audio_missing"] = True
            self.ready.append(rec)
            restored_ready += 1
        orphans = _orphan_histories_from_dir(tdir, seen)
        self.history.extend(orphans)
        # Every known track gets a durable <id>.json metadata sidecar (backfill
        # for records restored from state_db that predate the sidecars).
        if not self._sidecars_backfilled:
            self._sidecars_backfilled = True
            _backfill_sidecars(tdir, self.ready, self.history)
        if db.get("history") or db.get("ready") or orphans:
            print(f"[state] restored history={len(self.history)} ready={restored_ready} "
                  f"orphans={len(orphans)} tracks_dir={tdir}", flush=True)

    def recover_orphans(self):
        """Recover WAVs unknown to history/ready (call after a tracks_dir
        switch; at boot _restore_from_db already did this pass)."""
        with self.lock:
            seen = {t.get("id") for t in self.ready + self.history if t.get("id")}
            orphans = _orphan_histories_from_dir(get_tracks_dir(), seen)
            if orphans:
                self.history.extend(orphans)
                self._save_db_locked()
                print(f"[state] recovered {len(orphans)} orphan WAV(s) from {get_tracks_dir()}", flush=True)

    def _save_db_locked(self):
        """Atomic snapshot write. Caller MUST hold self.lock. Never raises:
        a failed save must not break generation/playback."""
        try:
            data = {
                "mode": {
                    "goal": self.mode.get("goal"),
                    "lang": self.mode.get("lang"),
                    "genre_id": self.mode.get("genre_id"),
                    "buffer": self.mode.get("buffer"),
                    "settings": copy.deepcopy(self.mode.get("settings") or {}),
                },
                "turbo": bool(self.mode.get("turbo", False)),
                "generation_paused": bool(getattr(self, "generation_paused", False)),
                "tracks_dir": get_tracks_dir(),
                "ready": copy.deepcopy(self.ready),
                "history": copy.deepcopy(self.history[-HISTORY_KEEP:]),
            }
            # Strip transient progress, then write tmp + os.replace.
            for _t in data["ready"] + data["history"]:
                if isinstance(_t, dict):
                    _t["progress"] = None
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            with _STATE_DB_LOCK:
                tmp = STATE_DB_PATH + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, STATE_DB_PATH)
        except Exception as _e:
            print(f"[state] save_db failed ({type(_e).__name__})", flush=True)

    # -- wake helpers ------------------------------------------------------
    def wake_event(self, pool_id):
        ev = self._wake_by_pool.get(pool_id)
        if ev is None:
            ev = threading.Event()
            self._wake_by_pool[pool_id] = ev
        return ev

    def wake_pool(self, pool_id):
        self.wake_event(pool_id).set()

    def wake_all(self):
        for ev in list(self._wake_by_pool.values()):
            ev.set()

    def wait_pool(self, pool_id, timeout=None):
        # Fallback timeout stays even when woken: callers re-check under lock.
        return self.wake_event(pool_id).wait(timeout=timeout)

    def clear_pool(self, pool_id):
        self.wake_event(pool_id).clear()

    # -- snapshots ---------------------------------------------------------
    def snapshot(self):
        # Under lock: only grab refs/counters/mode copy. Deepcopy of tracks,
        # _port_listening probes and storage_state() run AFTER release so a
        # slow disk/network never blocks workers holding STATE.lock.
        with self.lock:
            turbo_on = bool(self.mode.get("turbo", False))
            try:
                buf_target = max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                buf_target = 3
            mode_goal = self.mode["goal"]
            mode_lang = self.mode["lang"]
            mode_genre = self.mode["genre_id"]
            mode_buffer = self.mode["buffer"]
            settings_ref = self.mode["settings"]
            ready_ref = list(self.ready)
            history_ref = list(self.history[-HISTORY_KEEP:])
            gen_tracks_ref = list(self.generating_by_id.values()) or (
                [self.generating] if self.generating else [])
            primary_id = self.pool_busy.get(ACE_POOLS[0]["id"])
            gen_primary_ref = self.generating_by_id.get(primary_id) or (
                gen_tracks_ref[0] if gen_tracks_ref else None)
            pool_busy_copy = dict(self.pool_busy)
            starting_count = self._starting
            pending_extra = max(0, int(getattr(self, "extra_generations", 0) or 0))
            gen_paused = bool(getattr(self, "generation_paused", False))
            gen_ids = set(self.generating_by_id.keys())

        def _copy(obj):
            for _ in range(5):
                try:
                    return copy.deepcopy(obj)
                except RuntimeError:
                    time.sleep(0.01)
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
                    sec_status = "down"
            except Exception:
                pass
        pools_out = []
        for idx, p in enumerate(ACE_POOLS if turbo_on else ACE_POOLS[:1]):
            cur = pool_busy_copy.get(p["id"])
            busy = cur is not None and cur in gen_ids
            if idx == 0:
                pstatus, pmanaged = GEN.status(p), False
            else:
                pstatus, pmanaged = sec_status, sec_managed
            pools_out.append({
                "id": p["id"], "label": p["label"], "port": p["port"],
                "busy": busy, "current_track_id": cur if busy else None,
                "status": pstatus, "managed": pmanaged,
            })
        return {
            "mode": {
                "goal": mode_goal,
                "lang": mode_lang,
                "genre_id": mode_genre,
                "buffer": mode_buffer,
                "turbo": turbo_on,
                "settings": _copy(settings_ref),
            },
            "cache": {
                "ready_count": len(ready_ref),
                "generating_count": len(gen_tracks_ref),
                "buffer_target": buf_target,
                "starting_count": starting_count,
                "extra_generations": pending_extra,
                "generation_paused": gen_paused,
                "pools_secondary_status": sec_status,
            },
            "pools": pools_out,
            "storage": storage_state(),
            "now_playing": _copy(ready_ref[0]) if ready_ref else None,
            "ready": _copy(ready_ref),
            "generating": _copy(gen_primary_ref),
            "generating_tracks": _copy(gen_tracks_ref),
            "history": _copy(history_ref),
        }
    def ahead_plus_generating(self):
        """Buffer fill: tracks ahead of playback + generating.

        ready[0] is exposed as now_playing and is already being played, so it
        does not occupy the "tracks ahead" (buffer) reserve. Counting it made
        the dispatcher stop at ready=[current, next] even though only one
        track was actually ahead of playback.
        """
        with self.lock:
            gen_n = len(self.generating_by_id) if self.generating_by_id \
                else (1 if self.generating else 0)
            return max(0, len(self.ready) - 1) + gen_n

    def buffer_target(self):
        with self.lock:
            try:
                return max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                return 3

    def request_extra_generation(self, count=1):
        """Manual «Сгенерировать»: запросить N треков сверх buffer.

        Счётчик ожидающих ручных слотов; слот забирается в
        try_claim_pool_start, когда очередь уже заполнена (in_flight >= buffer).
        Пока в очереди есть свободные буферные слоты, ручные не тратятся.
        """
        with self.lock:
            try:
                n = int(count)
            except Exception:
                n = 1
            if n < 1:
                n = 1
            pend = int(getattr(self, "extra_generations", 0) or 0)
            self.extra_generations = min(EXTRA_GEN_LIMIT, max(0, pend) + n)
            return self.extra_generations

    def pending_extra_generations(self):
        with self.lock:
            return max(0, int(getattr(self, "extra_generations", 0) or 0))

    def is_generation_paused(self):
        with self.lock:
            return bool(getattr(self, "generation_paused", False))

    def set_generation_paused(self, paused):
        """Пауза генерации: активные заморожены, новые не стартуют даже при
        пустой очереди. Флаг переживает рестарт (state_db)."""
        with self.lock:
            self.generation_paused = bool(paused)
            self._save_db_locked()
        self.wake_all()

    def cancel_epoch(self):
        """Номер эпохи отмены: растёт на каждый ручной «Стоп»."""
        with self.lock:
            return int(getattr(self, "_cancel_epoch", 0) or 0)

    def request_stop_generation(self):
        """Стоп активной генерации: эпоха для планировщика идеи + cancel воркеров."""
        with self.lock:
            self._cancel_epoch = int(getattr(self, "_cancel_epoch", 0) or 0) + 1
            return self._cancel_epoch

    def cancel_generating(self, track):
        """Убрать остановленную пользователем генерацию из state.

        В историю («failed») не пишем: это ручная отмена, а не сбой. Слот пула
        освобождается, чтобы продюсер мог взять другой трек.
        """
        tid = track.get("id") if isinstance(track, dict) else track
        with self.lock:
            self.generating_by_id.pop(tid, None)
            for pid, cur in list(self.pool_busy.items()):
                if cur == tid:
                    self.pool_busy[pid] = None
            if self.generating is not None and self.generating.get("id") == tid:
                self.generating = self.generating_by_id.get(
                    self.pool_busy.get(ACE_POOLS[0]["id"])) or (
                    next(iter(self.generating_by_id.values()), None))
        self.wake_all()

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

        GPU priority (TURBO): pool-23765 (primary) always takes a needed
        track. pool-23766 (secondary) is allowed only on queue hunger:
        no ready track ahead of now_playing, primary already busy, and the
        buffer still has a free slot. So a single requested next track never
        alternates between GPUs.
        """
        with self.lock:
            if getattr(self, "generation_paused", False):
                return False
            if self.pool_busy.get(pool_id) is not None:
                return False
            try:
                target = max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                target = 3
            gen_n = len(self.generating_by_id) if self.generating_by_id \
                else (1 if self.generating else 0)
            ahead_ready = max(0, len(self.ready) - 1)  # ready[0] = now_playing
            in_flight = ahead_ready + gen_n + self._starting
            extra = max(0, int(getattr(self, "extra_generations", 0) or 0))
            if in_flight >= target:
                # Очередь заполнена: слот выдаём только по ручному запросу
                # «Сгенерировать» и расходуем один такой запрос.
                if extra <= 0:
                    return False
            primary_id = ACE_POOLS[0].get("id") if ACE_POOLS else None
            if pool_id != primary_id:
                if not bool(self.mode.get("turbo", False)):
                    return False
                primary_busy = (primary_id is not None and
                                self.pool_busy.get(primary_id) is not None)
                # Queue hunger: zero ready tracks ahead of playback; the
                # secondary helps only when primary is already occupied.
                if ahead_ready != 0 or not primary_busy:
                    return False
            if extra > 0 and in_flight >= target:
                self.extra_generations = extra - 1
            self._starting += 1
            self.pool_busy[pool_id] = "__starting__"
            return True

    def release_pool_start(self, pool_id):
        with self.lock:
            if self.pool_busy.get(pool_id) == "__starting__":
                if self._starting > 0:
                    self._starting -= 1
                self.pool_busy[pool_id] = None

    def transfer_generating_pool(self, track_id, from_pool_id, to_pool):
        """TURBO fallback: move an in-flight generating track to the other free pool."""
        to_pool_id = to_pool.get("id")
        with self.lock:
            if not to_pool_id or self.pool_busy.get(to_pool_id) is not None:
                return False
            if self.pool_busy.get(from_pool_id) == track_id:
                self.pool_busy[from_pool_id] = None
            self.pool_busy[to_pool_id] = track_id
            t = self.generating_by_id.get(track_id)
            if t is not None:
                t["pool_id"] = to_pool_id
                t["pool_port"] = to_pool.get("port")
            if self.generating is not None and self.generating.get("id") == track_id:
                self.generating["pool_id"] = to_pool_id
                self.generating["pool_port"] = to_pool.get("port")
            return True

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
        storage_choice = None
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
                    if settings.get("sampler") is not None and settings.get("steps") is None:
                        merged["steps"] = SAMPLER_DEFAULT_STEPS.get(
                            merged.get("sampler"), 15)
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
                    storage_choice = _choice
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
        # Storage migration copies WAV files: keep it OUTSIDE STATE.lock so
        # snapshot/claim/progress never stall for seconds/minutes.
        if storage_choice is not None:
            _path, _err = _resolve_storage_choice(storage_choice)
            if _err:
                _log(f"[storage] mode tracks ignored ({_err}); keeping {get_tracks_dir()}")
            elif _path:
                _ok, _e2 = set_tracks_dir(_path)  # migration inside set_tracks_dir
                if not _ok:
                    _log(f"[storage] switch failed ({_e2}); keeping {get_tracks_dir()}")
        with self.lock:
            self._save_db_locked()
        self.wake_all()
        self.recover_orphans()

    def mark_played(self, track_id):
        with self.lock:
            for i, t in enumerate(self.ready):
                if t.get("id") == track_id:
                    t = self.ready.pop(i)
                    t["status"] = "played"
                    t["played_at"] = t.get("played_at") or datetime.datetime.now().isoformat(timespec="seconds")
                    self.history.append(t)
                    _write_track_sidecar(t)
                    break
            else:
                # idempotent: already played / unknown id -> no-op
                pass
            self._save_db_locked()
        self.wake_all()

    def set_generating(self, track, pool_id=None):
        with self.lock:
            if not track.get("started_at"):
                track["started_at"] = datetime.datetime.now().isoformat(timespec="seconds")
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
            track.setdefault("started_at", track.get("created_at") or datetime.datetime.now().isoformat(timespec="seconds"))
            if track.get("status") == "ready":
                seq = track.get("pick_seq")
                if isinstance(seq, int) and not isinstance(seq, bool):
                    _idx = len(self.ready)
                    for _i, _t in enumerate(self.ready):
                        _s = _t.get("pick_seq") if isinstance(_t, dict) else None
                        if isinstance(_s, int) and not isinstance(_s, bool) and _s > seq:
                            _idx = _i
                            break
                    self.ready.insert(_idx, track)
                else:
                    self.ready.append(track)
            elif track.get("status") in ("failed", "played"):
                self.history.append(track)
            self._save_db_locked()
        # Durable metadata for this track whatever its outcome (ready/failed).
        _write_track_sidecar(track)
        self.wake_all()

    def prune(self):
        """Delete oldest played track files (wav/opus) when played>30 or files>30. Records stay."""
        tdir = get_tracks_dir()
        pdir = get_prev_tracks_dir()
        with self.lock:
            played = [t for t in self.history if t.get("status") == "played"]
            over_played = max(0, len(played) - MAX_PLAYED_KEPT)
            victims = played[:over_played] if over_played else []
            # count files on disk (cheap, small dir)
            try:
                files = [f for f in os.listdir(tdir) if f.lower().endswith(AUDIO_EXTS)]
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
                    for _ext in AUDIO_EXTS:
                        try:
                            os.remove(os.path.join(_d, f"{tid}{_ext}"))
                            break
                        except Exception:
                            continue
                    else:
                        continue
                    break
            with self.lock:
                t["audio_url"] = None
                if t.get("status") == "played":
                    t["audio_missing"] = True
        if victims:
            with self.lock:
                self._save_db_locked()
        # also trim any stray oldest files with no record overlap (rare)
        try:
            files = [f for f in os.listdir(tdir) if f.lower().endswith(AUDIO_EXTS)]
            if len(files) > MAX_FILES_KEPT:
                paths = sorted((os.path.join(tdir, f) for f in files),
                               key=lambda p: _safe_mtime(p))
                for p in paths[:len(paths) - MAX_FILES_KEPT]:
                    tid = os.path.splitext(os.path.basename(p))[0]
                    try:
                        os.remove(p)
                    except Exception:
                        continue
                    # do not leave history records pointing at a deleted file
                    with self.lock:
                        for _t in self.history:
                            if (isinstance(_t, dict) and _t.get("id") == tid
                                    and _t.get("audio_url")):
                                _t["audio_url"] = None
                                _t["audio_missing"] = True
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


def generate_one_track(mode, track=None, pool=None, pick=None, cancel_check=None):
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
    prov_started_at = (track.get("started_at") if isinstance(track, dict) else None) or datetime.datetime.now().isoformat(timespec="seconds")

    with STATE.seq_lock:
        _duration_sec = _choose_requested_duration_sec(settings, track, pick, mode.get("settings"), rng=STATE.rng)
    requested_duration_sec = _duration_sec
    recent_titles = _recent_titles_for_prompt()
    idea = build_idea(
        goal_id, genre_id, lang, vocal_gender,
        duration_sec=_duration_sec,
        bpm_hint=int(pick_bpm) if pick_bpm else None,
        recent_titles=recent_titles,
        instruments=settings.get("instruments") or [],
    )
    # Ручной «Стоп» мог прийти, пока планировщик идей был в работе.
    if cancel_check is not None and cancel_check():
        raise GenerationCancelled("generation cancelled during planning")
    caption = (idea.get("caption") or "").strip()
    if pick_bpm:
        _bpm_int = int(pick_bpm)
        if re.search(r"\d+(?:\.\d+)?(\s*BPM)", caption, re.I):
            caption = re.sub(r"\d+(?:\.\d+)?(\s*BPM)", f"{_bpm_int}\\1", caption, flags=re.I)
        else:
            caption = f"{caption}, {_bpm_int} BPM" if caption else f"{_bpm_int} BPM"
    lyrics = (idea.get("lyrics") or "").strip()
    title = _unique_title((idea.get("title") or "").strip(), genre, lang, recent_titles)
    idea["title"] = title
    if lang in ("ru", "en"):
        source_lang = lang
    elif lang == "instrumental":
        source_lang = "instrumental"
    else:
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
        "requested_duration_sec": requested_duration_sec,
        "started_at": track.get("started_at") or prov_started_at,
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

    # ---- headless per-GPU generation (no acemusic.exe / no HTTP) -----------
    duration = requested_duration_sec
    payload = {
        "caption": caption,
        "lyrics": lyrics,
        "abc": False,
        "music": True,
        # Streaming (the evaluated recipe): the DiT renders 768-frame windows
        # with redo=16, so its context stays inside the trained window and a
        # seam every 20.48 s is local instead of a whole-song pass.
        "streaming": True,
        "duration": duration,
        "seed": settings.get("seed", -1),
        "sampler": normalize_sampler(settings.get("sampler", "ab3")),
        "steps": settings.get("steps", 15),
        "redo": settings.get("redo", 16),
        "score_batch": settings.get("score_batch", 4),
        "cfg_scale": 1.0,
        "concurrency": 1,
    }
    if source_lang in ("ru", "en"):
        payload["language"] = source_lang
    if pick_bpm:
        payload["bpm"] = int(pick_bpm)
    if FLASH_PRECISION:
        payload["flash_precision"] = FLASH_PRECISION
    # Без plan_caption LM-план сам пишет описание и DiT условливается им
    # (caption_source "cot") — наш caption с акцентами инструментов до модели
    # не доходил. plan_caption ставит наш текст в план как условие.
    _plan_cap = _plan_caption_option(caption)
    if _plan_cap:
        payload["plan_caption"] = _plan_cap
    # Full generation recipe, persisted with the track record and in the
    # <id>.json metadata sidecar (see TRACK METADATA block): exactly what was
    # asked from the idea generator and from the worker, with what settings.
    generation = {
        "options": copy.deepcopy(payload),
        "idea": {
            "source": idea.get("source", "fallback"),
            "model": (getattr(_neuraldeep, "MODEL", None)
                      if (_neuraldeep is not None and idea.get("source") == "neuraldeep") else None),
            "language": idea.get("language"),
            "duration_sec": _duration_sec,
            "bpm_hint": int(pick_bpm) if pick_bpm else None,
            "recent_titles": list(recent_titles or []),
            "instruments": list(idea.get("instruments") or []),
        },
        "pick": {
            "genre_id": genre_id,
            "lang": lang,
            "vocal_gender": vocal_gender,
            "bpm": int(pick_bpm) if pick_bpm else None,
            "target_energy": pick_target_energy,
            "pick_seq": track.get("pick_seq"),
        },
        "mode": {
            "goal": goal_id,
            "lang": mode.get("lang"),
            "genre_id": mode.get("genre_id"),
            "buffer": mode.get("buffer"),
            "settings": copy.deepcopy(settings),
        },
        "worker": {
            "pool_id": pool.get("id"),
            "pool_port": pool.get("port"),
            "generator": os.environ.get("RADIO_GENERATOR", "headless"),
            # Pinned runtime identity: an update that swapped the package
            # version or the loaded precision stops being a silent change.
            "acemusic": runtime_package_version(),
            "flash_precision": FLASH_PRECISION or None,
        },
        "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    track["generation"] = generation
    # plan_caption intentionally NOT sent.
    def _on_progress(ev):
        prog = _normalize_progress({"stage": ev.get("stage"), "current": ev.get("current"),
                                    "total": ev.get("total")})
        if prog is not None:
            track["progress"] = prog
            STATE.set_progress(track_id, prog)

    result = None
    last_exc = None
    for attempt in range(2):
        if cancel_check is not None and cancel_check():
            raise GenerationCancelled("generation cancelled before worker start")
        try:
            result = GEN.generate(pool, track_id, payload, progress_cb=_on_progress,
                                  timeout=TRACK_TIMEOUT_SEC)
            break
        except Exception as exc:
            last_exc = exc
            transient = bool(getattr(exc, "transient", False))
            if attempt == 0 and transient:
                _log(f"gen retry id={track_id} pool={pool.get('id')} ({_safe_error_text(exc)[:120]})")
                time.sleep(2)
                continue
            if transient and STATE.is_turbo() and len(ACE_POOLS) > 1:
                other = next((p for p in ACE_POOLS if p.get("id") != pool.get("id")), None)
                if other is not None and STATE.transfer_generating_pool(track_id, pool.get("id"), other):
                    _log(f"gen fallback id={track_id} {pool.get('id')} -> {other.get('id')}")
                    pool = other
                    track["pool_id"] = pool.get("id")
                    track["pool_port"] = pool.get("port")
                    try:
                        result = GEN.generate(pool, track_id, payload, progress_cb=_on_progress,
                                              timeout=TRACK_TIMEOUT_SEC)
                        break
                    except Exception as exc2:
                        last_exc = exc2
            raise
    if result is None:
        raise last_exc or RuntimeError("generation failed")
    ace_id = str(result.get("session_id") or track_id)
    track["ace_id"] = ace_id
    meta = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    wav_src = result.get("wav")
    session_dir = result.get("session_dir")
    if not wav_src or not os.path.isfile(wav_src):
        if session_dir:
            GEN.discard(pool, session_dir)
        raise RuntimeError("headless generator returned no wav file")
    track["progress"] = None
    generation["result"] = {
        "ace_id": ace_id,
        "session_id": result.get("session_id") or ace_id,
        "samples": result.get("samples"),
        "duration_sec": result.get("duration_sec"),
        "music_tokens": result.get("music_tokens"),
        "wav_gain": result.get("wav_gain"),
        "wav_bytes": os.path.getsize(wav_src),
        "seed": result.get("seed"),
        "metadata": copy.deepcopy(meta),
        "attempts": attempt + 1,
        "runtime": {
            "acemusic": runtime_package_version(),
            "flash_precision": FLASH_PRECISION or None,
            "streaming": payload.get("streaming"),
        },
    }
    # The seed actually used: the worker resolves -1 and reports it in `done`;
    # metadata may echo it too; otherwise the requested payload seed stands.
    _seed_used = result.get("seed")
    if _seed_used is None:
        _seed_used = _metadata_value(meta, "seed", "seed_used", "used_seed")
    if _seed_used is not None:
        try:
            track["seed"] = int(_seed_used)
        except Exception:
            pass
    if track.get("seed") is None:
        track["seed"] = payload.get("seed")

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

    # ---- publish the track audio into the current tracks dir (atomic) ------
    # New tracks are stored as Ogg Opus (TRACK_OPUS_BITRATE kbps); the WAV the
    # worker wrote is transcoded and then dropped with the session dir. When
    # ffmpeg is unavailable the WAV itself is published instead.
    out_dir = get_tracks_dir()
    os.makedirs(out_dir, exist_ok=True)
    out_path = None
    try:
        if _track_audio_ext() == AUDIO_EXT_OPUS:
            opus_path = os.path.join(out_dir, f"{track_id}{AUDIO_EXT_OPUS}")
            try:
                out_path = _transcode_to_opus(wav_src, opus_path)
            except Exception as exc:
                _log(f"gen publish: opus encode failed id={track_id} ({exc}); keeping WAV")
                out_path = None
        if out_path is None:
            out_path = os.path.join(out_dir, f"{track_id}{AUDIO_EXT_WAV}")
            tmp_path = out_path + ".part"
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            try:
                os.replace(wav_src, tmp_path)
            except Exception:
                shutil.move(wav_src, tmp_path)
            os.replace(tmp_path, out_path)
    finally:
        if session_dir:
            GEN.discard(pool, session_dir)

    if track["duration_sec"] is None:
        track["duration_sec"] = result.get("duration_sec") or _audio_duration_sec(out_path)
    track["audio_url"] = _audio_url(track_id, out_path)
    track["status"] = "ready"
    _ext = os.path.splitext(out_path)[1].lower()
    generation["audio"] = {
        "file": os.path.basename(out_path),
        "ext": _ext,
        "format": "opus" if _ext == AUDIO_EXT_OPUS else "wav",
        "opus_bitrate_kbps": TRACK_OPUS_BITRATE if _ext == AUDIO_EXT_OPUS else None,
        "bytes": os.path.getsize(out_path) if os.path.isfile(out_path) else None,
    }
    generation["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    track["finished_at"] = generation["finished_at"]
    # Durable metadata copy next to the audio (the state_db record may be
    # trimmed by HISTORY_KEEP or lost; the sidecar is never pruned).
    _write_track_sidecar(track)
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
    epoch0 = STATE.cancel_epoch()
    try:
        pick = _make_pick(mode)
        with STATE.lock:
            STATE._pick_counter += 1
            pick["pick_seq"] = STATE._pick_counter
        _pick_settings = _valid_settings(mode.get("settings") or {}, dict(P.DEFAULT_SETTINGS))
        with STATE.seq_lock:
            pick["requested_duration_sec"] = _choose_requested_duration_sec(_pick_settings, rng=STATE.rng)
        prov = {
            "id": uuid.uuid4().hex[:12], "title": "Генерация…",
            "genre_id": pick.get("genre_id"), "genre_label": "", "goal": mode.get("goal", "mix"),
            "lang": pick.get("lang"), "vocal_gender": pick.get("vocal_gender"),
            "bpm": pick.get("bpm"), "duration_sec": None, "caption": "", "lyrics": "",
            "requested_duration_sec": pick.get("requested_duration_sec"),
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "audio_url": None, "status": "generating", "progress": None,
            "target_energy": pick.get("target_energy"),
            "pick_seq": pick.get("pick_seq"),
            "pool_id": pool.get("id"), "pool_port": pool.get("port"),
            "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "ace_id": None,
        }
        # Label comes from presets when available; generation fills the rest.
        g = P.GENRE_BY_ID.get(prov["genre_id"]) if hasattr(P, "GENRE_BY_ID") else None
        if g:
            prov["genre_label"] = g.get("label", prov["genre_id"]) or prov["genre_id"]
        STATE.set_generating(prov, pool_id=pool.get("id"))
        finished = generate_one_track(
            mode, prov, pool=pool, pick=pick,
            cancel_check=lambda: STATE.cancel_epoch() != epoch0,
        )
        STATE.finish_generating(finished)
        return finished
    except GenerationCancelled as e:
        # Ручной «Стоп»: воркер убит, трек-заглушку убираем (не в историю).
        if prov is not None:
            STATE.cancel_generating(prov)
            _log(f"gen cancelled id={prov.get('id')} pool={pool.get('id')} ({_safe_error_text(e)[:100]})")
        return None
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
    """One producer worker per GPU pool (headless generator_worker.py per GPU).

    Non-turbo: only pool[0]'s worker generates. Turbo: primary pool[0] is
    always preferred for a needed slot; secondary pool[1] joins only on
    queue hunger (no ready track ahead of playback, primary already busy).
    Total ready+generating never exceeds buffer.
    """
    _log(f"pool worker started id={pool.get('id')} port={pool.get('port')} url={pool.get('url')}")
    _backoff = 2.0
    while True:
        try:
            is_primary = pool.get("id") == ACE_POOLS[0]["id"]
            active = STATE.is_turbo() or is_primary
            # Пауза генерации: ничего не начинаем (и не запускаем воркер) —
            # даже когда очередь опустела и «надо вперёд».
            if STATE.is_generation_paused():
                STATE.wait_pool(pool.get("id"), timeout=1.0)
                STATE.clear_pool(pool.get("id"))
                continue
            if not active:
                STATE.wait_pool(pool.get("id"), timeout=1.0)
                STATE.clear_pool(pool.get("id"))
                continue
            if is_primary:
                if not GEN.is_alive(pool):
                    try:
                        GEN.ensure_started(pool, timeout=60)
                    except Exception as e:
                        _log(f"pool worker {pool.get('id')}: generator start failed "
                             f"({type(e).__name__}): {_safe_error_text(e)[:140]}")
                        STATE.wait_pool(pool.get("id"), timeout=_backoff)
                        STATE.clear_pool(pool.get("id"))
                        _backoff = min(10.0, _backoff * 1.5 if _backoff else 2.0)
                        continue
                    _backoff = 2.0
            elif not GEN.is_alive(pool):
                _sec_st = secondary_status().get("status") if STATE.is_turbo() else "stopped"
                if STATE.is_turbo() and _sec_st in ("stopped", "down"):
                    ensure_secondary_async()
                wait_s = 1.0 if STATE.is_turbo() and _sec_st == "starting" else _backoff
                STATE.wait_pool(pool.get("id"), timeout=wait_s)
                STATE.clear_pool(pool.get("id"))
                _backoff = min(10.0, _backoff * 1.5 if _backoff else 2.0)
                continue
            _backoff = 2.0
            # Ручной слот «Сгенерировать» даёт право взять трек сверх buffer,
            # даже если очередь уже переполнена (ahead > buffer): решает claim.
            if STATE.pending_extra_generations() <= 0 and \
                    STATE.ahead_plus_generating() >= STATE.buffer_target():
                STATE.wait_pool(pool.get("id"), timeout=1.0)
                STATE.clear_pool(pool.get("id"))
                continue

            # Atomically claim this pool (and a buffer slot) before the
            # potentially slow idea call, so turbo workers cannot overshoot.
            if not STATE.try_claim_pool_start(pool.get("id")):
                STATE.wait_pool(pool.get("id"), timeout=1.0)
                STATE.clear_pool(pool.get("id"))
                continue
            try:
                mode = STATE.current_mode()
                _run_one_on_pool(pool, mode)
            finally:
                STATE.release_pool_start(pool.get("id"))
            STATE.prune()
        except Exception as e:
            _log(f"pool worker {pool.get('id')}: track failed ({type(e).__name__}); pausing {ERROR_PAUSE_SEC}s")
            STATE.wait_pool(pool.get("id"), timeout=ERROR_PAUSE_SEC)
            STATE.clear_pool(pool.get("id"))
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


# ---------------------------------------------------- generation control --
def _apply_generation_pause(paused):
    """Заморозить/разморозить активные генерации на всех пулах.

    Трогаем только воркеры, у которых сейчас есть трек в работе: заморозка
    простаивающего процесса подвесила бы следующий job до таймаута.
    """
    for p in ACE_POOLS:
        try:
            worker = GEN.worker(p)
        except Exception:
            continue
        if paused:
            try:
                cur = STATE.pool_current_track_id(p.get("id"))
            except Exception:
                cur = None
            if cur and cur != "__starting__":
                try:
                    worker.suspend()
                except Exception:
                    pass
        else:
            try:
                if worker.is_suspended():
                    worker.resume()
            except Exception:
                pass


def _stop_active_generations():
    """Ручной «Стоп»: эпоха отмены (для планировщика идеи) + cancel воркеров."""
    try:
        STATE.request_stop_generation()
    except Exception:
        pass
    for p in ACE_POOLS:
        try:
            GEN.worker(p).request_cancel()
        except Exception:
            pass


# -------------------------------------------------------------- HTTP handler --

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wav": "audio/wav",
    ".opus": "audio/ogg",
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
                             "storage": storage_presets(),
                             "instruments": P.INSTRUMENTS,
                             "instrument_groups": P.INSTRUMENT_GROUPS,
                             "instrument_limit": P.INSTRUMENT_LIMIT})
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
            STATE.wake_all()
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/played":
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            tid = payload.get("id") or payload.get("track_id")
            if tid:
                STATE.mark_played(str(tid))
            STATE.wake_all()
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/generate":
            # Ручное «Сгенерировать»: один трек сверх buffer, даже если очередь
            # уже заполнена (слот расходуется в try_claim_pool_start).
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            count = _as_int(payload.get("count")) if isinstance(payload, dict) else None
            STATE.request_extra_generation(count or 1)
            STATE.wake_all()
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/generation/pause":
            # Пауза генерации: активные заморожены (suspend процесса-воркера),
            # новые не стартуют, даже если очередь опустела. {paused: true|false}.
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            want = payload.get("paused") if isinstance(payload, dict) else None
            paused = True if want is None else bool(want)
            STATE.set_generation_paused(paused)
            _apply_generation_pause(paused)
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/generation/stop":
            # Ручной «Стоп»: прервать активную генерацию сейчас (kill воркера,
            # трек-заглушка убирается из state, в историю не пишется).
            payload, err = self._read_json_body()
            if err:
                self._send_json({"error": "bad request body"}, err)
                return
            _stop_active_generations()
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
        # /audio/<track_id>.<wav|opus> — track_id is our own 12-hex, never a path.
        # The extension follows the stored file; a legacy .wav URL still
        # resolves to the same track after it was re-encoded to .opus.
        m = re.match(r"^/audio/([A-Za-z0-9_-]+)\.(wav|opus)$", path)
        if not m:
            self._send_json({"error": "bad audio path"}, 400)
            return
        track_id = m.group(1)
        fpath = _track_file(track_id, prefer_ext="." + m.group(2).lower())
        if not fpath:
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
        mime = AUDIO_MIME.get(os.path.splitext(fpath)[1].lower(), "audio/wav")
        self._send_bytes(body, mime, status=status, extra_headers=headers)

    def _send_not_found(self):
        if self.command == "HEAD":
            body = b'{"error": "not found"}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            origin = self._allowed_origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return
        self._send_json({"error": "not found"}, 404)

    def do_PUT(self):
        self._send_not_found()

    def do_DELETE(self):
        self._send_not_found()

    def do_PATCH(self):
        self._send_not_found()

    def do_HEAD(self):
        self._send_not_found()

    def _proxy(self, path, query):
        # /api/ace/<rest>?<qs> -> ACE_BASE/api/<rest>?<qs>
        # ACE_PROXY_ALLOWLIST_F05: strict method+path allowlist, rest -> 404
        rest = path[len("/api/ace"):]  # starts with /
        upstream_path = "/api" + rest
        if self.command not in ("GET", "POST") or (
                upstream_path not in ACE_PROXY_EXACT_PATHS
                and not ACE_PROXY_SESSION_RE.match(upstream_path)):
            self._send_not_found()
            return
        target = upstream_path + (f"?{query}" if query else "")
        body = None
        if self.command == "POST":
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
         f"(generator=headless, neuraldeep={'on' if NEURALDEEP_OK else 'fallback'}, "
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
        try:
            GEN.stop_all()
        except Exception:
            pass
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
