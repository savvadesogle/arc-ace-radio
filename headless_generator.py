#!/usr/bin/env python3
"""Client/manager for per-GPU headless ACE Flash workers (stdlib only).

Each pool (GPU) gets one long-lived `generator_worker.py` process running under
AceMusic's Python environment. The worker keeps the LM (cpp/GGUF) and the
PyTorch XPU DiT+decoder resident across songs; the radio server sends JSON
Lines jobs over stdin and reads progress/done/error events from stdout.

GPU pinning is done at process start, exactly like the device invariant:
    pool0 (A770 no monitor) : GGML_VK_VISIBLE_DEVICES=1 + --audio-device xpu:0
    pool1 (A770 monitor)    : GGML_VK_VISIBLE_DEVICES=0 + --audio-device xpu:1
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time


class GeneratorError(RuntimeError):
    """A headless generation failure. `transient` marks worker/pipe/start issues."""

    def __init__(self, message, transient=False):
        super().__init__(message)
        self.transient = bool(transient)


class GenerationCancelled(GeneratorError):
    """Generation was cancelled by the user (radio «Стоп»); never retried."""

    def __init__(self, message="generation cancelled"):
        super().__init__(message, transient=False)


def _tree_pids(root_pid):
    """root_pid и все его потомки (Windows: CreateToolhelp32Snapshot; иначе сам pid)."""
    try:
        root = int(root_pid)
    except Exception:
        return []
    if root <= 0:
        return []
    if os.name != "nt":
        return [root]
    try:
        import ctypes
        from ctypes import wintypes

        class _PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if not snapshot or int(snapshot) == -1:
            return [root]
        children = {}
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                ppid = int(entry.th32ParentProcessID)
                if pid and pid != ppid:
                    children.setdefault(ppid, []).append(pid)
                ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        out, stack, seen = [], [root], set()
        while stack:
            pid = stack.pop()
            if pid in seen:
                continue
            seen.add(pid)
            out.append(pid)
            stack.extend(children.get(pid, ()))
        return out or [root]
    except Exception:
        return [root]


def _suspend_pid(pid, suspend=True):
    """Заморозить (suspend=True) или разморозить один процесс. Не падает."""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
            if not handle:
                return False
            try:
                ntdll = ctypes.WinDLL("ntdll")
                fn = ntdll.NtSuspendProcess if suspend else ntdll.NtResumeProcess
                fn.argtypes = [wintypes.HANDLE]
                fn.restype = ctypes.c_ulong
                return int(fn(handle)) == 0
            finally:
                kernel32.CloseHandle(handle)
        import signal
        os.kill(pid, signal.SIGSTOP if suspend else signal.SIGCONT)
        return True
    except Exception:
        return False


def _kill_tree(proc_id):
    if not proc_id:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc_id), "/T", "/F"],
                timeout=20,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    try:
        os.kill(proc_id, 9)
    except Exception:
        pass


class PoolWorker:
    """One resident generator process bound to a single GPU."""

    def __init__(self, pool, python, worker_script, models, out_root, log_dir, log_fn=None):
        self.pool = dict(pool)
        self.pool_id = str(pool.get("id") or pool.get("port") or "pool")
        self.python = python
        self.worker_script = worker_script
        self.models = models
        self.out_root = os.path.join(out_root, self.pool_id)
        self.log_dir = log_dir
        self.log = log_fn or (lambda msg: print(msg, flush=True))
        self.lock = threading.RLock()
        self.proc = None
        self._log_fh = None
        self._queue = queue.Queue()
        self._reader = None
        self.ready_info = None
        self.last_error = None
        self._binding_checked = False
        self._generation = 0
        # Пауза/отмена активной генерации (radio «Пауза» / «Стоп»).
        self._ctl_lock = threading.Lock()
        self._suspended_pids = []
        self._pause_started = None
        self._paused_total = 0.0
        self._cancel_requested = False

    # ---------------------------------------------------------------- status
    def is_alive(self):
        return self.proc is not None and self.proc.poll() is None

    def status(self):
        if self.proc is None:
            return "stopped"
        if self.proc.poll() is not None:
            return "down"
        if not self.ready_info:
            return "starting"
        return "ready"

    def process(self):
        return self.proc

    def pid(self):
        return self.proc.pid if self.proc is not None else None

    # ---------------------------------------------------------------- start
    def _spawn_locked(self):
        os.makedirs(self.out_root, exist_ok=True)
        os.makedirs(self.log_dir, exist_ok=True)
        log_path = os.path.join(self.log_dir, f"generator-{self.pool_id}.log")
        try:
            self._log_fh = open(log_path, "ab")
        except Exception:
            self._log_fh = subprocess.DEVNULL
        env = dict(os.environ)
        env.update({
            "GGML_VK_VISIBLE_DEVICES": str(self.pool.get("ggml_visible", "1")),
            "ACEMUSIC_PYTHON": self.python,
            "OMP_WAIT_POLICY": "PASSIVE",
            "OMP_NUM_THREADS": "36",
            "MKL_NUM_THREADS": "36",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        })
        args = [
            self.python,
            self.worker_script,
            "--models", self.models,
            "--backend", "pytorch",
            "--lm-backend", "cpp",
            "--bits", "4",
            "--audio-device", str(self.pool.get("audio_device", "xpu:0")),
            "--out", self.out_root,
        ]
        self._generation += 1
        gen = self._generation
        self.ready_info = None
        self.last_error = None
        self._binding_checked = False
        self._queue = queue.Queue()
        self.proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log_fh,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        reader = threading.Thread(target=self._read_stdout, args=(self.proc, self._queue),
                                  name=f"gen-{self.pool_id}-{gen}", daemon=True)
        reader.start()
        self._reader = reader

    def _read_stdout(self, proc, q):
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    msg = {"event": "protocol_error", "raw": line[:300]}
                if isinstance(msg, dict):
                    q.put(msg)
        except Exception as error:
            q.put({"event": "protocol_error", "raw": f"{type(error).__name__}: {error}"})
        finally:
            code = proc.poll()
            if code is None:
                try:
                    code = proc.wait(timeout=1)
                except Exception:
                    pass
            q.put({"event": "__eof__", "code": code})

    def _send_locked(self, message):
        if not self.is_alive() or self.proc.stdin is None:
            raise GeneratorError("worker is not running", transient=True)
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except Exception as error:
            raise GeneratorError(f"worker pipe write failed: {type(error).__name__}: {error}", transient=True)

    def _kill_locked(self):
        proc, self.proc = self.proc, None
        self.ready_info = None
        if proc is not None:
            try:
                if proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps({"op": "shutdown"}) + "\n")
                        proc.stdin.flush()
                    except Exception:
                        pass
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        pass
            finally:
                if proc.poll() is None:
                    _kill_tree(proc.pid)
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                for stream in (proc.stdin, proc.stdout):
                    try:
                        if stream is not None:
                            stream.close()
                    except Exception:
                        pass
        if self._log_fh is not None and self._log_fh is not subprocess.DEVNULL:
            try:
                self._log_fh.close()
            except Exception:
                pass
        self._log_fh = None

    def log_tail(self, lines=15):
        path = os.path.join(self.log_dir, f"generator-{self.pool_id}.log")
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            return "\n".join(text.splitlines()[-lines:])
        except Exception:
            return ""

    def _start_locked(self, timeout=180):
        if self.is_alive() and self.ready_info:
            return self.ready_info
        if not self.is_alive():
            self._kill_locked()
            self._spawn_locked()
        deadline = time.time() + max(1, timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                tail = self.log_tail()
                self._kill_locked()
                raise GeneratorError(
                    f"worker start timeout after {timeout}s" + (f" | {tail}" if tail else ""),
                    transient=True,
                )
            try:
                msg = self._queue.get(timeout=min(1.0, max(0.05, remaining)))
            except queue.Empty:
                if not self.is_alive():
                    tail = self.log_tail()
                    self._kill_locked()
                    raise GeneratorError("worker exited during start" + (f" | {tail}" if tail else ""),
                                         transient=True)
                continue
            event = msg.get("event")
            if event == "ready":
                self.ready_info = msg
                self.log(
                    f"[gen] {self.pool_id} ready pid={msg.get('pid')} "
                    f"audio_device={msg.get('audio_device')} GGML={msg.get('ggml')}"
                )
                return msg
            if event in ("fatal", "protocol_error", "__eof__"):
                tail = self.log_tail()
                self._kill_locked()
                detail = msg.get("message") or msg.get("raw") or f"eof code={msg.get('code')}"
                raise GeneratorError(
                    f"worker start failed: {detail}" + (f" | {tail}" if tail else ""),
                    transient=True,
                )
            # ignore stray lines (health/discarded/progress from a previous op)

    def ensure_started(self, timeout=180):
        with self.lock:
            return self._start_locked(timeout=timeout)

    # ---------------------------------------------------------------- health
    def health(self):
        with self.lock:
            if not self.is_alive():
                return {"ok": False, "status": self.status()}
            try:
                self._send_locked({"op": "health"})
                deadline = time.time() + 5
                while time.time() < deadline:
                    try:
                        msg = self._queue.get(timeout=0.5)
                    except queue.Empty:
                        if not self.is_alive():
                            break
                        continue
                    if msg.get("event") == "health":
                        return {"ok": True, "status": "ready", "pid": msg.get("pid"),
                                "audio_device": msg.get("audio_device"), "ggml": msg.get("ggml")}
                    # keep stray messages out of the health reply; drop them
            except Exception:
                pass
            return {"ok": self.is_alive(), "status": self.status(), "pid": self.pid()}

    def stop(self):
        with self.lock:
            self._kill_locked()

    def discard(self, path):
        """Ask the worker to delete a finished session directory (fire-and-forget)."""
        with self.lock:
            if not path or not self.is_alive():
                return
            try:
                self._send_locked({"op": "discard", "path": path})
            except Exception:
                pass

    def _check_binding_locked(self):
        if self._binding_checked:
            return
        self._binding_checked = True
        logs = os.path.join(self.out_root, "logs")
        lm_line = audio_line = ""
        try:
            with open(os.path.join(logs, "lm.log"), "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "Vulkan devices" in line:
                        lm_line = line.strip()
                        break
        except Exception:
            pass
        try:
            with open(os.path.join(logs, "audio.log"), "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "audio worker on" in line or "worker on" in line:
                        audio_line = line.strip()
                        break
        except Exception:
            pass
        if lm_line and "Found 1 Vulkan devices" not in lm_line:
            self.log(f"[gen] WARNING {self.pool_id} LM may be split across GPUs: {lm_line}")
        elif lm_line:
            self.log(f"[gen] {self.pool_id} LM binding ok: {lm_line}")
        if audio_line:
            expected = str(self.pool.get("audio_device", ""))
            if expected and expected not in audio_line:
                self.log(f"[gen] WARNING {self.pool_id} audio device mismatch (expected {expected}): {audio_line}")
            else:
                self.log(f"[gen] {self.pool_id} audio binding ok: {audio_line}")

    # ------------------------------------------------------- pause / cancel
    def suspend(self):
        """Пауза активной генерации: заморозить дерево процессов воркера.

        Безопасно вызывать, пока generate() крутится в другом потоке: метод
        берёт только _ctl_lock. Пока пауза включена, дедлайн generate() не тикает.
        """
        with self._ctl_lock:
            proc = self.proc
            if proc is None or proc.poll() is not None:
                return False
            if self._pause_started is None:
                self._pause_started = time.time()
            pids = _tree_pids(proc.pid)
            for pid in pids:
                _suspend_pid(pid, True)
            self._suspended_pids = pids
            return True

    def resume(self):
        """Снять паузу: разморозить то же дерево процессов и вернуть дедлайн."""
        with self._ctl_lock:
            pids = self._suspended_pids or []
            self._suspended_pids = []
            for pid in reversed(pids):
                _suspend_pid(pid, False)
            if self._pause_started is not None:
                self._paused_total += max(0.0, time.time() - self._pause_started)
                self._pause_started = None
            return True

    def request_cancel(self):
        """Попросить generate() прервать текущий job (kill дерева воркера)."""
        with self._ctl_lock:
            self._cancel_requested = True
        return True

    def is_suspended(self):
        return self._pause_started is not None

    # ---------------------------------------------------------------- generate
    def generate(self, job_id, payload, progress_cb=None, timeout=1800, start_timeout=180):
        """Run one generation job on this GPU; returns the worker's `done` message."""
        with self.lock:
            self._cancel_requested = False
            self._start_locked(timeout=start_timeout)
            self._send_locked({"op": "generate", "job": str(job_id), "options": dict(payload or {})})
            started = time.time()
            paused_base = self._paused_total
            metadata = {}
            while True:
                if self._cancel_requested:
                    self._cancel_requested = False
                    if self._pause_started is not None:
                        self.resume()
                    tail = self.log_tail()
                    self._kill_locked()
                    raise GenerationCancelled(
                        "generation cancelled by user" + (f" | {tail}" if tail else ""))
                # Пауза не съедает дедлайн: время, проведённое замороженным, вычитаем.
                now = time.time()
                paused_ts = self._pause_started
                paused_now = (now - paused_ts) if paused_ts is not None else 0.0
                elapsed = (now - started) - (self._paused_total - paused_base) - paused_now
                remaining = max(1, timeout) - elapsed
                if remaining <= 0:
                    tail = self.log_tail()
                    self._kill_locked()
                    raise GeneratorError(
                        f"generation timeout after {int(timeout)}s" + (f" | {tail}" if tail else ""),
                        transient=True,
                    )
                try:
                    msg = self._queue.get(timeout=min(1.0, max(0.05, remaining)))
                except queue.Empty:
                    if not self.is_alive():
                        tail = self.log_tail()
                        self._kill_locked()
                        raise GeneratorError("worker exited during generation" + (f" | {tail}" if tail else ""),
                                             transient=True)
                    continue
                event = msg.get("event")
                msg_job = msg.get("job")
                if event in ("__eof__", "fatal"):
                    tail = self.log_tail()
                    self._kill_locked()
                    raise GeneratorError(
                        f"worker exited during generation: {msg.get('message') or msg.get('code')}"
                        + (f" | {tail}" if tail else ""),
                        transient=True,
                    )
                if event == "protocol_error":
                    continue
                if msg_job not in (None, str(job_id)):
                    continue
                if event == "generation_progress":
                    if progress_cb is not None:
                        try:
                            progress_cb(msg)
                        except Exception:
                            pass
                elif event == "metadata":
                    meta = msg.get("metadata")
                    if isinstance(meta, dict):
                        metadata = meta
                elif event == "log_error":
                    self.last_error = msg.get("message")
                elif event == "error":
                    raise GeneratorError(msg.get("message") or "generation failed", transient=False)
                elif event == "done":
                    result = dict(msg)
                    if not result.get("metadata") and metadata:
                        result["metadata"] = metadata
                    self._check_binding_locked()
                    return result
                # discarded / health / other stray lines are ignored


