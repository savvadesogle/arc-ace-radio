#!/usr/bin/env python3
"""measure.py — замер буфера предгенерации радио AceMusic (ahead-of-playback).

Режимы
------
1) Radio poll (основной): каждые --interval секунд (по умолчанию 5) опрашивает
   GET http://127.0.0.1:23800/api/radio/state в течение --window секунд
   (по умолчанию 480 = 8 мин), фиксирует моменты первого появления ready-треков
   (по id; длительность берёт из duration_sec, время старта — из created_at)
   и печатает JSON: число готовых за окно, средний wall-time генерации трека,
   realtime factor = сумма длительностей готовых / wall-время окна и
   рекомендуемый размер буфера.
2) Logs (автоматический фолбэк, если радио-сервер недоступен, или --force-logs):
   парсит C:\\Users\\uuk\\.config\\outputs\\logs\\lm.log, service.log
   (C:\\Users\\uuk\\.config\\acemusic\\service.log) и соседний audio.log,
   ищет строки вида "DiT window ... in X s" и "music finished ... tok/s",
   а также cpp-строки "[LM] stage: N tokens, prefill P s, decode D s"
   (музыкальная стадия = крупные N, tok/s = N/D), оценивает скорости и
   ту же рекомендацию буфера по модели из ANALYSIS.md. Без падений при
   отсутствии файлов/строк.

Только stdlib (Python 3.11+). Вывод — один JSON-объект в stdout.
AceMusic на 23765 не трогается; радио-сервер только опрашивается GET-ом.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:23800/api/radio/state"
LM_LOG = Path(r"C:\Users\uuk\.config\outputs\logs\lm.log")
SERVICE_LOG = Path(r"C:\Users\uuk\.config\acemusic\service.log")
AUDIO_LOG = Path(r"C:\Users\uuk\.config\outputs\logs\audio.log")

# Модель по умолчанию (см. ANALYSIS.md): токенов в секунде аудио, окно DiT ~30 с.
TOKENS_PER_SEC = 22.9167          # 120 с ≈ 2750 music-токенов (диапазон 2500–3000)
DIT_WINDOW_SEC = 30.0             # 768 фреймов ≈ 30 с аудио
DEF_TOK_S = 55.0                  # cpp LM Vulkan Q4, карта с аудио ~54
DEF_DIT_SEC = 21.6                # окно @15 шагов (23 с @16 × 15/16)
DEF_DEC_SEC = 5.0                 # decoder на окно (диапазон 2–9)
DEF_PLAN_SEC = 10.0               # plan-stage + служебные паузы
JITTER = 1.3                      # запас на пики DiT/plan при расчёте буфера
UI_BUFFER_MAX = 5                 # index.html: min=1 max=5


# --------------------------------------------------------------------------- utils
def _median(xs):
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _mean(xs):
    return (sum(xs) / len(xs)) if xs else None


def _stats(xs):
    if not xs:
        return {"count": 0, "median": None, "mean": None, "min": None, "max": None}
    return {
        "count": len(xs),
        "median": round(_median(xs), 2),
        "mean": round(_mean(xs), 2),
        "min": round(min(xs), 2),
        "max": round(max(xs), 2),
    }


def _fnum(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x >= 0 else None


def parse_created_at(v):
    """created_at -> epoch seconds (float) или None. ISO-строка или число."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def recommend_buffer(wall_sec, dur_sec):
    """Буфер (треков вперёд), чтобы одна медленная генерация не рвала эфир,
    пока играет запас: ceil(JITTER * W / D), кламп в диапазон UI [1..5]."""
    if not wall_sec or wall_sec <= 0 or not dur_sec or dur_sec <= 0:
        return 2
    b = math.ceil(JITTER * wall_sec / dur_sec)
    return max(1, min(UI_BUFFER_MAX, b))


def first_gap_minutes(wall_sec, dur_sec, buffer):
    """Минуты от старта (буфер полон, генерация идёт непрерывно), когда запас
    впервые кончится при W > D. None, если генерация не отстаёт от эфира."""
    if not wall_sec or wall_sec <= dur_sec or dur_sec <= 0:
        return None
    k = math.floor(buffer * dur_sec / (wall_sec - dur_sec)) + 1
    return round((buffer + k) * dur_sec / 60.0, 1)


def estimate_wall(dur_sec, tok_s, dit_sec, dec_sec=DEF_DEC_SEC, plan_sec=DEF_PLAN_SEC):
    windows = math.ceil(dur_sec / DIT_WINDOW_SEC)
    lm = TOKENS_PER_SEC * dur_sec / tok_s
    return round(lm + windows * dit_sec + windows * dec_sec + plan_sec, 1)


# --------------------------------------------------------------------------- radio poll
def extract_ready(state):
    """Достать список ready-треков из state любой разумной формы."""
    if not isinstance(state, dict):
        return []
    for key in ("ready", "tracks", "queue"):
        v = state.get(key)
        if isinstance(v, list):
            return [t for t in v if isinstance(t, dict)]
    for v in state.values():  # один уровень вложенности (напр. {"state": {...}})
        if isinstance(v, dict):
            got = extract_ready(v)
            if got:
                return got
    return []


