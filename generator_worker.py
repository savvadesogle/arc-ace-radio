#!/usr/bin/env python3
"""Per-GPU resident ACE Flash worker for ace-radio (no acemusic.exe serve).

Runs under AceMusic's own Python environment. The radio server spawns one
process per GPU with:

    GGML_VK_VISIBLE_DEVICES=1|0   (llama.cpp / Vulkan device for the LM)
    --audio-device xpu:0|xpu:1    (PyTorch XPU device for DiT + decoder)

Keeping the match on one physical card:
    A770 ...0500 (no monitor)  = Vulkan1 = xpu:0 -> GGML_VK_VISIBLE_DEVICES=1
    A770 ...8500 (with monitor)= Vulkan0 = xpu:1 -> GGML_VK_VISIBLE_DEVICES=0

Protocol: JSON Lines on stdin/stdout (stdout is reserved for protocol; all
library/log output is redirected to stderr by the parent into a log file).

Parent -> worker:
    {"op":"health"}
    {"op":"generate","job":"<track_id>","options":{caption,lyrics,duration,
        seed,sampler,steps,redo,score_batch,cfg_scale,streaming,language,bpm}}
    {"op":"discard","path":"<session_dir>"}
    {"op":"shutdown"}

Worker -> parent:
    {"event":"ready","pid":..., "audio_device":..., "ggml":...}
    {"event":"health","ok":true,...}
    {"event":"generation_progress","job":..., "stage":..., "current":..., "total":...}
    {"event":"metadata","job":..., "metadata":{...}}
    {"event":"done","job":..., "session_id":..., "session_dir":..., "wav":...,
        "samples":..., "duration_sec":..., "music_tokens":..., "metadata":{...}}
    {"event":"error","job":..., "message":...}
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from threading import Lock


def _protocol_output():
    """Reserve the real stdout for protocol JSON; send all other prints to stderr."""
    sys.stdout.flush()
    output = os.fdopen(
        os.dup(sys.stdout.fileno()), "w", encoding="utf-8", errors="backslashreplace", buffering=1
    )
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    from acemusic.backend import add_model_arguments

    add_model_arguments(parser)
    parser.add_argument("--out", type=Path, required=True, help="working directory for sessions and logs")
    args = parser.parse_args()

    # UTF-8 streams like the other entry points; then keep stdout for the protocol.
    try:
        from acemusic.host.encoding import utf8_streams

        utf8_streams()
    except Exception:
        pass
    output = _protocol_output()
    write_lock = Lock()

    def send(message):
        line = json.dumps(message, ensure_ascii=False, allow_nan=False, default=str)
        with write_lock:
            output.write(line + "\n")
            output.flush()

    try:
        from acemusic.host.logging_setup import configure
        from acemusic.audio_output import committed_pcm, write_wav
        from acemusic.backend import worker_commands
        from acemusic.options import validate_options
        from acemusic.pipeline import Pipeline
        from acemusic.session import Session
        from acemusic.timeline import SAMPLE_RATE

        configure("radio-worker")
    except Exception as error:  # pragma: no cover - environment failure
        send({"event": "fatal", "message": f"import failed: {type(error).__name__}: {error}"})
        return 1

    class JobSession(Session):
        """Session that forwards live progress/metadata to the radio server."""

        def __init__(self, root, options, job):
            super().__init__(root, options)
            self.job = job
            self.last_metadata = None

        def total_frames(self):
            """Music-token budget of the requested duration (25 frames/s), or None."""
            try:
                duration = float(self.options.get("duration") or 0)
            except Exception:
                return None
            return max(1, int(round(duration * 25))) if duration > 0 else None

        def emit(self, event, **fields):
            super().emit(event, **fields)
            try:
                if event == "generation_progress":
                    send({
                        "event": "generation_progress",
                        "job": self.job,
                        "stage": fields.get("stage"),
                        "current": fields.get("current"),
                        "total": fields.get("total"),
                    })
                elif event == "decoder" and fields.get("end") is not None:
                    # Streaming renders window by window: the runtime reports
                    # music progress only until the first window is committed,
                    # so publish each decoded window's frame frontier instead
                    # (otherwise the card freezes at first_window 256/256).
                    total = self.total_frames()
                    end = int(fields.get("end") or 0)
                    if total and end > 0:
                        send({
                            "event": "generation_progress",
                            "job": self.job,
                            "stage": "window",
                            "current": min(end, total),
                            "total": total,
                        })
                elif event == "metadata":
                    meta = fields.get("metadata")
                    if isinstance(meta, dict):
                        self.last_metadata = meta
                        send({"event": "metadata", "job": self.job, "metadata": meta})
                elif event == "error":
                    send({"event": "log_error", "job": self.job,
                          "message": str(fields.get("message", ""))[:400]})
            except Exception:
                pass

    try:
        args.out.mkdir(parents=True, exist_ok=True)
        commands = worker_commands(args)
        pipeline = Pipeline(commands, args.out / "logs", staged=bool(getattr(args, "staged", False)),
                            quiet=True)
    except Exception as error:
        send({"event": "fatal", "message": f"pipeline init failed: {type(error).__name__}: {error}"})
        return 1

    send({
        "event": "ready",
        "pid": os.getpid(),
        "audio_device": args.audio_device,
        "ggml": os.environ.get("GGML_VK_VISIBLE_DEVICES"),
    })

    # Read requests from a private handle so a child process inheriting stdin cannot block it.
    requests = sys.stdin.buffer
    if os.name == "nt":
        try:
            requests = os.fdopen(os.dup(0), "rb")
            null = os.open(os.devnull, os.O_RDONLY)
            os.dup2(null, 0)
            os.close(null)
        except Exception:
            requests = sys.stdin.buffer

    sessions_root = args.out / "sessions"
    sessions_root.mkdir(parents=True, exist_ok=True)

    def run_generate(job, raw_options):
        options = dict(raw_options or {})
        # Evaluated streaming recipe (research/flash-quality/01-official-parameters.md
        # §7): the DiT renders 768-frame windows, 256-frame acoustic context and
        # redo=16 at every seam, so its context never leaves the trained window.
        # Whole-song rendering (streaming off) passes the whole track through one
        # DiT call and degraded on the 8-9 minute tracks.
        options.pop("fixed_window", None)
        options.setdefault("abc", False)
        options.setdefault("music", True)
        options.setdefault("streaming", True)
        options.setdefault("cfg_scale", 1.0)
        options.setdefault("concurrency", 1)
        try:
            validated = validate_options(options)
        except Exception as error:
            send({"event": "error", "job": job,
                  "message": f"invalid options: {type(error).__name__}: {error}"})
            return
        session = JobSession(sessions_root, validated, job)
        try:
            pipeline.run(session)
        except Exception as error:
            send({"event": "error", "job": job,
                  "message": f"pipeline error: {type(error).__name__}: {error}"})
            return
        if session.status != "complete":
            message = next(
                (str(e.get("message", "")) for e in reversed(session.events) if e.get("event") == "error"),
                f"generation {session.status}",
            )
            send({"event": "error", "job": job,
                  "message": message[:500], "status": session.status})
            return
        try:
            audio = committed_pcm(session.pcm)
            if not len(audio):
                raise ValueError("empty generated audio")
            wav_path = session.directory / "music.wav"
            gain = write_wav(audio, wav_path)
            samples = int(len(audio))
            duration = samples / float(SAMPLE_RATE)
            # Release the memmap before the parent can delete the session dir.
            try:
                mm = getattr(audio, "_mmap", None)
                if mm is not None:
                    mm.close()
            except Exception:
                pass
            try:
                del audio
            except Exception:
                pass
            state = session.state or {}
            send({
                "event": "done",
                "job": job,
                "session_id": session.id,
                "session_dir": str(session.directory),
                "wav": str(wav_path),
                "samples": samples,
                "duration_sec": round(duration, 3),
                "music_tokens": len(state.get("music_tokens") or []),
                "wav_gain": gain,
                # Concrete seed the pipeline resolved (it turns -1 into a random
                # 32-bit value in validate_options -> session.options["seed"]).
                "seed": (getattr(session, "options", None) or {}).get("seed"),
                "metadata": session.last_metadata or {},
            })
        except Exception as error:
            send({"event": "error", "job": job,
                  "message": f"write wav failed: {type(error).__name__}: {error}"})

    try:
        while True:
            line = requests.readline()
            if not line:
                break
            try:
                message = json.loads(line.decode("utf-8", "replace"))
            except Exception:
                send({"event": "protocol_error", "message": "invalid json"})
                continue
            op = message.get("op")
            if op == "shutdown":
                send({"event": "shutdown"})
                break
            if op == "health":
                send({"event": "health", "ok": True, "pid": os.getpid(),
                      "audio_device": args.audio_device,
                      "ggml": os.environ.get("GGML_VK_VISIBLE_DEVICES")})
                continue
            if op == "discard":
                path = message.get("path")
                try:
                    if path:
                        target = Path(path).resolve()
                        root = args.out.resolve()
                        if root in target.parents or target == root:
                            shutil.rmtree(target, ignore_errors=True)
                    send({"event": "discarded", "path": path})
                except Exception:
                    pass
                continue
            if op == "generate":
                run_generate(str(message.get("job") or ""), message.get("options") or {})
                continue
            send({"event": "protocol_error", "message": f"unknown op {op!r}"})
    finally:
        try:
            pipeline.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
