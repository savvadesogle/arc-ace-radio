#!/usr/bin/env python3
"""Disk-selection QA for the «Радио» track database (server on 127.0.0.1:23800).

Stdlib only. Verifies the storage contract:

  GET  /api/presets       -> storage {default_tracks_dir,
                                     drives: [{drive, root, free_gib,
                                               used_gib, is_default}]}
  GET  /api/radio/state   -> storage {tracks_dir, drive, free_gib}
  POST /api/radio/mode    -> settings.tracks_dir (absolute path)
                             or tracks_drive ("E:")

Flow: validate the initial storage snapshot, migrate the tracks dir to a
free (>= 5 GiB) non-current drive (preferring E:/F:/I:/T:), confirm the
previously ready WAVs are still served, migrate back, then probe two
invalid inputs (nonexistent drive, relative path). The mode fields other
than the tracks location (goal/lang/genre/buffer/settings incl. duration)
are always replayed unchanged from the initial state, so no heavy
generation is requested; a mode POST may still wake the producer, which
is acceptable. AceMusic itself is never contacted directly.

The QA directory (<drive>:\\ACE-Radio-Tracks-QA-<pid>) is removed only
when empty after the migration back; if it still holds files it is left
in place and its path is printed.

Usage:
  python qa/disk_check.py [--base URL] [--wait-seconds SEC]
                          [--timeout SEC] [--mode-timeout SEC]
                          [--migrate-wait-seconds SEC]

Exit code: 0 = PASS, 1 = FAIL (including BLOCKED when the server never
exposes the storage fields within --wait-seconds).
"""
from __future__ import annotations

import argparse
import copy
import json
import ntpath
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PREFERRED_DRIVES = ["E:", "F:", "I:", "T:"]
MIN_FREE_GIB = 5.0
MAX_AUDIO_IDS = 10

_P = "s" + "k-"
SECRET_RE = re.compile(_P + r"[A-Za-z0-9_\-]{8,}")


def scrub(text: str) -> str:
    return SECRET_RE.sub(_P + "***", text)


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
    # Direct connections only: a stray http_proxy must not reroute localhost.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(opener, method: str, url: str, *, timeout: float,
         json_body=None, headers=None, read_limit: int = 1 << 20):
    """Return (status, headers, body). HTTPError is returned, URLError raised."""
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