def track_id(t):
    tid = t.get("id")
    if tid is None:
        tid = t.get("track_id") or t.get("song_id")
    if tid is None:
        tid = f"{t.get('title')}|{t.get('created_at')}"
    return str(tid)


def fetch_state(url, timeout=3.0):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def poll_radio(url, interval, window, def_duration):
    started_mono = time.monotonic()
    started_wall = time.time()
    deadline = started_mono + window
    seen = {}          # id -> first-seen monotonic
    new_tracks = []    # появившиеся ПОСЛЕ первого снимка (завершения генераций)
    polls = 0
    initial_ready = None
    snapshotted = False  # первый успешный снимок: просто запоминаем, не считаем новыми

    while True:
        now_mono = time.monotonic()
        now_wall = time.time()
        try:
            state = fetch_state(url, timeout=3.0)
        except Exception:
            state = None
        polls += 1
        if state is not None:
            ready = extract_ready(state)
            if initial_ready is None:
                initial_ready = len(ready)
            is_first_snapshot = not snapshotted
            snapshotted = True
            for t in ready:
                tid = track_id(t)
                if tid not in seen:
                    seen[tid] = now_mono
                    if not is_first_snapshot:
                        created = parse_created_at(t.get("created_at"))
                        span = None
                        if created is not None:
                            cand = now_wall - created
                            if 0 < cand < 4 * 3600:
                                span = round(cand, 1)
                        new_tracks.append({
                            "id": tid,
                            "first_seen_offset_sec": round(now_mono - started_mono, 1),
                            "duration_sec": _fnum(t.get("duration_sec")),
                            "created_at": t.get("created_at"),
                            "generation_span_sec": span,
                        })
        if time.monotonic() >= deadline:
            break
        time.sleep(max(0.0, min(interval, deadline - time.monotonic())))

    elapsed = round(time.monotonic() - started_mono, 1)
    durations = [t["duration_sec"] for t in new_tracks if t["duration_sec"]]
    spans = [t["generation_span_sec"] for t in new_tracks if t["generation_span_sec"]]
    offsets = [t["first_seen_offset_sec"] for t in new_tracks]
    interarrivals = [round(b - a, 1) for a, b in zip(offsets, offsets[1:]) if b > a]

    wall_est = _mean(spans) if spans else (_mean(interarrivals) if interarrivals else None)
    med_dur = _median(durations) or def_duration
    buf = recommend_buffer(wall_est, med_dur)
    sum_dur = round(sum(durations), 1) if durations else 0.0

    return {
        "mode": "radio_poll",
        "server_available": True,
        "url": url,
        "window_sec_requested": window,
        "elapsed_sec": elapsed,
        "polls": polls,
        "initial_ready": initial_ready if initial_ready is not None else 0,
        "new_ready_count": len(new_tracks),
        "sum_duration_new_sec": sum_dur,
        "realtime_factor": round(sum_dur / elapsed, 3) if new_tracks and elapsed > 0 else None,
        "mean_generation_wall_sec": round(wall_est, 1) if wall_est else None,
        "mean_created_span_sec": round(_mean(spans), 1) if spans else None,
        "mean_interarrival_sec": round(_mean(interarrivals), 1) if interarrivals else None,
        "median_duration_sec": round(med_dur, 1),
        "recommended_buffer": buf,
        "first_gap_eta_min_at_recommended": first_gap_minutes(wall_est, med_dur, buf),
        "note": ("buffer = ceil(1.3 * W / D); при W > D буфер лишь отодвигает первую "
                 "паузу (first_gap_eta_min), а не чинит отставание продюсера."),
        "tracks": new_tracks,
    }


# --------------------------------------------------------------------------- log analysis
DIT_PRIMARY = re.compile(r"DiT[^\n]*?\bin\s+([0-9]+(?:\.[0-9]+)?)\s*s\b", re.I)
DIT_FALLBACK = re.compile(r"DiT\s+window[^\n]*?([0-9]+(?:\.[0-9]+)?)\s*s\b", re.I)
MUSIC_FINISHED = re.compile(r"music finished[^\n]*?([0-9]+(?:\.[0-9]+)?)\s*tok/s", re.I)
FINISHED_TOKS = re.compile(r"finished[^\n]*?([0-9]+(?:\.[0-9]+)?)\s*tok/s", re.I)
LM_STAGE = re.compile(r"\[LM\] stage:\s*(\d+) tokens, prefill ([0-9.]+) s, decode ([0-9.]+) s")