class GeneratorManager:
    """Manages one PoolWorker per pool (GPU)."""

    def __init__(self, base_dir, python, models, worker_script, out_root=None, log_dir=None, log_fn=None):
        self.base_dir = base_dir
        self.python = python
        self.models = models
        self.worker_script = worker_script
        self.out_root = out_root or os.path.join(base_dir, "gen-out")
        self.log_dir = log_dir or os.path.join(base_dir, "ops", "logs")
        self.log = log_fn or (lambda msg: print(msg, flush=True))
        self._lock = threading.Lock()
        self._workers = {}

    def worker(self, pool):
        pool_id = str(pool.get("id") or pool.get("port") or "pool")
        with self._lock:
            worker = self._workers.get(pool_id)
            if worker is None:
                worker = PoolWorker(
                    pool, self.python, self.worker_script, self.models,
                    self.out_root, self.log_dir, log_fn=self.log,
                )
                self._workers[pool_id] = worker
            else:
                # refresh GPU attributes if the pool dict changed
                worker.pool = dict(pool)
            return worker

    def is_alive(self, pool):
        try:
            return self.worker(pool).is_alive()
        except Exception:
            return False

    def status(self, pool):
        try:
            return self.worker(pool).status()
        except Exception:
            return "down"

    def process(self, pool):
        try:
            return self.worker(pool).process()
        except Exception:
            return None

    def ensure_started(self, pool, timeout=180):
        return self.worker(pool).ensure_started(timeout=timeout)

    def health(self, pool):
        return self.worker(pool).health()

    def generate(self, pool, job_id, payload, progress_cb=None, timeout=1800, start_timeout=180):
        return self.worker(pool).generate(
            job_id, payload, progress_cb=progress_cb, timeout=timeout, start_timeout=start_timeout
        )

    def discard(self, pool, path):
        try:
            self.worker(pool).discard(path)
        except Exception:
            pass

    def stop(self, pool):
        try:
            self.worker(pool).stop()
        except Exception:
            pass

    def suspend(self, pool):
        """Пауза активной генерации на пуле (заморозить процесс-воркер)."""
        try:
            return self.worker(pool).suspend()
        except Exception:
            return False

    def resume(self, pool):
        """Снять паузу на пуле (разморозить процесс-воркер)."""
        try:
            return self.worker(pool).resume()
        except Exception:
            return False

    def request_cancel(self, pool):
        """Попросить воркер пула прервать текущий job (kill процесса)."""
        try:
            return self.worker(pool).request_cancel()
        except Exception:
            return False

    def stop_all(self):
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            try:
                worker.stop()
            except Exception:
                pass


if __name__ == "__main__":
    # Small smoke helper: run a worker health check from the command line.
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--python", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--worker", required=True)
    ap.add_argument("--device", default="xpu:0")
    ap.add_argument("--ggml", default="1")
    ap.add_argument("--out", default=os.path.join(os.getcwd(), "gen-out-smoke"))
    args = ap.parse_args()
    mgr = GeneratorManager(os.path.dirname(os.path.abspath(args.worker)), args.python, args.models,
                           args.worker, out_root=args.out, log_dir=os.path.join(os.path.dirname(os.path.abspath(args.worker)), "ops", "logs"))
    pool = {"id": "pool-smoke", "port": 0, "audio_device": args.device, "ggml_visible": args.ggml}
    print(json.dumps(mgr.ensure_started(pool), ensure_ascii=False))
    print(json.dumps(mgr.health(pool), ensure_ascii=False))
    mgr.stop(pool)