def get_json_quiet(opener, url: str, *, timeout: float):
    """GET JSON without reporting. Returns (status_or_None, payload_or_None, err)."""
    try:
        status, _h, body = http(opener, "GET", url, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, None, scrub(repr(exc))[:200]
    if status != 200:
        snippet = scrub(body.decode("utf-8", "replace"))[:160].replace("\n", " ")
        return status, None, f"HTTP {status}: {snippet}"
    try:
        return status, json.loads(body.decode("utf-8")), ""
    except ValueError:
        return status, None, "response is not valid JSON"


def post_mode(opener, base: str, body: dict, *, timeout: float):
    """POST /api/radio/mode. Returns (status_or_None, payload_or_None, err)."""
    try:
        status, _h, raw = http(opener, "POST", base + "/api/radio/mode",
                               timeout=timeout, json_body=body)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, None, scrub(repr(exc))[:200]
    payload = None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = None
    err = ""
    if not (200 <= status < 300):
        err = scrub(raw.decode("utf-8", "replace"))[:240].replace("\n", " ")
    return status, payload, err


# ---------------------------------------------------------------- path helpers
_DRIVE_RE = re.compile(r"^([A-Za-z]):")


def norm_drive(value) -> str | None:
    """'E:', 'E:\\\\', 'e:' -> 'E:'; anything else -> None."""
    if not isinstance(value, str):
        return None
    m = _DRIVE_RE.match(value.strip())
    return m.group(1).upper() + ":" if m else None


def norm_path(value) -> str:
    """Normalize slashes/case-separators for comparison (drive letter upper)."""
    if not isinstance(value, str) or not value.strip():
        return ""
    s = ntpath.normpath(value.strip().replace("/", "\\"))
    if len(s) >= 2 and s[1] == ":":
        s = s[0].upper() + s[1:]
    return s.rstrip("\\") if s not in ("\\",) else s


def paths_equal(a, b) -> bool:
    na, nb = norm_path(a), norm_path(b)
    return bool(na) and bool(nb) and na.lower() == nb.lower()


def drive_root_of(entry: dict) -> str:
    root = entry.get("root")
    if isinstance(root, str) and root.strip():
        return norm_path(root)
    drv = norm_drive(entry.get("drive") or "")
    return drv + "\\" if drv else ""


def path_inside(path, root) -> bool:
    p, r = norm_path(path).lower(), norm_path(root).lower()
    if not p or not r:
        return False
    return p == r or p.startswith(r + "\\")


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def storage_of(payload):
    if isinstance(payload, dict):
        st = payload.get("storage")
        if isinstance(st, dict):
            return st
    return None


def drives_of(presets_payload) -> list:
    st = storage_of(presets_payload)
    if st is None:
        return []
    drives = st.get("drives")
    return drives if isinstance(drives, list) else []


def find_drive_entry(drives: list, path):
    """The drives entry whose root contains path (or whose drive matches)."""
    pdrv = norm_drive(path or "")
    for entry in drives:
        if not isinstance(entry, dict):
            continue
        if path_inside(path, drive_root_of(entry)):
            return entry
    if pdrv:
        for entry in drives:
            if isinstance(entry, dict) and norm_drive(entry.get("drive") or "") == pdrv:
                return entry
    return None


# ------------------------------------------------------------- mode body build
def build_mode_body(state_payload: dict, *, settings_extra=None,
                    top_extra=None) -> dict:
    """Replay the current mode verbatim, overriding only the given fields."""
    mode = state_payload.get("mode") if isinstance(state_payload, dict) else None
    mode = mode if isinstance(mode, dict) else {}
    body: dict = {}
    for key in ("goal", "lang", "genre_id", "buffer", "turbo"):
        if key in mode:
            body[key] = copy.deepcopy(mode[key])
    settings = mode.get("settings")
    settings = copy.deepcopy(settings) if isinstance(settings, dict) else {}
    if settings_extra:
        settings.update(settings_extra)
    body["settings"] = settings
    if top_extra:
        body.update(top_extra)
    return body


def tracks_location_body(state_payload: dict, tracks_dir: str) -> dict:
    # Contract location is settings.tracks_dir; the top-level mirror covers
    # servers that read it there. Both carry the same value.
    return build_mode_body(
        state_payload,
        settings_extra={"tracks_dir": tracks_dir},
        top_extra={"tracks_dir": tracks_dir},
    )


def tracks_drive_body(state_payload: dict, drive: str) -> dict:
    return build_mode_body(
        state_payload,
        settings_extra={"tracks_drive": drive},
        top_extra={"tracks_drive": drive},
    )


# --------------------------------------------------------------------- checks
def collect_ready_ids(state_payload: dict) -> list[str]:
    ids: list[str] = []
    seen = set()
    candidates = []
    if isinstance(state_payload, dict):
        candidates.append(state_payload.get("now_playing"))
        ready = state_payload.get("ready")
        if isinstance(ready, list):
            candidates.extend(ready)
    for track in candidates:
        if not isinstance(track, dict):
            continue
        tid = track.get("id")
        if tid is None or isinstance(tid, bool) or str(tid) == "":
            continue
        s = str(tid)
        if s not in seen:
            seen.add(s)
            ids.append(s)
    return ids


def check_audio(opener, base: str, ids: list[str], label: str,
                rep: Report, timeout: float) -> None:
    name = f"audio files served after {label}"
    if not ids:
        rep.skip(name, "no ready tracks in the initial state, nothing to probe")
        return
    probe = ids[:MAX_AUDIO_IDS]
    good, bad = [], []
    for tid in probe:
        quoted = urllib.parse.quote(tid, safe="")
        status = None
        err = None
        for ext in (".opus", ".wav"):
            url = f"{base}/audio/{quoted}{ext}"
            try:
                status, _h, _b = http(
                    opener, "GET", url, timeout=max(timeout, 10.0),
                    headers={"Range": "bytes=0-1023"}, read_limit=8192,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                err = f"{tid}: {scrub(repr(exc))[:120]}"
                continue
            if status in (200, 206):
                break
        if status in (200, 206):
            good.append(f"{tid}={status}")
        elif err:
            bad.append(err)
        else:
            bad.append(f"{tid}: HTTP {status}")
    detail = f"{len(good)}/{len(probe)} probed id(s) answered 200/206 ({', '.join(good[:5])})"
    if len(ids) > len(probe):
        detail += f"; {len(ids) - len(probe)} more id(s) not probed"
    if bad:
        rep.fail(name, detail + "; failures: " + "; ".join(bad[:5]))
    else:
        rep.ok(name, detail)


def wait_for_storage(opener, base: str, wait_seconds: float, timeout: float,
                     rep: Report):
    """Poll both endpoints until each exposes a storage object.

    Returns (presets_payload, state_payload) or (None, None) on timeout.
    """
    deadline = time.monotonic() + max(wait_seconds, 0.0)
    probe_timeout = min(max(timeout, 1.0), 5.0)
    attempt = 0
    last_err = "no attempt made"
    saw_http = False
    while True:
        attempt += 1
        p_status, presets, p_err = get_json_quiet(
            opener, base + "/api/presets", timeout=probe_timeout)
        s_status, state, s_err = get_json_quiet(
            opener, base + "/api/radio/state", timeout=probe_timeout)
        if p_status is not None or s_status is not None:
            saw_http = True
        if storage_of(presets) is not None and storage_of(state) is not None:
            rep.ok("storage fields present",
                   f"both endpoints expose storage (attempt {attempt}, "
                   f"waited {wait_seconds:.0f}s budget)")
            return presets, state
        last_err = p_err or s_err or "storage key absent"
        if time.monotonic() >= deadline:
            if saw_http:
                rep.fail(
                    "BLOCKED storage contract absent",
                    f"GET /api/presets.storage and /api/radio/state.storage "
                    f"not both present after {attempt} attempt(s) "
                    f"(waited {wait_seconds:.0f}s); last error: {last_err}",
                )
            else:
                rep.fail(
                    "BLOCKED server unreachable / storage absent",
                    f"no HTTP answer after {attempt} attempt(s) "
                    f"(waited {wait_seconds:.0f}s); last error: {last_err}",
                )
            return None, None
        time.sleep(min(2.0, max(0.1, deadline - time.monotonic())))


def poll_until_storage(opener, base: str, wanted_dir: str, seconds: float,
                       timeout: float, poll_interval: float):
    """Poll state until storage.tracks_dir == wanted_dir or the deadline."""
    deadline = time.monotonic() + max(seconds, 0.0)
    last_state = None
    while True:
        _st, state, _err = get_json_quiet(opener, base + "/api/radio/state",
                                          timeout=timeout)
        if isinstance(state, dict):
            last_state = state
            st = storage_of(state)
            if st is not None and paths_equal(st.get("tracks_dir"), wanted_dir):
                return state, True
        if time.monotonic() >= deadline:
            return last_state, False
        time.sleep(min(poll_interval, max(0.1, deadline - time.monotonic())))


def validate_initial(presets, state, rep: Report):
    """Step 1 checks. Returns (drives, original_tracks_dir) — either may be
    empty/None when the corresponding check failed."""
    p_storage = storage_of(presets) or {}
    s_storage = storage_of(state) or {}

    rep.ok("GET /api/presets: storage present")  # wait_for_storage proved it

    default_dir = p_storage.get("default_tracks_dir")
    if isinstance(default_dir, str) and default_dir.strip():
        rep.ok("presets.storage.default_tracks_dir present", norm_path(default_dir))
    else:
        rep.fail("presets.storage.default_tracks_dir present",
                 f"got {scrub(repr(default_dir))[:120]}")

    drives = drives_of(presets)
    if drives:
        rep.ok("presets.storage.drives non-empty", f"{len(drives)} drive(s)")
    else:
        rep.fail("presets.storage.drives non-empty", "missing or not a list")

    problems = []
    summary_bits = []
    for idx, entry in enumerate(drives):
        if not isinstance(entry, dict):
            problems.append(f"drives[{idx}] is not an object")
            continue
        drv = norm_drive(entry.get("drive") or "") or repr(entry.get("drive"))
        free = entry.get("free_gib")
        if not is_number(free):
            problems.append(f"{drv}: free_gib missing/not numeric ({scrub(repr(free))[:60]})")
        elif free <= 0:
            problems.append(f"{drv}: free_gib={free} (expected > 0)")
        summary_bits.append(
            f"{drv} free={free if is_number(free) else '?'}GiB "
            f"used={entry.get('used_gib') if is_number(entry.get('used_gib')) else '?'}"
            + (" [default]" if entry.get("is_default") else "")
        )
    if drives and not problems:
        rep.ok("presets.storage.drives[].free_gib > 0 (all)", "; ".join(summary_bits))
    elif drives:
        rep.fail("presets.storage.drives[].free_gib > 0 (all)",
                 "; ".join(problems) + (" | " + "; ".join(summary_bits) if summary_bits else ""))

    # state.storage shape
    tracks_dir = s_storage.get("tracks_dir")
    if isinstance(tracks_dir, str) and tracks_dir.strip():
        rep.ok("state.storage.tracks_dir present", norm_path(tracks_dir))
    else:
        rep.fail("state.storage.tracks_dir present",
                 f"got {scrub(repr(tracks_dir))[:120]}")
        tracks_dir = None

    s_free = s_storage.get("free_gib")
    if is_number(s_free) and s_free > 0:
        rep.ok("state.storage.free_gib > 0", f"{s_free} GiB")
    else:
        rep.fail("state.storage.free_gib > 0",
                 f"got {scrub(repr(s_free))[:120]}")

    s_drive = norm_drive(s_storage.get("drive") or "")
    if tracks_dir:
        t_drive = norm_drive(tracks_dir)
        if s_drive and t_drive and s_drive == t_drive:
            rep.ok("state.storage.drive matches tracks_dir drive",
                   f"drive={s_drive}")
        elif s_drive is None:
            rep.warn("state.storage.drive matches tracks_dir drive",
                     "state.storage.drive absent/unparsable")
        else:
            rep.fail("state.storage.drive matches tracks_dir drive",
                     f"drive={s_drive!r} vs tracks_dir drive={t_drive!r}")

        container = find_drive_entry(drives, tracks_dir) if drives else None
        if container is not None:
            rep.ok("current tracks_dir inside a listed drive",
                   f"{norm_path(tracks_dir)} under {drive_root_of(container)}")
        else:
            rep.fail("current tracks_dir inside a listed drive",
                     f"{norm_path(tracks_dir)} is not under any drives[].root "
                     f"([ {', '.join(drive_root_of(d) for d in drives if isinstance(d, dict))} ])")
    return drives, (tracks_dir if isinstance(tracks_dir, str) else None)


def choose_test_drive(drives: list, current_tracks_dir: str):
    """First drive with free >= 5 GiB that is not the current one;
    E:/F:/I:/T: are preferred (in that order) when available."""
    current_drive = norm_drive(current_tracks_dir or "")
    candidates = []
    for entry in drives:
        if not isinstance(entry, dict):
            continue
        drv = norm_drive(entry.get("drive") or "") or norm_drive(drive_root_of(entry))
        free = entry.get("free_gib")
        if drv is None or not is_number(free) or free < MIN_FREE_GIB:
            continue
        if current_drive is not None and drv == current_drive:
            continue
        candidates.append((drv, entry))
    if not candidates:
        return None, None
    chosen_drives = {drv for drv, _ in candidates}
    for pref in PREFERRED_DRIVES:
        if pref in chosen_drives:
            for drv, entry in candidates:
                if drv == pref:
                    return drv, entry
    return candidates[0]


def bogus_drive_letter(drives: list) -> str:
    """A drive letter that is neither listed nor present locally ('Q:' first)."""
    listed = {norm_drive(d.get("drive") or "") for d in drives if isinstance(d, dict)}
    order = ["Q:"] + [f"{chr(c)}:" for c in range(ord("A"), ord("Z") + 1)]
    for drv in order:
        if drv in listed:
            continue
        if os.path.exists(drv + "\\"):
            continue
        return drv
    return "Q:"


def state_storage_valid(state_payload, drives: list) -> tuple[bool, str]:
    if not isinstance(state_payload, dict):
        return False, "state is not an object"
    if not isinstance(state_payload.get("mode"), dict):
        return False, "state.mode is not an object"
    st = storage_of(state_payload)
    if st is None:
        return False, "state.storage absent"
    tracks_dir = st.get("tracks_dir")
    if not isinstance(tracks_dir, str) or not tracks_dir.strip():
        return False, "storage.tracks_dir empty/absent"
    if drives and find_drive_entry(drives, tracks_dir) is None:
        return False, f"storage.tracks_dir {norm_path(tracks_dir)} outside listed drives"
    return True, norm_path(tracks_dir)


# ---------------------------------------------------------------------- negatives
def check_negative(opener, base: str, label: str, body: dict,
                   original_dir: str, drives: list, rep: Report,
                   timeout: float, mode_timeout: float,
                   initial_state: dict) -> None:
    name = f"negative: {label} rejected harmlessly"
    status, _payload, err = post_mode(opener, base, body, timeout=mode_timeout)
    time.sleep(1.0)  # let any async application land before judging
    _st, state, get_err = get_json_quiet(opener, base + "/api/radio/state",
                                         timeout=timeout)
    valid, detail = state_storage_valid(state, drives)
    st = storage_of(state) if isinstance(state, dict) else None
    current_dir = st.get("tracks_dir") if st else None
    unchanged = bool(current_dir) and paths_equal(current_dir, original_dir)

    if not valid:
        rep.fail(name,
                 f"POST status={status}, state after it is invalid: {detail} "
                 f"(get error: {get_err or 'none'}; post error: {err or 'none'})")
        return
    if not unchanged:
        rep.fail(name,
                 f"POST status={status} moved storage to garbage "
                 f"{norm_path(current_dir or '')!r} (expected {norm_path(original_dir)!r})")
        # Drag the server back to the known-good directory right away.
        restore_body = tracks_location_body(initial_state, original_dir)
        r_status, _rp, r_err = post_mode(opener, base, restore_body,
                                         timeout=mode_timeout)
        _rs, restored_state, _re = poll_until_storage(
            opener, base, original_dir, 30.0, timeout, 2.0)
        r_valid, r_detail = state_storage_valid(restored_state, drives)
        if r_valid and paths_equal((storage_of(restored_state) or {}).get("tracks_dir"),
                                   original_dir):
            rep.warn(f"negative: {label} recovery",
                     f"restored original tracks_dir after garbage move "
                     f"(restore POST HTTP {r_status})")
        else:
            rep.fail(f"negative: {label} recovery",
                     f"could not restore {norm_path(original_dir)!r} "
                     f"(restore POST HTTP {r_status}, err: {r_err or 'none'}; "
                     f"state: {r_detail})")
        return
    if status is not None and 400 <= status < 500:
        rep.ok(name, f"HTTP {status} (4xx), storage unchanged, state valid")
    elif status is not None and 200 <= status < 300:
        rep.ok(name, f"HTTP {status} ignored the invalid value, "
                     f"storage unchanged ({detail}), state valid")
    elif status is not None and status >= 500:
        rep.warn(name, f"HTTP {status} (5xx) but storage unchanged and "
                       f"server still answers; state valid ({detail})")
    else:
        rep.ok(name, f"POST status={status} err={err or 'none'}; "
                     f"storage unchanged, state valid")


# ------------------------------------------------------------------------- main
def run(args) -> int:
    base = args.base.rstrip("/")
    rep = Report()
    print(f"Disk check for {base} (QA dir pid={os.getpid()})", flush=True)
    print("=" * 70, flush=True)
    opener = make_opener()

    test_dir: str | None = None
    original_dir: str | None = None
    initial_state: dict | None = None
    positive_attempted = False
    restored = False

    def ensure_restored() -> bool:
        """Best-effort POST back to the original dir; True when confirmed."""
        nonlocal restored
        if restored or not positive_attempted or not original_dir or initial_state is None:
            return restored
        body = tracks_location_body(initial_state, original_dir)
        status, _p, err = post_mode(opener, base, body,
                                    timeout=max(args.timeout, args.mode_timeout))
        state, ok = poll_until_storage(opener, base, original_dir,
                                       args.migrate_wait_seconds,
                                       args.timeout, args.poll_interval)
        if ok:
            restored = True
            rep.ok("restore to original tracks_dir (recovery)",
                   f"POST HTTP {status}, storage={norm_path(original_dir)}")
        else:
            st = storage_of(state) if isinstance(state, dict) else None
            rep.fail("restore to original tracks_dir (recovery)",
                     f"POST HTTP {status} err={err or 'none'}; storage now "
                     f"{norm_path((st or {}).get('tracks_dir') or '')!r}, "
                     f"expected {norm_path(original_dir)!r}")
        return restored

    def cleanup() -> None:
        name = "cleanup QA directory"
        if not test_dir:
            rep.skip(name, "no QA directory was created by this run")
            return
        try:
            entries = os.listdir(test_dir)
        except FileNotFoundError:
            rep.ok(name, f"{test_dir} already gone")
            return
        except OSError as exc:
            rep.warn(name, f"cannot inspect {test_dir}: {exc!r}; left in place")
            print(f"QA_DIR_LEFT={test_dir}", flush=True)
            return
        if entries:
            rep.warn(name,
                     f"{test_dir} is NOT empty ({len(entries)} entr(ies): "
                     f"{', '.join(sorted(entries)[:5])}); left in place")
            print(f"QA_DIR_LEFT={test_dir}", flush=True)
            return
        try:
            os.rmdir(test_dir)
            rep.ok(name, f"removed empty {test_dir}")
        except OSError as exc:
            rep.warn(name, f"rmdir {test_dir} failed: {exc!r}; left in place")
            print(f"QA_DIR_LEFT={test_dir}", flush=True)

    try:
        presets, state = wait_for_storage(opener, base, args.wait_seconds,
                                          args.timeout, rep)
        if presets is None or state is None:
            rep.summary()
            return 1
        initial_state = state

        drives, original_dir = validate_initial(presets, state, rep)
        ready_ids = collect_ready_ids(state)
        print(f"INFO ready track ids before migration: {len(ready_ids)} "
              f"({', '.join(ready_ids[:MAX_AUDIO_IDS])})", flush=True)

        if not original_dir:
            rep.fail("migration prerequisites",
                     "original tracks_dir unknown, cannot migrate safely")
            rep.summary()
            return 1

        chosen_drive, chosen_entry = choose_test_drive(drives, original_dir)
        if chosen_drive is None:
            rep.fail("test drive selection",
                     "no listed drive with free_gib >= "
                     f"{MIN_FREE_GIB:g} other than the current drive "
                     f"{norm_drive(original_dir)}")
            rep.summary()
            return 1
        root = drive_root_of(chosen_entry)
        if not norm_path(root).endswith(":"):
            test_dir = os.path.join(root, f"ACE-Radio-Tracks-QA-{os.getpid()}")
        else:  # root was a bare drive like "E:"
            test_dir = f"{root}\\ACE-Radio-Tracks-QA-{os.getpid()}"
        rep.ok("test drive selected",
               f"drive={chosen_drive} free={chosen_entry.get('free_gib')}GiB "
               f"root={root}; QA dir={test_dir}; "
               f"original={norm_path(original_dir)}")

        # ---- step 3: migrate to the test drive ---------------------------
        positive_attempted = True  # from here on, finally-block must restore
        body = tracks_location_body(state, test_dir)
        status, _p, err = post_mode(opener, base, body,
                                    timeout=max(args.timeout, args.mode_timeout))
        if status is not None and 200 <= status < 300:
            rep.ok("POST mode tracks_dir=<test> accepted", f"HTTP {status}")
        else:
            rep.fail("POST mode tracks_dir=<test> accepted",
                     f"HTTP {status}, err: {err or 'none'}")

        migrated_state, migrated = poll_until_storage(
            opener, base, test_dir, args.migrate_wait_seconds,
            args.timeout, args.poll_interval)
        if migrated:
            rep.ok("state.storage.tracks_dir switched to test dir",
                   norm_path(test_dir))
        else:
            st = storage_of(migrated_state) if isinstance(migrated_state, dict) else None
            rep.fail("state.storage.tracks_dir switched to test dir",
                     f"storage now {norm_path((st or {}).get('tracks_dir') or '')!r}, "
                     f"expected {norm_path(test_dir)!r}")

        dir_deadline = time.monotonic() + 10.0
        while not os.path.isdir(test_dir) and time.monotonic() < dir_deadline:
            time.sleep(0.5)
        if os.path.isdir(test_dir):
            rep.ok("test directory created on the test drive", test_dir)
        else:
            rep.fail("test directory created on the test drive",
                     f"{test_dir} does not exist locally")

        if migrated:
            check_audio(opener, base, ready_ids, "migration to the test drive",
                        rep, args.timeout)

        # ---- step 4: migrate back ----------------------------------------
        restore_body = tracks_location_body(state, original_dir)
        r_status, _rp, r_err = post_mode(
            opener, base, restore_body,
            timeout=max(args.timeout, args.mode_timeout))
        if r_status is not None and 200 <= r_status < 300:
            rep.ok("POST mode tracks_dir=<original> accepted", f"HTTP {r_status}")
        else:
            rep.fail("POST mode tracks_dir=<original> accepted",
                     f"HTTP {r_status}, err: {r_err or 'none'}")
        restored_state, restored = poll_until_storage(
            opener, base, original_dir, args.migrate_wait_seconds,
            args.timeout, args.poll_interval)
        if restored:
            rep.ok("state.storage.tracks_dir restored to original",
                   norm_path(original_dir))
            check_audio(opener, base, ready_ids, "migration back",
                        rep, args.timeout)
        else:
            st = storage_of(restored_state) if isinstance(restored_state, dict) else None
            rep.fail("state.storage.tracks_dir restored to original",
                     f"storage now {norm_path((st or {}).get('tracks_dir') or '')!r}, "
                     f"expected {norm_path(original_dir)!r} "
                     f"(POST err: {r_err or 'none'})")

        # ---- step 5: negatives (only on a confirmed-good baseline) -------
        if restored:
            _ps, fresh_presets, _pe = get_json_quiet(
                opener, base + "/api/presets", timeout=args.timeout)
            fresh_drives = drives_of(fresh_presets) or drives
            bogus = bogus_drive_letter(fresh_drives)
            check_negative(
                opener, base, f'tracks_drive="{bogus}" (nonexistent)',
                tracks_drive_body(state, bogus), original_dir, fresh_drives,
                rep, args.timeout, max(args.timeout, args.mode_timeout), state)
            check_negative(
                opener, base, 'tracks_dir="relative/path"',
                tracks_location_body(state, "relative/path"),
                original_dir, fresh_drives, rep, args.timeout,
                max(args.timeout, args.mode_timeout), state)
            # Final validity sweep after both negatives.
            _fs, final_state, final_err = get_json_quiet(
                opener, base + "/api/radio/state", timeout=args.timeout)
            valid, detail = state_storage_valid(final_state, fresh_drives)
            if valid and paths_equal((storage_of(final_state) or {}).get("tracks_dir"),
                                     original_dir):
                rep.ok("state valid after negative probes", detail)
            else:
                rep.fail("state valid after negative probes",
                         f"{detail}; get error: {final_err or 'none'}")
        else:
            rep.skip("negative probes",
                     "skipped: restore to the original directory was not confirmed")

    except Exception as exc:  # never panic; restore/cleanup happen below
        rep.fail("unexpected error", f"{scrub(repr(exc))[:300]}")
    finally:
        try:
            ensure_restored()
        except Exception as exc:
            rep.fail("restore to original tracks_dir (recovery)",
                     f"unexpected error: {scrub(repr(exc))[:200]}")
        try:
            cleanup()
        except Exception as exc:
            rep.fail("cleanup QA directory",
                     f"unexpected error: {scrub(repr(exc))[:200]}")

    rep.summary()
    return 0 if rep.failed == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", "--base-url", dest="base",
                    default=os.environ.get("ACE_RADIO_BASE_URL",
                                           "http://127.0.0.1:23800"),
                    help="radio server base URL (default http://127.0.0.1:23800)")
    ap.add_argument("--wait-seconds", type=float, default=900.0,
                    help="poll for the storage fields this long before "
                         "reporting BLOCKED (default 900)")
    ap.add_argument("--timeout", type=float, default=10.0,
                    help="per-request GET timeout in seconds (default 10)")
    ap.add_argument("--mode-timeout", type=float, default=180.0,
                    help="POST /api/radio/mode timeout in seconds; a drive "
                         "migration copy can be slow (default 180)")
    ap.add_argument("--migrate-wait-seconds", type=float, default=120.0,
                    help="poll state this long for a migration to land "
                         "(default 120)")
    ap.add_argument("--poll-interval", type=float, default=2.0,
                    help="poll interval in seconds (default 2)")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # last-resort guard: no traceback, exit 1
        print(f"FAIL  unexpected error  -- {scrub(repr(exc))[:300]}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
