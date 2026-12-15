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
import json
import mimetypes
import os
import random
import re
import socket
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
TRACKS_DIR = os.path.join(BASE_DIR, "tracks")
os.makedirs(TRACKS_DIR, exist_ok=True)

ACE_BASE = os.environ.get("ACE_BASE", "http://127.0.0.1:23765").rstrip("/")
PORT_ENV = int(os.environ.get("RADIO_PORT", "23800"))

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
    print(f"[neuraldeep] import failed ({_e!r}); using internal fallback generator",
          flush=True)


def _log(msg):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


# ------------------------------------------------------------------- presets --
sys.path.insert(0, BASE_DIR)
try:
    import presets as P
except Exception as _e:  # should not happen; keep server bootable anyway
    print(f"[presets] import failed ({_e!r})", flush=True)
    raise

# ------------------------------------------------------------ AceMusic HTTP --

def _ace_request(method, path, body=None, timeout=30):
    """One HTTP call to the local AceMusic backend. Returns (status, bytes)."""
    url = ACE_BASE + path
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


def _ace_json(method, path, body=None, timeout=30):
    status, raw = _ace_request(method, path, body, timeout)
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


def build_idea(goal_id, genre_id, lang, vocal_gender):
    """Ask NeuralDeep (if present), else the fallback. Never raises."""
    goal = P.GOAL_BY_ID.get(goal_id, P.GOAL_BY_ID["mix"])
    genre = P.GENRE_BY_ID.get(genre_id, P.GENRES[0])
    if NEURALDEEP_OK and _neuraldeep is not None:
        try:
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
            _log(f"[neuraldeep] generate_idea failed ({e!r}); falling back")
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


# -------------------------------------------------------------------- state --

