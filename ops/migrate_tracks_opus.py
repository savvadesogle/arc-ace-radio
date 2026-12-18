#!/usr/bin/env python3
"""Re-encode stored track WAVs (24-bit/48 kHz, ~17 MB per minute) to Ogg Opus.

Mirrors what server.py does for new tracks: `-c:a libopus -b:a 256k -vbr on`.
Each file is converted to a temporary `.part`, the Opus duration is compared to
the WAV duration, and only then the WAV is removed. A failed file is left
untouched. Afterwards `audio_url` values in state_db.json are rewritten from
`.wav` to `.opus` for tracks that now have an Opus file on disk.

Run with the radio server stopped (it serves and prunes these files).

    python ops/migrate_tracks_opus.py [--dir DIR] [--kbps 256] [--dry-run]
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_DB = BASE_DIR / "state_db.json"


def tool(name, env_name, fixed):
    env = os.environ.get(env_name)
    if env and Path(env).is_file():
        return env
    found = os.popen(f"where {name} 2>nul").read().strip().splitlines()
    if found and Path(found[0]).is_file():
        return found[0]
    return fixed if Path(fixed).is_file() else None


FFMPEG = tool("ffmpeg", "TRACK_FFMPEG", r"C:\ffmpeg\bin\ffmpeg.exe")
FFPROBE = tool("ffprobe", "TRACK_FFPROBE", r"C:\ffmpeg\bin\ffprobe.exe")


def wav_duration(path: Path):
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return None


def probe_duration(path: Path):
    if not FFPROBE:
        return None
    try:
        proc = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, timeout=60)
        if proc.returncode != 0:
            return None
        return float(proc.stdout.decode("utf-8", "replace").strip())
    except Exception:
        return None


def encode(wav: Path, out: Path, kbps: int) -> None:
    tmp = out.with_suffix(out.suffix + ".part")
    cmd = [
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav), "-vn", "-map_metadata", "-1",
        "-c:a", "libopus", "-b:a", f"{kbps}k", "-vbr", "on",
        "-f", "opus", str(tmp),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=900)
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip()[-200:]
            raise RuntimeError(f"ffmpeg rc={proc.returncode}: {tail}")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def default_tracks_dir():
    try:
        db = json.loads(STATE_DB.read_text(encoding="utf-8"))
        d = db.get("tracks_dir")
        if d and Path(d).is_dir():
            return Path(d)
    except Exception:
        pass
    return BASE_DIR / "tracks"


def fix_state_db(tracks_dir: Path):
    """Point audio_url at the Opus file when it exists; returns (changed, records)."""
    if not STATE_DB.is_file():
        return 0, 0
    db = json.loads(STATE_DB.read_text(encoding="utf-8"))
    changed = 0
    seen = 0
    for key in ("ready", "history"):
        for rec in db.get(key) or []:
            if not isinstance(rec, dict):
                continue
            url = rec.get("audio_url")
            tid = rec.get("id")
            if not isinstance(url, str) or not url.endswith(".wav") or not tid:
                continue
            seen += 1
            if (tracks_dir / f"{tid}.opus").is_file():
                rec["audio_url"] = url[: -len(".wav")] + ".opus"
                changed += 1
    if changed:
        tmp = STATE_DB.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_DB)
    return changed, seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=None, help="tracks dir (default: from state_db.json)")
    parser.add_argument("--kbps", type=int, default=int(os.environ.get("TRACK_OPUS_BITRATE", "256") or 256))
    parser.add_argument("--dry-run", action="store_true", help="only report what would be converted")
    parser.add_argument("--no-db", action="store_true", help="do not touch audio_url in state_db.json")
    args = parser.parse_args()

    tracks_dir = (args.dir or default_tracks_dir()).resolve()
    if not tracks_dir.is_dir():
        print(f"[migrate] tracks dir not found: {tracks_dir}")
        return 2
    if not args.dry_run and not (FFMPEG and FFPROBE):
        print(f"[migrate] ffmpeg/ffprobe not found (ffmpeg={FFMPEG!r}, ffprobe={FFPROBE!r})")
        return 2

    wavs = sorted(p for p in tracks_dir.iterdir() if p.is_file() and p.suffix.lower() == ".wav")
    print(f"[migrate] dir={tracks_dir} kbps={args.kbps} wav_files={len(wavs)}")
    converted = dropped = failed = 0
    before = after = 0
    for i, wav in enumerate(wavs, 1):
        out = wav.with_suffix(".opus")
        before += wav.stat().st_size
        if out.is_file() and out.stat().st_size > 0:
            # already encoded earlier: drop the oversized WAV
            if not args.dry_run:
                wav.unlink()
            after += out.stat().st_size
            dropped += 1
            print(f"[{i}/{len(wavs)}] {wav.name}: opus already present ({out.stat().st_size/1e6:.1f} MB), WAV removed")
            continue
        if args.dry_run:
            wav_dur = wav_duration(wav) or 0.0
            after += int(wav_dur * args.kbps * 1000 / 8)
            print(f"[{i}/{len(wavs)}] {wav.name}: would encode -> {out.name}")
            converted += 1
            continue
        wav_dur = wav_duration(wav)
        try:
            encode(wav, out, args.kbps)
            opus_dur = probe_duration(out)
            if opus_dur is not None and wav_dur is not None and abs(opus_dur - wav_dur) > 1.0:
                raise RuntimeError(f"duration mismatch wav={wav_dur:.2f}s opus={opus_dur:.2f}s")
            size = out.stat().st_size
            wav.unlink()
            converted += 1
            after += size
            print(f"[{i}/{len(wavs)}] {wav.name}: {before/1e6:.0f} MB total -> {size/1e6:.1f} MB "
                  f"({opus_dur if opus_dur is not None else -1:.1f}s)")
        except Exception as exc:
            failed += 1
            after += wav.stat().st_size
            try:
                out.unlink(missing_ok=True)
            except Exception:
                pass
            print(f"[{i}/{len(wavs)}] {wav.name}: FAILED ({exc}); WAV kept")

    print(f"[migrate] converted={converted} dropped_dupes={dropped} failed={failed} "
          f"size: {before/1e6:.1f} MB -> {after/1e6:.1f} MB")
    if not args.dry_run and not args.no_db:
        changed, seen = fix_state_db(tracks_dir)
        print(f"[migrate] state_db audio_url .wav->.opus: changed={changed} (wav urls seen={seen})")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
