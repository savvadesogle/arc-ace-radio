#!/usr/bin/env python3
"""Contract checks for the «Радио» web app (server on 127.0.0.1:23800).

Stdlib only. Read-only except for one deliberately SAFE POST /api/radio/mode
(goal=mix, lang=all, buffer=3, settings.duration=180 — the server clamps
duration to 180..540, so 180 is the smallest valid minimum) used to probe the
endpoint — heavy generation is never requested. Never talks to AceMusic
(127.0.0.1:23765). Never prints secrets: suspected API keys in scanned files
are masked, and HTTP bodies shown in failures are scrubbed the same way.

Usage:
  python qa/contract_check.py [--base-url URL] [--timeout SEC]
                              [--wait-seconds SEC] [--skip-post-mode]
                              [--test-played] [--offline]

--offline runs only the local (server-independent) checks: file presence,
presets.js frozen IDs, secret scan, node --check. No HTTP request is made.

Exit code: 0 = every executed check passed (SKIP/WARN allowed),
           1 = at least one FAIL (including "server unreachable").
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------- frozen IDs
FROZEN_GOALS = ["mix", "workout", "focus", "chill", "drive", "party", "sleep"]
FROZEN_LANGS = ["all", "ru", "en", "instrumental"]
FROZEN_GENRES = [
    "pop", "rock", "hiphop", "synthwave", "lofi", "house",
    "dnb", "jazz", "indiefolk", "ambient", "orchestral",
    "metal", "punk", "indiealt", "rnb", "funkdisco", "reggae",
    "blues", "country", "chanson", "authorsong", "children",
    "techno", "trance", "dubstep", "classical", "latin", "piano",
]
# Minimum settings.duration the server accepts (it clamps 180..300 and treats
# the value as a MINIMUM track length, not a target).
MIN_DURATION_SEC = 180
MAX_DURATION_SEC = 300

ROOT = Path(__file__).resolve().parent.parent  # ace-radio/
FRONT_FILES = ["index.html", "app.js", "styles.css", "presets.js"]
SCAN_FILES = FRONT_FILES + ["server.py", "presets.py"]  # .env excluded on purpose
STATIC_PATHS = ["/index.html", "/app.js", "/styles.css", "/presets.js"]

# Built by concatenation so this file itself does not contain the literal
# pattern it scans for (it would otherwise flag itself).
_P = "s" + "k-"
MASK = _P + "***"
SECRET_RE = re.compile(_P + r"[A-Za-z0-9_\-]{8,}")

MISSING = object()


def scrub(text: str) -> str:
    """Mask any suspected key material before printing foreign text."""
    return SECRET_RE.sub(MASK, text)


def mask_secret(matched: str) -> str:
    return f"{matched[:3]}*** (len={len(matched)})"


# ------------------------------------------------------------------- reporter
class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.warned = 0
        self.failures: list[str] = []

    def _emit(self, level: str, name: str, detail: str = "") -> None:
        line = f"{level:<5} {name}"
        if detail:
            line += f"  -- {detail}"
        print(line, flush=True)

    def ok(self, name: str, detail: str = "") -> None:
        self.passed += 1
        self._emit("PASS", name, detail)

    def fail(self, name: str, detail: str = "") -> None:
        self.failed += 1
        self.failures.append(name)
        self._emit("FAIL", name, detail)

    def skip(self, name: str, detail: str = "") -> None:
        self.skipped += 1
        self._emit("SKIP", name, detail)

    def warn(self, name: str, detail: str = "") -> None:
        self.warned += 1
        self._emit("WARN", name, detail)

    def summary(self) -> None:
        print("=" * 70, flush=True)
        print(
            f"SUMMARY: {self.passed} passed, {self.failed} failed, "
            f"{self.skipped} skipped, {self.warned} warnings",
            flush=True,
        )
        if self.failures:
            print("Failed checks:", flush=True)
            for name in self.failures:
                print(f"  - {name}", flush=True)


# ----------------------------------------------------------------------- http
def make_opener() -> urllib.request.OpenerDirector:
    # Force direct connections: a stray http_proxy env must not route
    # localhost through some proxy.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(opener, method: str, url: str, *, timeout: float,
         json_body=None, headers=None, read_limit: int = 1 << 20):
    """Return (status, headers dict, body bytes). URLError propagates."""
    hdrs = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read(read_limit)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(read_limit)
        except Exception:
            body = b""
        return exc.code, dict(exc.headers or {}), body


def get_json(opener, url: str, *, timeout: float, rep: Report, name: str):
    """GET + JSON parse. Returns (payload_or_None, raw_status_or_None)."""
    try:
        status, _hdrs, body = http(opener, "GET", url, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail(name, f"request error: {scrub(repr(exc))[:200]}")
        return None, None
    if status != 200:
        snippet = scrub(body.decode("utf-8", "replace"))[:200].replace("\n", " ")
        rep.fail(name, f"HTTP {status}, body: {snippet}")
        return None, status
    try:
        return json.loads(body.decode("utf-8")), status
    except ValueError:
        snippet = scrub(body.decode("utf-8", "replace"))[:200].replace("\n", " ")
        rep.fail(name, f"response is not valid JSON: {snippet}")
        return None, status


def wait_for_server(opener, base: str, wait_seconds: float,
                    timeout: float, rep: Report) -> bool:
    """Poll GET /api/radio/state until any HTTP answer or the deadline."""
    deadline = time.monotonic() + max(wait_seconds, 0.0)
    attempt = 0
    last_err = ""
    probe_timeout = min(timeout, 5.0)
    while True:
        attempt += 1
        try:
            status, _h, _b = http(opener, "GET", base + "/api/radio/state",
                                  timeout=probe_timeout, read_limit=1024)
            rep.ok("server reachable",
                   f"{base} answered HTTP {status} on attempt {attempt}")
            return True
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = scrub(repr(exc))
            if time.monotonic() >= deadline:
                rep.fail(
                    "server reachable",
                    f"{base} unreachable after {attempt} attempt(s) "
                    f"(waited {wait_seconds:.0f}s): {last_err[:200]}",
                )
                return False
            time.sleep(min(2.0, max(0.1, deadline - time.monotonic())))


# --------------------------------------------------------------- local checks
def check_local_files(rep: Report) -> None:
    for name in FRONT_FILES + ["server.py"]:
        path = ROOT / name
        if path.is_file():
            rep.ok(f"file present: {name}", f"{path.stat().st_size} bytes")
        else:
            rep.fail(f"file present: {name}", f"{path} not found")
    presets_py = ROOT / "presets.py"
    if presets_py.is_file():
        rep.ok("file present: presets.py", f"{presets_py.stat().st_size} bytes")
    else:
        rep.skip("file present: presets.py", "absent (optional on the QA side)")


def check_presets_js_ids(rep: Report) -> None:
    path = ROOT / "presets.js"
    if not path.is_file():
        rep.skip("presets.js frozen IDs (static)", "presets.js absent on disk")
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        rep.fail("presets.js frozen IDs (static)", f"cannot read: {exc!r}")
        return
    missing = []
    for fid in FROZEN_GOALS + FROZEN_LANGS + FROZEN_GENRES:
        if f"'{fid}'" not in text and f'"{fid}"' not in text:
            missing.append(fid)
    if missing:
        rep.fail("presets.js frozen IDs (static)",
                 f"IDs not found as literals in presets.js: {missing}")
    else:
        rep.ok("presets.js frozen IDs (static)",
               "all frozen goal/lang/genre IDs present as literals")


def check_secret_scan(rep: Report) -> None:
    for name in SCAN_FILES:
        path = ROOT / name
        name_label = f"secret scan: {name}"
        if not path.is_file():
            rep.skip(name_label, "file absent, nothing to scan")
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            rep.fail(name_label, f"cannot read: {exc!r}")
            continue
        hits = []
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in SECRET_RE.finditer(line):
                hits.append(f"line {lineno}: {mask_secret(m.group(0))}")
        if hits:
            for hit in hits[:20]:
                rep.fail(name_label, f"suspected API key at {hit}")
            if len(hits) > 20:
                rep.fail(name_label, f"... and {len(hits) - 20} more hit(s)")
        else:
            rep.ok(name_label, f"no '{_P}...' key-like strings (file: {name})")


def check_node(rep: Report) -> None:
    app_js = ROOT / "app.js"
    node = shutil.which("node")
    if not app_js.is_file():
        rep.skip("node --check app.js", "app.js absent on disk")
        return
    if not node:
        rep.skip("node --check app.js", "node not found on PATH")
        return
    try:
        proc = subprocess.run(
            [node, "--check", str(app_js)],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        rep.fail("node --check app.js", f"could not run node: {exc!r}"[:200])
        return
    if proc.returncode == 0:
        rep.ok("node --check app.js", "syntax OK")
    else:
        detail = scrub((proc.stderr or proc.stdout or "").strip())[:400]
        rep.fail("node --check app.js", f"exit {proc.returncode}: {detail}")


# -------------------------------------------------------------- schema checks
def type_of(v) -> str:
    return type(v).__name__


def check_frozen(kind: str, ids: list, frozen: list, rep: Report) -> None:
    name = f"GET /api/presets: {kind} frozen IDs exact"
    want = set(frozen)
    got = set(ids)
    missing = [i for i in frozen if i not in got]
    extra = [i for i in ids if i not in want]
    dupes = len(ids) != len(got)
    problems = []
    if missing:
        problems.append(f"missing {missing}")
    if extra:
        problems.append(f"unexpected {extra}")
    if dupes:
        problems.append("duplicate ids")
    if problems:
        rep.fail(name, "; ".join(problems))
    else:
        rep.ok(name, f"{len(ids)} ids match the frozen contract exactly")


def check_presets(payload, rep: Report) -> None:
    if not isinstance(payload, dict):
        rep.fail("GET /api/presets: top level is an object",
                 f"got {type_of(payload)}")
        return
    rep.ok("GET /api/presets: top level is an object")
    expected = {"goals": FROZEN_GOALS, "langs": FROZEN_LANGS,
                "genres": FROZEN_GENRES}
    allowed_top = set(expected) | {"storage"}
    extra_keys = sorted(set(payload) - allowed_top)
    if extra_keys:
        rep.warn("GET /api/presets: no unexpected top-level keys",
                 f"extra keys: {extra_keys}")
    storage = payload.get("storage", MISSING)
    if storage is MISSING:
        rep.fail("GET /api/presets: 'storage' is an object", "key absent")
    elif not isinstance(storage, dict):
        rep.fail("GET /api/presets: 'storage' is an object",
                 f"got {type_of(storage)}")
    else:
        td = storage.get("default_tracks_dir", MISSING)
        drives = storage.get("drives", MISSING)
        problems = []
        if not isinstance(td, str) or not td:
            problems.append(f"default_tracks_dir={type_of(td) if td is not MISSING else 'absent'}")
        if not isinstance(drives, list):
            problems.append(f"drives={type_of(drives) if drives is not MISSING else 'absent'}")
        if problems:
            rep.fail("GET /api/presets: 'storage' is an object", "; ".join(problems))
        else:
            rep.ok("GET /api/presets: 'storage' is an object",
                   f"default_tracks_dir={td!r}, {len(drives)} drive(s)")
    for kind, frozen in expected.items():
        items = payload.get(kind, MISSING)
        label = f"GET /api/presets: '{kind}' is a list"
        if items is MISSING:
            rep.fail(label, "key absent")
            continue
        if not isinstance(items, list):
            rep.fail(label, f"got {type_of(items)}")
            continue
        rep.ok(label, f"{len(items)} item(s)")
        ids: list[str] = []
        item_problems = 0
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                rep.fail(f"GET /api/presets: {kind}[{idx}] is an object",
                         f"got {type_of(item)}")
                item_problems += 1
                continue
            iid = item.get("id", MISSING)
            if iid is MISSING or not isinstance(iid, str) or not iid:
                rep.fail(f"GET /api/presets: {kind}[{idx}].id is a non-empty string",
                         f"got {iid!r}" if iid is not MISSING else "key absent")
                item_problems += 1
            else:
                ids.append(iid)
            lab = item.get("label", MISSING)
            if lab is MISSING:
                rep.warn(f"GET /api/presets: {kind}[{idx}].label present",
                         "no label (front may show raw id)")
            elif not isinstance(lab, str):
                rep.warn(f"GET /api/presets: {kind}[{idx}].label is a string",
                         f"got {type_of(lab)}")
        if item_problems == 0:
            rep.ok(f"GET /api/presets: {kind} items have valid ids")
        check_frozen(kind, ids, frozen, rep)


def _field_type(obj: dict, key: str, ctx: str, rep: Report,
                allowed: tuple, *, required: bool = False) -> None:
    name = f"GET /api/radio/state: {ctx}.{key}"
    val = obj.get(key, MISSING)
    if val is MISSING:
        if required:
            rep.fail(name, "key absent")
        return
    if isinstance(val, bool) and bool not in allowed:
        rep.fail(name, f"got bool, expected {'/'.join(t.__name__ for t in allowed)}")
        return
    if not isinstance(val, allowed):
        rep.fail(name,
                 f"got {type_of(val)}, expected {'/'.join(t.__name__ for t in allowed)}")
    # silent when correct: per-field PASS lines would drown the report;
    # container checks below already confirm presence/types where required.


def check_state(payload, rep: Report):
    """Returns now_playing dict (or None) for follow-up audio/played probes."""
    if not isinstance(payload, dict):
        rep.fail("GET /api/radio/state: top level is an object",
                 f"got {type_of(payload)}")
        return None
    rep.ok("GET /api/radio/state: top level is an object")

    # mode -----------------------------------------------------------------
    mode = payload.get("mode", MISSING)
    if mode is MISSING:
        rep.fail("GET /api/radio/state: 'mode' present", "key absent")
    elif isinstance(mode, dict):
        rep.ok("GET /api/radio/state: 'mode' is an object")
        seen = [k for k in ("goal", "lang", "genre_id") if k in mode]
        if not seen:
            rep.warn("GET /api/radio/state: mode.goal/lang/genre_id",
                     "mode object has none of goal/lang/genre_id keys")
        for k in ("goal", "lang", "genre_id"):
            _field_type(mode, k, "mode", rep, (str, type(None)))
    elif isinstance(mode, str):
        rep.warn("GET /api/radio/state: 'mode' is an object",
                 f"mode is a plain string: {mode!r}")
    else:
        rep.fail("GET /api/radio/state: 'mode' is an object or string",
                 f"got {type_of(mode)}")

    # now_playing ----------------------------------------------------------
    now_playing = payload.get("now_playing", MISSING)
    np_dict = None
    if now_playing is MISSING:
        rep.fail("GET /api/radio/state: 'now_playing' present", "key absent")
    elif now_playing is None:
        rep.ok("GET /api/radio/state: 'now_playing' is null",
               "nothing playing yet (acceptable during generation)")
    elif isinstance(now_playing, dict):
        rep.ok("GET /api/radio/state: 'now_playing' is an object")
        np_dict = now_playing
        _field_type(now_playing, "id", "now_playing", rep, (str, int), required=True)
        _field_type(now_playing, "title", "now_playing", rep, (str,))
        _field_type(now_playing, "genre_id", "now_playing", rep, (str,))
        _field_type(now_playing, "lang", "now_playing", rep, (str,))
        for k in ("audio_url", "url", "audio"):
            _field_type(now_playing, k, "now_playing", rep, (str,))
        if "genre_id" in now_playing and isinstance(now_playing["genre_id"], str):
            if now_playing["genre_id"] not in FROZEN_GENRES:
                rep.warn("GET /api/radio/state: now_playing.genre_id is frozen",
                         f"{now_playing['genre_id']!r} not in frozen genres")
    else:
        rep.fail("GET /api/radio/state: 'now_playing' is an object or null",
                 f"got {type_of(now_playing)}")

    # ready ----------------------------------------------------------------
    ready = payload.get("ready", MISSING)
    ready_items: list = []
    if ready is MISSING:
        rep.fail("GET /api/radio/state: 'ready' present", "key absent")
    elif not isinstance(ready, list):
        rep.fail("GET /api/radio/state: 'ready' is a list", f"got {type_of(ready)}")
    else:
        rep.ok("GET /api/radio/state: 'ready' is a list", f"{len(ready)} item(s)")
        ready_items = ready
        for idx, item in enumerate(ready[:5]):
            if not isinstance(item, dict):
                rep.warn(f"GET /api/radio/state: ready[{idx}] is an object",
                         f"got {type_of(item)}")
                break

    # generating -----------------------------------------------------------
    gen = payload.get("generating", MISSING)
    if gen is MISSING:
        rep.fail("GET /api/radio/state: 'generating' present", "key absent")
    elif gen is None or isinstance(gen, (bool, dict, str)):
        kind = "null" if gen is None else type_of(gen)
        rep.ok("GET /api/radio/state: 'generating' has an acceptable type",
               f"value kind: {kind}")
    else:
        rep.fail("GET /api/radio/state: 'generating' is object/bool/string/null",
                 f"got {type_of(gen)}")

    # history --------------------------------------------------------------
    hist = payload.get("history", MISSING)
    if hist is MISSING:
        rep.fail("GET /api/radio/state: 'history' present", "key absent")
    elif not isinstance(hist, list):
        rep.fail("GET /api/radio/state: 'history' is a list", f"got {type_of(hist)}")
    else:
        rep.ok("GET /api/radio/state: 'history' is a list", f"{len(hist)} item(s)")
        for idx, item in enumerate(hist[:5]):
            if not isinstance(item, dict):
                rep.warn(f"GET /api/radio/state: history[{idx}] is an object",
                         f"got {type_of(item)}")
                break
    return np_dict, ready_items


# ------------------------------------------------------------ server probes
def check_static(opener, base: str, timeout: float, rep: Report) -> None:
    expectations = {
        "/index.html": ("html", b"<html"),
        "/app.js": ("javascript", None),
        "/styles.css": ("css", None),
        "/presets.js": ("javascript", None),
    }
    for path in STATIC_PATHS[:1] + STATIC_PATHS[1:]:
        want_ct, sniff = expectations[path]
        name = f"static {path} served"
        try:
            status, hdrs, body = http(opener, "GET", base + path,
                                      timeout=timeout, read_limit=1 << 16)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            rep.fail(name, f"request error: {scrub(repr(exc))[:200]}")
            continue
        if status != 200:
            rep.fail(name, f"HTTP {status}")
            continue
        if not body:
            rep.fail(name, "empty body")
            continue
        ct = (hdrs.get("Content-Type") or "").lower()
        if ct and want_ct not in ct:
            rep.warn(name, f"unexpected Content-Type: {ct!r}")
        if sniff and sniff not in body.lower():
            rep.fail(name, "body does not look like HTML (no '<html')")
            continue
        rep.ok(name, f"{len(body)}+ bytes, Content-Type: {ct or '(none)'}")

    # "/" should serve the app shell too
    try:
        status, _h, body = http(opener, "GET", base + "/",
                                timeout=timeout, read_limit=1 << 16)
        if status == 200 and b"<html" in body.lower():
            rep.ok("static / served", "root path returns the HTML shell")
        else:
            rep.fail("static / served", f"HTTP {status}, html={b'<html' in body.lower()}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail("static / served", f"request error: {scrub(repr(exc))[:200]}")

    # .env must never be web-served
    try:
        status, _h, _b = http(opener, "GET", base + "/.env",
                              timeout=timeout, read_limit=1024)
        if status in (403, 404):
            rep.ok("GET /.env not served", f"HTTP {status} (expected)")
        elif status == 200:
            rep.fail("GET /.env not served",
                     "HTTP 200 — THE SERVER EXPOSES .env! (body not shown)")
        else:
            rep.warn("GET /.env not served", f"HTTP {status} (expected 403/404)")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail("GET /.env not served", f"request error: {scrub(repr(exc))[:200]}")


def find_audio_url(base: str, now_playing, ready_items):
    def from_track(track):
        if not isinstance(track, dict):
            return None
        for key in ("audio_url", "audio", "url", "src"):
            val = track.get(key)
            if isinstance(val, str) and val:
                if val.startswith("http://") or val.startswith("https://"):
                    return val
                return base.rstrip("/") + "/" + val.lstrip("/")
        tid = track.get("id")
        if tid is not None and not isinstance(tid, bool):
            return f"{base.rstrip('/')}/audio/{urllib.parse.quote(str(tid), safe='')}.wav"
        return None

    url = from_track(now_playing)
    if url:
        return url
    for item in ready_items or []:
        url = from_track(item)
        if url:
            return url
    return None


def check_audio_range(opener, base: str, timeout: float, rep: Report,
                      now_playing, ready_items) -> None:
    name = "GET /audio/<id>.<ext> honours Range (206)"
    url = find_audio_url(base, now_playing, ready_items)
    if not url:
        rep.skip(name, "no track id / audio_url in state yet")
        return
    shown = scrub(url)[:120]
    try:
        status, hdrs, body = http(
            opener, "GET", url, timeout=max(timeout, 10.0),
            headers={"Range": "bytes=0-1023"}, read_limit=4096,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail(name, f"{shown}: request error: {scrub(repr(exc))[:200]}")
        return
    if status == 206:
        cr = hdrs.get("Content-Range") or hdrs.get("content-range") or ""
        if cr.startswith("bytes 0-"):
            rep.ok(name, f"{shown} -> 206, Content-Range: {cr}, {len(body)} bytes read")
        else:
            rep.warn(name, f"{shown} -> 206 but Content-Range missing/odd: {cr!r}")
    elif status == 200:
        rep.fail(name, f"{shown} -> 200, Range request was ignored (expected 206)")
    else:
        rep.fail(name, f"{shown} -> HTTP {status} (expected 206)")


def check_played(opener, base: str, timeout: float, rep: Report,
                 now_playing, enabled: bool) -> None:
    name = "POST /api/radio/played {id} accepted"
    if not enabled:
        rep.skip(name, "not exercised by default (may advance the queue); "
                       "re-run with --test-played")
        return
    tid = now_playing.get("id") if isinstance(now_playing, dict) else None
    if tid is None or isinstance(tid, bool):
        rep.skip(name, "no now_playing.id in state")
        return
    try:
        status, _h, body = http(opener, "POST", base + "/api/radio/played",
                                timeout=timeout, json_body={"id": tid})
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail(name, f"request error: {scrub(repr(exc))[:200]}")
        return
    if 200 <= status < 300:
        rep.ok(name, f"HTTP {status} for id={scrub(str(tid))[:40]!r}")
    else:
        snippet = scrub(body.decode("utf-8", "replace"))[:200].replace("\n", " ")
        rep.fail(name, f"HTTP {status}, body: {snippet}")


def check_post_mode(opener, base: str, timeout: float, rep: Report,
                    enabled: bool) -> None:
    name = "POST /api/radio/mode with safe defaults accepted"
    if not enabled:
        rep.skip(name, "disabled via --skip-post-mode")
        return
    body = {
        "goal": "mix",
        "lang": "all",
        "buffer": 3,
        "settings": {"duration": MIN_DURATION_SEC},
    }
    try:
        status, _h, data = http(opener, "POST", base + "/api/radio/mode",
                                timeout=max(timeout, 15.0), json_body=body)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        rep.fail(name, f"request error: {scrub(repr(exc))[:200]}")
        return
    if not (200 <= status < 300):
        snippet = scrub(data.decode("utf-8", "replace"))[:300].replace("\n", " ")
        rep.fail(name, f"HTTP {status}, body: {snippet}")
        return
    rep.ok(name, "HTTP %d for goal=mix lang=all buffer=3 duration=%d"
           % (status, MIN_DURATION_SEC))
    # Best-effort: the new mode should be reflected in state (may be async).
    payload, _st = get_json(opener, base + "/api/radio/state",
                            timeout=timeout, rep=rep,
                            name="GET /api/radio/state after POST mode")
    if isinstance(payload, dict):
        mode = payload.get("mode")
        if isinstance(mode, dict) and isinstance(mode.get("goal"), str):
            if mode["goal"] == "mix":
                rep.ok("state.mode reflects POST mode (goal=mix)")
            else:
                rep.warn("state.mode reflects POST mode (goal=mix)",
                         f"state says goal={mode['goal']!r} (may apply async)")
        else:
            rep.warn("state.mode reflects POST mode (goal=mix)",
                     "mode in state has no string goal to compare")
        settings = mode.get("settings") if isinstance(mode, dict) else None
        dur = settings.get("duration") if isinstance(settings, dict) else None
        if isinstance(dur, int) and not isinstance(dur, bool):
            if MIN_DURATION_SEC <= dur <= MAX_DURATION_SEC:
                rep.ok("state.mode.settings.duration within 180..300",
                       f"duration={dur}")
            else:
                rep.fail("state.mode.settings.duration within 180..300",
                         f"duration={dur} outside {MIN_DURATION_SEC}..{MAX_DURATION_SEC}")
        else:
            rep.warn("state.mode.settings.duration within 180..300",
                     f"duration is {dur!r}")


# ---------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url",
                    default=os.environ.get("ACE_RADIO_BASE_URL",
                                           "http://127.0.0.1:23800"),
                    help="radio server base URL (default http://127.0.0.1:23800)")
    ap.add_argument("--timeout", type=float, default=5.0,
                    help="per-request timeout in seconds (default 5)")
    ap.add_argument("--wait-seconds", type=float, default=0.0,
                    help="poll for the server to come up this long before failing")
    ap.add_argument("--skip-post-mode", action="store_true",
                    help="do not POST /api/radio/mode ( even with safe defaults)")
    ap.add_argument("--test-played", action="store_true",
                    help="also POST /api/radio/played for the current track")
    ap.add_argument("--offline", action="store_true",
                    help="run only local checks (no HTTP request at all)")
    args = ap.parse_args(argv)

    base = args.base_url.rstrip("/")
    rep = Report()
    print(f"Contract check for {base} (root: {ROOT})", flush=True)
    print("=" * 70, flush=True)

    # Local, server-independent checks first: they must run even if the
    # backend is down, so a dead server never hides a leaked key.
    try:
        check_local_files(rep)
    except Exception as exc:  # never panic
        rep.fail("local file checks", f"unexpected error: {scrub(repr(exc))[:200]}")
    for fn, label in ((check_presets_js_ids, "presets.js static ID check"),
                      (check_secret_scan, "secret scan"),
                      (check_node, "node --check")):
        try:
            fn(rep)
        except Exception as exc:  # never panic
            rep.fail(label, f"unexpected error: {scrub(repr(exc))[:200]}")

    if args.offline:
        rep.summary()
        return 0 if rep.failed == 0 else 1

    opener = make_opener()
    up = False
    try:
        up = wait_for_server(opener, base, args.wait_seconds, args.timeout, rep)
    except Exception as exc:  # never panic
        rep.fail("server reachable", f"unexpected error: {scrub(repr(exc))[:200]}")

    if not up:
        reason = "server unreachable (see 'server reachable' above)"
        rep.skip("GET /api/presets", reason)
        rep.skip("GET /api/radio/state", reason)
        rep.skip("static files over HTTP", reason)
        rep.skip("GET /audio/<id>.<ext> Range", reason)
        rep.skip("POST /api/radio/played {id}", reason)
        rep.skip("POST /api/radio/mode (safe defaults)", reason)
        rep.summary()
        return 1

    # Presets ---------------------------------------------------------------
    now_playing, ready_items = None, []
    try:
        payload, _ = get_json(opener, base + "/api/presets",
                              timeout=args.timeout, rep=rep,
                              name="GET /api/presets")
        if payload is not None:
            check_presets(payload, rep)
    except Exception as exc:
        rep.fail("GET /api/presets schema", f"unexpected error: {scrub(repr(exc))[:200]}")

    # State -----------------------------------------------------------------
    try:
        payload, _ = get_json(opener, base + "/api/radio/state",
                              timeout=args.timeout, rep=rep,
                              name="GET /api/radio/state")
        if payload is not None:
            now_playing, ready_items = check_state(payload, rep)
    except Exception as exc:
        rep.fail("GET /api/radio/state schema",
                 f"unexpected error: {scrub(repr(exc))[:200]}")

    # Static + audio (before POST mode so current track is undisturbed) ----
    try:
        check_static(opener, base, args.timeout, rep)
    except Exception as exc:
        rep.fail("static files over HTTP", f"unexpected error: {scrub(repr(exc))[:200]}")
    try:
        check_audio_range(opener, base, args.timeout, rep, now_playing, ready_items)
    except Exception as exc:
        rep.fail("GET /audio/<id>.<ext> Range",
                 f"unexpected error: {scrub(repr(exc))[:200]}")
    try:
        check_played(opener, base, args.timeout, rep, now_playing,
                     enabled=args.test_played)
    except Exception as exc:
        rep.fail("POST /api/radio/played {id}",
                 f"unexpected error: {scrub(repr(exc))[:200]}")

    # POST mode last ---------------------------------------------------------
    try:
        check_post_mode(opener, base, args.timeout, rep,
                        enabled=not args.skip_post_mode)
    except Exception as exc:
        rep.fail("POST /api/radio/mode (safe defaults)",
                 f"unexpected error: {scrub(repr(exc))[:200]}")

    rep.summary()
    return 0 if rep.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