class RadioState:
    def __init__(self):
        self.lock = threading.Lock()
        self.mode = {
            "goal": P.DEFAULT_MODE["goal"],
            "lang": P.DEFAULT_MODE["lang"],
            "genre_id": P.DEFAULT_MODE["genre_id"],
            "buffer": P.DEFAULT_MODE["buffer"],
            "settings": dict(P.DEFAULT_MODE["settings"]),
        }
        self.ready = []        # track dicts, status=ready, oldest first
        self.generating = None  # track dict or None
        self.history = []      # played (and failed) tracks, newest last
        self.wake = threading.Event()

    # -- snapshots ---------------------------------------------------------
    def snapshot(self):
        with self.lock:
            return {
                "mode": {
                    "goal": self.mode["goal"],
                    "lang": self.mode["lang"],
                    "genre_id": self.mode["genre_id"],
                    "buffer": self.mode["buffer"],
                    "settings": dict(self.mode["settings"]),
                },
                "now_playing": copy.deepcopy(self.ready[0]) if self.ready else None,
                "ready": copy.deepcopy(list(self.ready)),
                "generating": copy.deepcopy(self.generating),
                "history": copy.deepcopy(list(self.history[-HISTORY_KEEP:])),
            }

    def ready_plus_generating(self):
        with self.lock:
            return len(self.ready) + (1 if self.generating else 0)

    def buffer_target(self):
        with self.lock:
            try:
                return max(0, int(self.mode.get("buffer", 3)))
            except Exception:
                return 3

    def current_mode(self):
        with self.lock:
            return {
                "goal": self.mode.get("goal", "mix"),
                "lang": self.mode.get("lang", "all"),
                "genre_id": self.mode.get("genre_id"),
                "buffer": self.mode.get("buffer", 3),
                "settings": dict(self.mode.get("settings") or {}),
            }

    # -- mutations ---------------------------------------------------------
    def update_mode(self, payload):
        with self.lock:
            m = self.mode
            if isinstance(payload, dict):
                if payload.get("goal") in P.GOAL_BY_ID:
                    m["goal"] = payload["goal"]
                if payload.get("lang") in ("all", "ru", "en", "instrumental"):
                    m["lang"] = payload["lang"]
                if "genre_id" in payload:
                    gid = payload.get("genre_id")
                    m["genre_id"] = gid if (gid is None or gid in P.GENRE_BY_ID) else m["genre_id"]
                if payload.get("buffer") is not None:
                    try:
                        m["buffer"] = max(1, min(10, int(payload["buffer"])))
                    except Exception:
                        pass
                settings = payload.get("settings")
                if isinstance(settings, dict):
                    merged = dict(m.get("settings") or {})
                    for k in ("seed", "sampler", "steps", "redo", "score_batch",
                              "cfg_scale", "duration"):
                        if k in settings and settings[k] is not None:
                            merged[k] = settings[k]
                    m["settings"] = merged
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

    def set_generating(self, track):
        with self.lock:
            self.generating = track

    def finish_generating(self, track):
        with self.lock:
            if self.generating is not None and self.generating.get("id") == track.get("id"):
                self.generating = None
            if track.get("status") == "ready":
                self.ready.append(track)
            elif track.get("status") in ("failed", "played"):
                self.history.append(track)

    def prune(self):
        """Delete oldest played WAVs when played>30 or files>30. Records stay."""
        with self.lock:
            played = [t for t in self.history if t.get("status") == "played"]
            over_played = max(0, len(played) - MAX_PLAYED_KEPT)
            victims = played[:over_played] if over_played else []
            # count files on disk (cheap, small dir)
            try:
                files = [f for f in os.listdir(TRACKS_DIR) if f.endswith(".wav")]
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
                try:
                    os.remove(os.path.join(TRACKS_DIR, f"{tid}.wav"))
                except Exception:
                    pass
            with self.lock:
                t["audio_url"] = None
        # also trim any stray oldest files with no record overlap (rare)
        try:
            files = [f for f in os.listdir(TRACKS_DIR) if f.endswith(".wav")]
            if len(files) > MAX_FILES_KEPT:
                paths = sorted((os.path.join(TRACKS_DIR, f) for f in files),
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


def generate_one_track(mode, track=None):
    """Generate a single track end-to-end, mutating/returning `track`.

    The producer passes a provisional dict it already published as
    `generating`, so the track keeps ONE id from generating -> ready
    (the front-end never sees a phantom id swap).
    """
    goal_id = mode.get("goal", "mix")
    genre_id = pick_genre(mode)
    lang = pick_lang(mode)
    vocal_gender = pick_vocal_gender(lang)
    genre = P.GENRE_BY_ID.get(genre_id, P.GENRES[0])
    settings = dict(P.DEFAULT_SETTINGS)
    settings.update(mode.get("settings") or {})

    idea = build_idea(goal_id, genre_id, lang, vocal_gender)
    caption = (idea.get("caption") or "").strip()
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
        "bpm": None,
        "duration_sec": None,
        "caption": caption,
        "lyrics": lyrics,
        "audio_url": None,
        "status": "generating",
        "created_at": track.get("created_at") or datetime.datetime.now().isoformat(timespec="seconds"),
        "ace_id": None,
        "error": None,
        "source": idea.get("source", "fallback"),
    })
    _log(f"gen start id={track_id} genre={genre_id} lang={lang} "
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
        "sampler": settings.get("sampler", "ab3"),
        "steps": settings.get("steps", 15),
        "redo": settings.get("redo", 16),
        "score_batch": settings.get("score_batch", 4),
        "cfg_scale": settings.get("cfg_scale", 1.0),
        "concurrency": 1,
        "batch": 1,
    }
    status, sess = _ace_json("POST", "/api/sessions", payload, timeout=60)
    ace_id = sess.get("id") if isinstance(sess, dict) else None
    if status >= 400 or not ace_id:
        raise RuntimeError(f"AceMusic session create failed HTTP {status}: "
                           f"{str(sess)[:200]}")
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
            "GET", f"/api/sessions/{ace_id}/events?since={since}&progress=1", timeout=30)
        if status >= 400:
            raise RuntimeError(f"events poll HTTP {status}")
        events = data.get("events") or []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            seq = ev.get("seq")
            if isinstance(seq, int) and seq >= since:
                since = seq + 1
            kind = ev.get("event")
            if kind == "metadata":
                meta = ev
            elif kind == "error":
                raise RuntimeError(f"AceMusic error event: {str(ev)[:200]}")
        # settled?
        st = (data.get("status") or "").lower()
        if st in SETTLED_STATUSES:
            final_status = st
            break
        # also check session snapshot occasionally via last seen status above;
        # sleep between polls
        time.sleep(POLL_INTERVAL_SEC)

    if final_status != "complete":
        raise RuntimeError(f"AceMusic session ended with status={final_status!r}")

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
    out_path = os.path.join(TRACKS_DIR, f"{track_id}.wav")
    last_err = None
    for attempt in range(5):
        try:
            status, raw = _ace_request("GET", f"/api/sessions/{ace_id}/wav", timeout=120)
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
        raise RuntimeError(f"wav download failed: {last_err}")

    if track["duration_sec"] is None:
        track["duration_sec"] = _wav_duration_sec(out_path)
    track["audio_url"] = f"/audio/{track_id}.wav"
    track["status"] = "ready"
    _log(f"gen done  id={track_id} ace={ace_id} bpm={track['bpm']} "
         f"dur={track['duration_sec']} title={track['title'][:60]!r}")
    return track


