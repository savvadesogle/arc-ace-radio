#!/usr/bin/env python3
"""E2E smoke vs http://127.0.0.1:23800 (stdlib only).

Waits for readiness at most 45s total (poll every 2s), then checks:
  presets (genres=28, goals=7, langs=4, storage present),
  state (mode/cache/pools/storage types, mode.turbo bool),
  audio (if a ready track exists: GET -> 200, Range bytes=0-1023 -> 206),
  POST /api/radio/mode safe payload (goal=mix, lang=all, genre_id=null,
  buffer=2, turbo=false, settings.duration=180 — the server clamps duration
  to 180..300, 180 is the smallest valid minimum) — no heavy genre switch.
Missing turbo/storage = server still on old code -> FAIL/blocked lines.
Usage: python qa/e2e_smoke.py [--base-url URL] [--wait-seconds SEC<=45]
Exit: 0 = no FAIL, 1 = at least one FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

BASE_DEFAULT = "http://127.0.0.1:23800"
WAIT_BUDGET = 45.0      # total readiness wait, seconds
POLL_INTERVAL = 2.0     # readiness poll step, seconds
REQ_TIMEOUT = 5.0       # per-check request timeout, seconds

MISSING = object()
results: list[tuple[str, str, str]] = []  # (status, name, detail)


def report(status: str, name: str, detail: str = "") -> None:
    results.append((status, name, detail))
    line = f"{status:<5} {name}"
    if detail:
        line += f"  -- {detail}"
    print(line, flush=True)


def ok(name, detail=""):
    report("PASS", name, detail)


def fail(name, detail=""):
    report("FAIL", name, detail)


def skip(name, detail=""):
    report("SKIP", name, detail)


def make_opener():
    # Direct connections only: ignore stray http_proxy env for localhost.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(opener, method, url, *, timeout, json_body=None, headers=None,
         read_limit=1 << 20):
    """Return (status, headers, body). HTTPError -> its status/body."""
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


def get_json(opener, url, *, timeout):
    """Return (payload_or_None, status_or_None, error_str)."""
    try:
        status, _h, body = http(opener, "GET", url, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, None, repr(exc)
    if status != 200:
        snippet = body.decode("utf-8", "replace")[:160].replace("\n", " ")
        return None, status, f"HTTP {status}: {snippet}"
    try:
        return json.loads(body.decode("utf-8")), status, ""
    except ValueError:
        return None, status, "response is not valid JSON"


def wait_ready(opener, base, budget):
    """Poll GET /api/radio/state every 2s until any answer or budget spent."""
    deadline = time.monotonic() + budget
    attempt = 0
    last_err = ""
    while True:
        attempt += 1
        remaining = deadline - time.monotonic()
        try:
            status, _h, _b = http(opener, "GET", base + "/api/radio/state",
                                  timeout=max(0.5, min(3.0, remaining)),
                                  read_limit=1024)
            return True, attempt, f"answered HTTP {status}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = repr(exc)
            if time.monotonic() >= deadline:
                return False, attempt, last_err
            time.sleep(min(POLL_INTERVAL,
                           max(0.1, deadline - time.monotonic())))


def type_name(v):
    return "null" if v is None else type(v).__name__


def count_point(payload, key, want, point):
    items = payload.get(key, MISSING) if isinstance(payload, dict) else MISSING
    if items is MISSING:
        fail(point, f"key '{key}' absent")
    elif not isinstance(items, list):
        fail(point, f"'{key}' is {type_name(items)}, expected list of {want}")
    elif len(items) == want:
        ok(point, f"{len(items)} items")
    else:
        fail(point, f"'{key}' has {len(items)} items, expected {want}")


ALL_POINTS = [
    "server reachable (<=45s)",
    "GET /api/presets",
    "presets.genres == 28",
    "presets.goals == 7",
    "presets.langs == 4",
    "presets.storage present",
    "GET /api/radio/state",
    "state.mode is object",
    "state.mode.turbo is bool",
    "state.cache is object",
    "state.pools is list",
    "state.storage is object",
    "GET /audio/<id>.<ext> -> 200",
    "GET /audio Range bytes=0-1023 -> 206",
    "POST /api/radio/mode (safe) -> 200",
]


def blocked_all(reason):
    for point in ALL_POINTS:
        if point == "server reachable (<=45s)":
            fail(point, reason)
        else:
            fail(point, f"blocked: {reason}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", default=BASE_DEFAULT)
    ap.add_argument("--wait-seconds", type=float, default=WAIT_BUDGET,
                    help="readiness budget in seconds (clamped to 45)")
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    budget = max(0.0, min(args.wait_seconds, WAIT_BUDGET))
    started = time.monotonic()
    opener = make_opener()
    print(f"E2E smoke vs {base} (readiness budget {budget:.0f}s, poll 2s)",
          flush=True)
    print("=" * 64, flush=True)

    # ---------------------------------------------------------- readiness
    up, attempts, info = wait_ready(opener, base, budget)
    if not up:
        blocked_all(f"server unreachable after {attempts} attempt(s) "
                    f"in {budget:.0f}s: {info[:160]}")
        return finish(started)
    ok("server reachable (<=45s)",
       f"attempt {attempts}, {info}, in {time.monotonic() - started:.1f}s")

    # ------------------------------------------------------------ presets
    presets, _st, err = get_json(opener, base + "/api/presets",
                                 timeout=REQ_TIMEOUT)
    if presets is None:
        fail("GET /api/presets", err)
        fail("presets.genres == 28", "blocked: no presets payload")
        fail("presets.goals == 7", "blocked: no presets payload")
        fail("presets.langs == 4", "blocked: no presets payload")
        fail("presets.storage present", "blocked: no presets payload")
    elif not isinstance(presets, dict):
        fail("GET /api/presets", f"top level is {type_name(presets)}")
        fail("presets.genres == 28", "blocked: presets not an object")
        fail("presets.goals == 7", "blocked: presets not an object")
        fail("presets.langs == 4", "blocked: presets not an object")
        fail("presets.storage present", "blocked: presets not an object")
    else:
        ok("GET /api/presets", "200 JSON object")
        count_point(presets, "genres", 28, "presets.genres == 28")
        count_point(presets, "goals", 7, "presets.goals == 7")
        count_point(presets, "langs", 4, "presets.langs == 4")
        storage = presets.get("storage", MISSING)
        if storage is MISSING:
            fail("presets.storage present",
                 "key absent — server likely on old code without storage "
                 "(no restart performed)")
        elif not isinstance(storage, dict):
            fail("presets.storage present",
                 f"'storage' is {type_name(storage)}, expected object")
        else:
            ok("presets.storage present",
               f"keys={sorted(storage)}")

    # -------------------------------------------------------------- state
    state, _st, err = get_json(opener, base + "/api/radio/state",
                               timeout=REQ_TIMEOUT)
    ready_track_url = None
    if state is None:
        fail("GET /api/radio/state", err)
        fail("state.mode is object", "blocked: no state payload")
        fail("state.mode.turbo is bool", "blocked: no state payload")
        fail("state.cache is object", "blocked: no state payload")
        fail("state.pools is list", "blocked: no state payload")
        fail("state.storage is object", "blocked: no state payload")
    elif not isinstance(state, dict):
        fail("GET /api/radio/state", f"top level is {type_name(state)}")
        fail("state.mode is object", "blocked: state not an object")
        fail("state.mode.turbo is bool", "blocked: state not an object")
        fail("state.cache is object", "blocked: state not an object")
        fail("state.pools is list", "blocked: state not an object")
        fail("state.storage is object", "blocked: state not an object")
    else:
        ok("GET /api/radio/state", "200 JSON object")

        mode = state.get("mode", MISSING)
        if mode is MISSING:
            fail("state.mode is object", "key absent")
            fail("state.mode.turbo is bool", "blocked: mode absent")
        elif not isinstance(mode, dict):
            fail("state.mode is object",
                 f"'mode' is {type_name(mode)}, expected object")
            fail("state.mode.turbo is bool", "blocked: mode not an object")
        else:
            ok("state.mode is object",
               f"goal={mode.get('goal')!r} lang={mode.get('lang')!r}")
            turbo = mode.get("turbo", MISSING)
            if turbo is MISSING:
                fail("state.mode.turbo is bool",
                     "key absent — server likely on old code without turbo "
                     "(no restart performed)")
            elif isinstance(turbo, bool):
                ok("state.mode.turbo is bool", f"turbo={turbo}")
            else:
                fail("state.mode.turbo is bool",
                     f"'turbo' is {type_name(turbo)}, expected bool")

        cache = state.get("cache", MISSING)
        if cache is MISSING:
            fail("state.cache is object", "key absent")
        elif not isinstance(cache, dict):
            fail("state.cache is object",
                 f"'cache' is {type_name(cache)}, expected object")
        else:
            rc = cache.get("ready_count", MISSING)
            if rc is MISSING:
                fail("state.cache is object", "cache.ready_count absent")
            elif isinstance(rc, bool) or not isinstance(rc, int):
                fail("state.cache is object",
                     f"cache.ready_count is {type_name(rc)}, expected int")
            else:
                ok("state.cache is object", f"ready_count={rc}")

        pools = state.get("pools", MISSING)
        if pools is MISSING:
            fail("state.pools is list", "key absent")
        elif not isinstance(pools, list):
            fail("state.pools is list",
                 f"'pools' is {type_name(pools)}, expected list")
        else:
            ok("state.pools is list", f"{len(pools)} pool(s)")

        storage = state.get("storage", MISSING)
        if storage is MISSING:
            fail("state.storage is object",
                 "key absent — server likely on old code without storage "
                 "(no restart performed)")
        elif not isinstance(storage, dict):
            fail("state.storage is object",
                 f"'storage' is {type_name(storage)}, expected object")
        else:
            td, drv, free = (storage.get("tracks_dir", MISSING),
                             storage.get("drive", MISSING),
                             storage.get("free_gib", MISSING))
            problems = []
            if not isinstance(td, str):
                problems.append(f"tracks_dir={type_name(td) if td is not MISSING else 'absent'}")
            if not isinstance(drv, str):
                problems.append(f"drive={type_name(drv) if drv is not MISSING else 'absent'}")
            if isinstance(free, bool) or not isinstance(free, (int, float)):
                problems.append(f"free_gib={type_name(free) if free is not MISSING else 'absent'}")
            if problems:
                fail("state.storage is object", "; ".join(problems))
            else:
                ok("state.storage is object",
                   f"tracks_dir={td!r} drive={drv!r} free_gib={free}")

        # remember a ready track for the audio probe (before POST mode)
        ready = state.get("ready")
        if isinstance(ready, list) and ready and isinstance(ready[0], dict):
            track = ready[0]
            url = track.get("audio_url")
            if isinstance(url, str) and url:
                ready_track_url = (url if url.startswith("http")
                                   else base + "/" + url.lstrip("/"))
            elif track.get("id") is not None:
                ready_track_url = f"{base}/audio/{track['id']}.opus"

    # -------------------------------------------------------------- audio
    if not ready_track_url:
        skip("GET /audio/<id>.<ext> -> 200", "no ready track in state")
        skip("GET /audio Range bytes=0-1023 -> 206",
             "no ready track in state")
    else:
        shown = ready_track_url[len(base):] if ready_track_url.startswith(base) \
            else ready_track_url
        try:
            status, _h, body = http(opener, "GET", ready_track_url,
                                    timeout=REQ_TIMEOUT, read_limit=4096)
            if status == 200 and body:
                ok("GET /audio/<id>.<ext> -> 200",
                   f"{shown} HTTP 200, {len(body)}+ bytes read")
            else:
                fail("GET /audio/<id>.<ext> -> 200",
                     f"{shown} HTTP {status}, {len(body)} bytes read")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            fail("GET /audio/<id>.<ext> -> 200",
                 f"{shown} request error: {exc!r}"[:200])
        try:
            status, hdrs, body = http(
                opener, "GET", ready_track_url, timeout=REQ_TIMEOUT,
                headers={"Range": "bytes=0-1023"}, read_limit=4096)
            cr = hdrs.get("Content-Range") or hdrs.get("content-range") or ""
            if status == 206 and len(body) <= 1024:
                ok("GET /audio Range bytes=0-1023 -> 206",
                   f"{shown} HTTP 206, Content-Range: {cr!r}, "
                   f"{len(body)} bytes")
            else:
                fail("GET /audio Range bytes=0-1023 -> 206",
                     f"{shown} HTTP {status}, Content-Range: {cr!r}, "
                     f"{len(body)} bytes (expected 206, <=1024 bytes)")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            fail("GET /audio Range bytes=0-1023 -> 206",
                 f"{shown} request error: {exc!r}"[:200])

    # --------------------------------------------------------- POST mode
    # Safe payload: no heavy genre switch (genre_id=null, goal=mix).
    safe_mode = {"goal": "mix", "lang": "all", "genre_id": None,
                 "buffer": 2, "turbo": False, "settings": {"duration": 180}}
    try:
        status, _h, body = http(opener, "POST", base + "/api/radio/mode",
                                timeout=REQ_TIMEOUT, json_body=safe_mode)
        if 200 <= status < 300:
            detail = f"HTTP {status} for goal=mix lang=all genre_id=null " \
                     f"buffer=2 turbo=false duration=180"
            try:
                echo = json.loads(body.decode("utf-8"))
                m = echo.get("mode") if isinstance(echo, dict) else None
                if isinstance(m, dict) and "turbo" in m:
                    detail += f"; echo mode.turbo={m['turbo']!r}"
                elif isinstance(m, dict):
                    detail += "; echo mode has no turbo key (old code?)"
            except ValueError:
                pass
            ok("POST /api/radio/mode (safe) -> 200", detail)
        else:
            snippet = body.decode("utf-8", "replace")[:160].replace("\n", " ")
            fail("POST /api/radio/mode (safe) -> 200",
                 f"HTTP {status}: {snippet}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        fail("POST /api/radio/mode (safe) -> 200",
             f"request error: {exc!r}"[:200])

    return finish(started)


def finish(started) -> int:
    passed = sum(1 for s, _n, _d in results if s == "PASS")
    failed = sum(1 for s, _n, _d in results if s == "FAIL")
    skipped = sum(1 for s, _n, _d in results if s == "SKIP")
    elapsed = time.monotonic() - started
    print("=" * 64, flush=True)
    verdict = "PASS" if failed == 0 else "FAIL"
    print(f"SMOKE {verdict}: {passed} passed, {failed} failed, "
          f"{skipped} skipped, elapsed {elapsed:.1f}s", flush=True)
    if failed:
        print("Failed points:", flush=True)
        for s, name, detail in results:
            if s == "FAIL":
                print(f"  - {name} -- {detail}", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