def read_lines(path: Path):
    """(exists, n_lines, lines_kept). Большие файлы читаем с хвоста, без падений."""
    if not path.exists():
        return False, 0, []
    try:
        size = path.stat().st_size
        limit = 32 * 1024 * 1024
        if size > limit:
            with path.open("rb") as fh:
                fh.seek(size - limit)
                fh.readline()
                raw = fh.read()
            text = raw.decode("utf-8", "replace")
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True, 0, []
    lines = text.splitlines()
    return True, len(lines), lines


def analyze_logs(paths, def_duration):
    dit_secs, music_toks, stage_toks, plan_secs = [], [], [], []
    files = {}
    for label, path in paths:
        exists, n_lines, lines = read_lines(path)
        files[label] = {"path": str(path), "exists": exists, "lines": n_lines}
        for line in lines:
            m = DIT_PRIMARY.search(line) or DIT_FALLBACK.search(line)
            if m:
                dit_secs.append(float(m.group(1)))
                continue
            low = line.lower()
            if "music" in low and "finished" in low:
                m = MUSIC_FINISHED.search(line) or FINISHED_TOKS.search(line)
                if m:
                    music_toks.append(float(m.group(1)))
                    continue
            m = LM_STAGE.search(line)
            if m:
                tokens, decode = int(m.group(1)), float(m.group(3))
                if decode > 0 and tokens >= 1000 and decode >= 5:
                    stage_toks.append(round(tokens / decode, 1))  # музыкальная стадия cpp
                elif decode > 0 and tokens < 1000:
                    plan_secs.append(decode)

    tok_s = _median(music_toks) or _median(stage_toks) or DEF_TOK_S
    tok_source = ("music finished" if music_toks else
                  "cpp [LM] stage decode" if stage_toks else "default 55 (ANALYSIS.md)")
    dit_sec = _median(dit_secs) or DEF_DIT_SEC
    dit_source = "log median" if dit_secs else "default 21.6 @15 шагов (ANALYSIS.md)"

    estimates = {}
    for d in (60, 120, 180, 240):
        w = estimate_wall(d, tok_s, dit_sec)
        estimates[str(d)] = {
            "est_wall_sec": w,
            "est_realtime_factor": round(d / w, 2) if w else None,
            "recommended_buffer": recommend_buffer(w, d),
        }
    w_def = estimate_wall(def_duration, tok_s, dit_sec)

    return {
        "mode": "logs",
        "server_available": False,
        "files": files,
        "dit_window_sec": _stats(dit_secs),
        "music_tok_s": _stats(music_toks),
        "lm_stage_decode_tok_s": _stats(stage_toks),
        "plan_stage_decode_sec": _stats(plan_secs),
        "assumptions": {
            "tok_s_used": round(tok_s, 1),
            "tok_s_source": tok_source,
            "dit_window_sec_used": round(dit_sec, 1),
            "dit_window_sec_source": dit_source,
            "decoder_sec_per_window": DEF_DEC_SEC,
            "plan_sec": DEF_PLAN_SEC,
            "tokens_per_audio_sec": TOKENS_PER_SEC,
        },
        "estimates": estimates,
        "recommended_buffer": recommend_buffer(w_def, def_duration),
        "first_gap_eta_min_at_recommended": first_gap_minutes(w_def, def_duration,
                                                              recommend_buffer(w_def, def_duration)),
        "note": ("Оценки по модели ANALYSIS.md (окно DiT ≈30 с, decoder 5 с/окно, plan 10 с). "
                 "Если строк DiT/music finished в логах нет — взяты дефолты замеров; "
                 "поднимите радио-сервер и повторите без --force-logs для живого замера."),
    }


# --------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--interval", type=float, default=5.0, help="интервал опроса, с (5)")
    ap.add_argument("--window", type=float, default=480.0, help="окно опроса, с (480 = 8 мин)")
    ap.add_argument("--duration", type=float, default=120.0,
                    help="целевая длительность трека для рекомендации в log-режиме")
    ap.add_argument("--force-logs", action="store_true", help="сразу режим анализа логов")
    ap.add_argument("--lm-log", default=str(LM_LOG))
    ap.add_argument("--service-log", default=str(SERVICE_LOG))
    ap.add_argument("--audio-log", default=str(AUDIO_LOG))
    args = ap.parse_args(argv)

    result = None
    server_error = None
    if not args.force_logs:
        try:
            fetch_state(args.url, timeout=3.0)  # проверка доступности
        except Exception as exc:  # сервер не поднят — офлайн-анализ логов
            server_error = f"{type(exc).__name__}: {exc}"[:200]
        else:
            try:
                result = poll_radio(args.url, args.interval, args.window, args.duration)
            except KeyboardInterrupt:
                result = {"mode": "radio_poll", "server_available": True,
                          "note": "прервано пользователем", "recommended_buffer": 2}
    if result is None:
        result = analyze_logs(
            [("lm.log", Path(args.lm_log)),
             ("service.log", Path(args.service_log)),
             ("audio.log", Path(args.audio_log))],
            args.duration,
        )
        if server_error:
            result["server_error"] = server_error

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