def producer_loop():
    _log(f"producer started (buffer target from mode, default 3; "
         f"neuraldeep={'on' if NEURALDEEP_OK else 'fallback'})")
    while True:
        try:
            STATE.wake.wait(timeout=1.0)
            STATE.wake.clear()
            # top up until buffer reached
            while True:
                if STATE.ready_plus_generating() >= STATE.buffer_target():
                    break
                mode = STATE.current_mode()

                def _run_one(m=mode):
                    # Publish ONE provisional dict as `generating` immediately
                    # (visible during the NeuralDeep call too), then let
                    # generate_one_track fill the SAME dict/id to completion.
                    prov = {
                        "id": uuid.uuid4().hex[:12], "title": "Генерация…",
                        "genre_id": pick_genre(m), "genre_label": "", "goal": m.get("goal", "mix"),
                        "lang": pick_lang(m), "vocal_gender": None, "bpm": None,
                        "duration_sec": None, "caption": "", "lyrics": "",
                        "audio_url": None, "status": "generating",
                        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        "ace_id": None,
                    }
                    STATE.set_generating(prov)
                    try:
                        finished = generate_one_track(m, prov)
                        STATE.finish_generating(finished)
                        return finished
                    except Exception as e:
                        prov["status"] = "failed"
                        prov["error"] = str(e)[:300]
                        STATE.finish_generating(prov)
                        raise

                try:
                    _run_one()
                except Exception as e:
                    _log(f"producer: track failed ({e!r}); pausing {ERROR_PAUSE_SEC}s")
                    # brief pause, but wake immediately if mode changes
                    STATE.wake.wait(timeout=ERROR_PAUSE_SEC)
                    STATE.wake.clear()
                    break
                STATE.prune()
                # loop again: maybe still below buffer
                if STATE.wake.is_set():
                    break
            STATE.prune()
        except Exception as e:
            _log(f"producer loop error ({e!r}); continuing")
            time.sleep(2)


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
    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return {}

    def _send_bytes(self, body, content_type, status=200, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -- routing ---------------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/presets":
            self._send_json({"goals": P.GOALS, "genres": P.GENRES, "langs": P.LANGS})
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
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/radio/mode":
            payload = self._read_json_body()
            STATE.update_mode(payload)
            STATE.wake.set()
            self._send_json(STATE.snapshot())
        elif path == "/api/radio/played":
            payload = self._read_json_body()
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
        fpath = os.path.join(TRACKS_DIR, f"{track_id}.wav")
        if not os.path.isfile(fpath):
            self._send_json({"error": "audio not found"}, 404)
            return
        size = os.path.getsize(fpath)
        range_hdr = self.headers.get("Range") or ""
        start, end, partial = 0, size - 1, False
        if range_hdr.startswith("bytes=") and size > 0:
            spec = range_hdr[6:].split(",")[0].strip()
            try:
                if "-" in spec:
                    a, b = spec.split("-", 1)
                    if a == "" and b != "":           # suffix range
                        n = int(b)
                        start, end = max(0, size - n), size - 1
                    elif a != "":
                        start = int(a)
                        end = int(b) if b else size - 1
                    end = min(end, size - 1)
                    if start <= end:
                        partial = True
            except Exception:
                partial = False
        length = end - start + 1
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
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if (length > 0 and self.command in ("POST", "PUT", "PATCH")) else None
        try:
            status, raw = _ace_request(self.command, target, body, timeout=120)
        except Exception as e:
            self._send_json({"error": f"proxy to AceMusic failed: {e!r}"}, 502)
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
    t = threading.Thread(target=producer_loop, name="producer", daemon=True)
    t.start()
    _log(f"neuro-radio listening on http://127.0.0.1:{port}  "
         f"(ace={ACE_BASE}, neuraldeep={'on' if NEURALDEEP_OK else 'fallback'}, "
         f"tracks={TRACKS_DIR})")
    print(f"RADIO_PORT={port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log("shutting down (Ctrl+C)")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
