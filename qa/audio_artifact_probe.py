#!/usr/bin/env python3
"""Artifact probe for stored radio tracks: shimmer, echo, clipping, band levels.

Answers one question for the «металлическое шуршание» report: is the artifact
in the generated files or in the playback chain? The probe decodes the newest
stored tracks with ffmpeg and measures the metrics that separate the known
mechanisms (research/flash-quality/05-anti-slop-qa.md symptom 15, Tavily
addendum in plans/metallic-rustle-echo):

  bands        energy share of 0-200 / 200-2k / 2k-8k / 8k-16k / 16k-24k Hz
  shimmer      share of 4-16 kHz energy sitting in «stable» bins: narrow
               resonances whose magnitude barely changes from frame to frame
               (low CV across STFT frames) — the neural-codec metallic
               shimmer signature
  echo         cepstral peak quefrency in 0.4-42 ms and its prominence over
               the median (a delayed copy of the signal: 3-20 ms = metallic
               comb, >30 ms = audible echo/doubling)
  clip         share of samples above 0.999 (soft-clip saturated output)
  rms/peak     level sanity

Every value comes from a fixed set of 30 s windows per file (start, middle,
end), so a 9 minute track costs the same as a short one.

Calibration: the stored lo-fi tracks scored 0.000-0.008 (energetic bins of
4-16 kHz run CV 0.4-3.0, see --stable-cv); a synthetic steady 9 kHz tone mixed
40 dB below the track scores 0.997; the one real track above the flag
(fce56a4aadb7, 0.23) asks for «tape hiss texture» in its caption — the probe
sees steady high-band texture whatever caused it.

Usage:
  python qa/audio_artifact_probe.py [--tracks-dir DIR] [--count N=12]
                                    [--chrono newest|oldest|largest]
                                    [--ffmpeg PATH] [--window 30]
                                    [--json PATH=qa/audio_artifact_probe.json]
                                    [--flag-above 0.10] [--stable-cv 0.8]
                                    [--list] [PATH ...]
Exit: 0 = wrote the report (no track above --flag-above), 1 = at least one
flagged, 2 = setup error (no ffmpeg, no tracks, numpy/scipy missing).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy.signal import stft

FFMPEG_FIXED = os.environ.get("TRACK_FFMPEG") or r"C:\ffmpeg\bin\ffmpeg.exe"
FFPROBE_FIXED = os.environ.get("TRACK_FFPROBE") or r"C:\ffmpeg\bin\ffprobe.exe"
SAMPLE_RATE = 48_000
CHANNELS = 2
BAND_EDGES = [(0, 200), (200, 2_000), (2_000, 8_000), (8_000, 16_000), (16_000, 24_000)]
SHIMMER_BAND = (4_000, 16_000)
STFT_N = 4096
STFT_HOP = 1024
STFT_MIN_FRAMES = 48  # ~1 s of frames: below that CV is meaningless
# A bin is «stable» when its magnitude hardly moves across frames (low CV) and
# it carries real energy relative to the loudest bin of the band. Measured on
# the 29 stored lo-fi tracks the energetic bins of 4-16 kHz run CV 0.4-3.0
# (median 1.2-2.8), so 0.8 keeps steady resonances and drops ordinary music.
STABLE_CV = 0.8
STABLE_FLOOR_REL = 0.01  # mean energy above -20 dB of the band's loudest bin
SHIMMER_FLAG_DEFAULT = 0.10
CEPH_QUEFRENCY = (20, 2_000)  # samples at 48 kHz: 0.42-41.7 ms


def _find_tool(name: str, fixed: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    return fixed if fixed and os.path.isfile(fixed) else None


def _default_tracks_dir() -> str:
    env = os.environ.get("TRACKS_DIR")
    if env:
        return env
    state = Path(__file__).resolve().parent.parent / "state_db.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
        if isinstance(data.get("tracks_dir"), str) and data["tracks_dir"]:
            return data["tracks_dir"]
    except Exception:
        pass
    return r"C:\tracks"


def _discover(tracks_dir: str, count: int, order: str) -> list[str]:
    root = Path(tracks_dir)
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir()
             if p.is_file() and p.suffix.lower() in (".opus", ".wav")]
    key = {
        "newest": lambda p: p.stat().st_mtime,
        "oldest": lambda p: -p.stat().st_mtime,
        "largest": lambda p: p.stat().st_size,
    }.get(order, lambda p: p.stat().st_mtime)
    files.sort(key=key, reverse=True)
    return [str(p) for p in files[:count]] if count > 0 else [str(p) for p in files]


def _duration_sec(path: str, ffprobe: str | None) -> float | None:
    if path.lower().endswith(".wav"):
        try:
            import wave
            with wave.open(path, "rb") as w:
                return round(w.getnframes() / float(w.getframerate() or 1), 2)
        except Exception:
            pass
    if not ffprobe:
        return None
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, timeout=120)
        return round(float(proc.stdout.decode("utf-8", "replace").strip()), 2)
    except Exception:
        return None


def _decode(path: str, ffmpeg: str, start: float, seconds: float) -> np.ndarray:
    """Decode one stereo float segment at 48 kHz -> (samples, 2) float32."""
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{seconds:.3f}",
         "-i", path, "-f", "f32le", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True, timeout=600)
    if proc.returncode != 0 and not proc.stdout:
        tail = (proc.stderr or b"").decode("utf-8", "replace").strip()[-200:]
        raise RuntimeError(f"ffmpeg decode failed: {tail}")
    data = np.frombuffer(proc.stdout, dtype="<f4")
    usable = (len(data) // CHANNELS) * CHANNELS
    return data[:usable].reshape(-1, CHANNELS)


def _segment_windows(duration: float | None, window: float) -> list[tuple[float, float]]:
    """Start/middle/end windows; short tracks collapse to one."""
    if not duration or duration <= window * 1.2:
        return [(0.0, window if not duration else min(window, duration))]
    last = max(0.0, duration - window)
    return [(0.0, window), (max(0.0, duration / 2 - window / 2), window), (last, window)]


def _stft_frames(segment: np.ndarray) -> np.ndarray:
    mono = segment.mean(axis=1).astype(np.float32)
    if len(mono) < STFT_N * 2:
        return np.empty((0, STFT_N // 2 + 1), np.float32)
    freqs, _, spec = stft(
        mono, fs=SAMPLE_RATE, window="hann", nperseg=STFT_N, noverlap=STFT_N - STFT_HOP,
        boundary=None, padded=False, return_onesided=True)
    del freqs
    return np.abs(spec).astype(np.float32).T  # frames x bins


def _band_db(mag: np.ndarray) -> list[dict]:
    freqs = np.fft.rfftfreq(STFT_N, 1.0 / SAMPLE_RATE)
    power = np.mean(mag.astype(np.float64) ** 2, axis=0)
    total = float(power.sum()) or 1.0
    out = []
    for lo, hi in BAND_EDGES:
        m = (freqs >= lo) & (freqs < hi)
        share = float(power[m].sum() / total) if m.any() else 0.0
        out.append({"lo": lo, "hi": hi, "db": round(10 * math.log10(share + 1e-30), 1)})
    return out


def _shimmer(mag: np.ndarray, stable_cv: float = STABLE_CV) -> dict:
    """Stable-bin energy share in the 4-16 kHz band (shimmer score)."""
    freqs = np.fft.rfftfreq(STFT_N, 1.0 / SAMPLE_RATE)
    band = (freqs >= SHIMMER_BAND[0]) & (freqs < SHIMMER_BAND[1])
    if mag.shape[0] < STFT_MIN_FRAMES or not band.any():
        return {"score": None, "stable_bins": 0, "frames": int(mag.shape[0]), "cv_median": None}
    sub = mag[:, band].astype(np.float64)
    mean = sub.mean(axis=0)
    std = sub.std(axis=0)
    cv = std / (mean + 1e-9)
    energy = mean ** 2
    floor = STABLE_FLOOR_REL * float(energy.max()) if energy.max() > 0 else 0.0
    energetic = energy > floor
    stable = (cv < stable_cv) & energetic
    total = float(energy.sum()) or 1.0
    score = float(energy[stable].sum() / total) if stable.any() else 0.0
    peaks = []
    if stable.any():
        idx = np.argsort(energy * stable)[-5:][::-1]
        bf = freqs[band]
        peaks = [round(float(bf[i]), 0) for i in idx if stable[i]]
    return {
        "score": round(score, 3),
        "stable_bins": int(stable.sum()),
        "frames": int(mag.shape[0]),
        "cv_median": round(float(np.median(cv[energetic])), 3) if energetic.any() else None,
        "peaks_hz": peaks,
    }


def _echo(mag: np.ndarray) -> dict:
    """Real-cepstrum peak in the 0.4-42 ms quefrency range, averaged over frames."""
    if mag.shape[0] < 8:
        return {"quefrency_ms": None, "prominence": None}
    log_mag = np.log(mag.astype(np.float64) + 1e-9)
    cep = np.abs(np.fft.irfft(log_mag, n=STFT_N, axis=1)).mean(axis=0)
    lo, hi = CEPH_QUEFRENCY
    seg = cep[lo:hi]
    peak = int(np.argmax(seg)) + lo
    median = float(np.median(seg)) or 1e-9
    return {
        "quefrency_ms": round(peak / (SAMPLE_RATE / 1000.0), 2),
        "prominence": round(float(cep[peak] / median), 2),
    }


def probe_file(path: str, ffmpeg: str, ffprobe: str | None, window: float,
               stable_cv: float = STABLE_CV) -> dict:
    duration = _duration_sec(path, ffprobe)
    record: dict = {"path": path, "name": os.path.basename(path),
                    "duration_sec": duration, "error": None}
    try:
        windows = _segment_windows(duration, window)
        rms_values, peak = [], 0.0
        clip_hits = 0
        total_samples = 0
        mags = []
        for start, seconds in windows:
            seg = _decode(path, ffmpeg, start, seconds)
            if not len(seg):
                continue
            flat = seg.reshape(-1).astype(np.float64)
            rms_values.append(float(np.sqrt(np.mean(flat ** 2))))
            peak = max(peak, float(np.abs(seg).max()))
            clip_hits += int((np.abs(seg) > 0.999).sum())
            total_samples += seg.size
            mags.append(_stft_frames(seg))
        if not rms_values:
            raise RuntimeError("no audio decoded")
        mag = np.concatenate([m for m in mags if len(m)], axis=0) if any(len(m) for m in mags) else np.empty((0, STFT_N // 2 + 1), np.float32)
        record.update({
            "rms": round(float(np.mean(rms_values)), 4),
            "peak": round(peak, 3),
            "clip_share": round(clip_hits / max(1, total_samples), 6),
            "windows": len(windows),
            "bands": _band_db(mag) if len(mag) else [],
            "shimmer": _shimmer(mag, stable_cv),
            "echo": _echo(mag),
        })
    except Exception as error:  # keep the report for the other files
        record["error"] = f"{type(error).__name__}: {error}"
    return record


def _summary(records: list[dict], flag_above: float) -> dict:
    scores = [r["shimmer"]["score"] for r in records
              if not r["error"] and r.get("shimmer", {}).get("score") is not None]
    flagged = [r["name"] for r in records
               if not r["error"] and (r.get("shimmer") or {}).get("score") is not None
               and r["shimmer"]["score"] > flag_above]
    def pct(q: float) -> float | None:
        return round(float(np.percentile(scores, q)), 3) if scores else None
    return {
        "files": len(records),
        "errors": sum(1 for r in records if r["error"]),
        "shimmer_score": {
            "min": round(min(scores), 3) if scores else None,
            "p50": pct(50), "p90": pct(90),
            "max": round(max(scores), 3) if scores else None,
        },
        "flag_above": flag_above,
        "flagged": flagged,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", help="explicit audio files (default: newest in tracks dir)")
    parser.add_argument("--tracks-dir", default=None, help="tracks directory (default: TRACKS_DIR / state_db / C:\\tracks)")
    parser.add_argument("--count", type=int, default=12, help="how many newest tracks to probe (0 = all)")
    parser.add_argument("--chrono", choices=("newest", "oldest", "largest"), default="newest")
    parser.add_argument("--ffmpeg", default=None, help="ffmpeg executable")
    parser.add_argument("--ffprobe", default=None, help="ffprobe executable")
    parser.add_argument("--window", type=float, default=30.0, help="seconds per STFT window")
    parser.add_argument("--json", default=None, help="report path (default: qa/audio_artifact_probe.json)")
    parser.add_argument("--flag-above", type=float, default=SHIMMER_FLAG_DEFAULT,
                        help="shimmer score that flags a track")
    parser.add_argument("--stable-cv", type=float, default=STABLE_CV,
                        help="CV across STFT frames below which a bin counts as a steady resonance")
    parser.add_argument("--list", action="store_true", help="print every record and exit")
    args = parser.parse_args(argv)

    ffmpeg = _find_tool("ffmpeg", args.ffmpeg or FFMPEG_FIXED)
    ffprobe = _find_tool("ffprobe", args.ffprobe or FFPROBE_FIXED)
    if not ffmpeg:
        print("ERROR: ffmpeg not found (set --ffmpeg or TRACK_FFMPEG)", file=sys.stderr)
        return 2
    files = list(args.paths) or _discover(args.tracks_dir or _default_tracks_dir(), args.count, args.chrono)
    if not files:
        print("ERROR: no audio files to probe", file=sys.stderr)
        return 2
    explicit = bool(args.paths)

    records = []
    for path in files:
        if not explicit and not os.path.isfile(path):
            # A played track is rotated out of the tracks dir while we work.
            print(f"SKIP  {os.path.basename(path)}: vanished from the tracks dir", flush=True)
            continue
        record = probe_file(path, ffmpeg, ffprobe, args.window, args.stable_cv)
        records.append(record)
        name = record["name"]
        if record["error"]:
            print(f"ERROR {name}: {record['error']}", flush=True)
            continue
        sh = record["shimmer"]
        echo = record["echo"]
        bands = " ".join(f"{b['lo']//1000 if b['lo']>=1000 else b['lo']}/"
                         f"{b['hi']//1000 if b['hi']>=1000 else b['hi']}k:{b['db']:.0f}"
                         for b in record["bands"])
        print(f"OK    {name}  dur={record['duration_sec']} rms={record['rms']} peak={record['peak']} "
              f"shimmer={sh.get('score')} stable_bins={sh.get('stable_bins')} "
              f"echo={echo.get('quefrency_ms')}ms x{echo.get('prominence')} "
              f"clip={record['clip_share']:.1e} | {bands}", flush=True)

    summary = _summary(records, args.flag_above)
    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "summary": summary, "tracks": records}
    out = Path(args.json) if args.json else Path(__file__).resolve().parent / "audio_artifact_probe.json"
    try:
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as error:
        print(f"ERROR: cannot write {out}: {error}", file=sys.stderr)
        return 2
    print(f"\nreport: {out}", flush=True)
    print(f"summary: {json.dumps(summary, ensure_ascii=False)}", flush=True)
    if args.list:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    return 1 if summary["flagged"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
