"""Virtual Computer background job runner & seamless POSIX PTY sudo password passthrough."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TextIO

try:
    import pty
    import select
    import termios
    import tty
except ImportError:  # Windows has no POSIX pty/termios
    pty = None  # type: ignore[assignment]
    select = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]


_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_PASSWORD_PROMPT_RE = re.compile(
    r"(\[sudo\][^\n:]*password[^\n:]*:|^\s*password(?:\s+for\s+[^\n:]+)?:|enter\s+passphrase[^\n:]*:)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def detect_password_prompt(text: str) -> bool:
    """Detect interactive sudo / SSH / passphrase prompts inside live PTY output."""
    tail = _ANSI_RE.sub("", text)[-240:]
    return bool(_PASSWORD_PROMPT_RE.search(tail))


def _default_terminal_password_prompt(prompt_label: str) -> str | None:
    """Read a password directly from the real terminal with echo OFF (AI never sees it)."""
    import getpass

    try:
        sys.stdout.write("\r\033[2K")
        sys.stdout.flush()
        return getpass.getpass(f"  🔐 {prompt_label} (direct to terminal — AI never sees this): ")
    except (EOFError, KeyboardInterrupt, OSError):
        return None


_MAX_STDOUT_BYTES = 512_000      # 512 KB rolling buffer while running (O(1) eviction)
_MAX_STDERR_BYTES = 256_000      # 256 KB rolling buffer while running
_COMPACT_STDOUT_BYTES = 128_000  # 128 KB retained tail once finished
_COMPACT_STDERR_BYTES = 64_000   # 64 KB retained tail once finished
_MAX_FINISHED_JOBS = 40          # Keep latest 40 finished jobs in /jobs history (never drops running jobs)


def shape_output(
    raw: str,
    *,
    strip_ansi: bool = True,
    grep_pat: str = "",
    head_lines: int | None = None,
    tail_lines: int | None = None,
    max_output_chars: int = 12000,
) -> tuple[str, int, bool]:
    txt = _ANSI_RE.sub("", raw) if strip_ansi else raw
    truncated = False
    total_lines = 0

    # Fast path: tail-only without grep/head uses a bounded deque instead of storing every line
    if not grep_pat and head_lines is None and tail_lines is not None:
        if tail_lines <= 0:
            total_lines = sum(1 for _ in txt.splitlines())
            return "", total_lines, total_lines > 0
        tail_buf: deque[str] = deque(maxlen=tail_lines)
        for ln in txt.splitlines():
            total_lines += 1
            tail_buf.append(ln)
        if total_lines > tail_lines:
            truncated = True
        joined = "\n".join(tail_buf)
    else:
        lines = txt.splitlines()
        total_lines = len(lines)
        if grep_pat:
            try:
                rx = re.compile(grep_pat, re.IGNORECASE)
                lines = [ln for ln in lines if rx.search(ln)]
            except re.error:
                gl = grep_pat.casefold()
                lines = [ln for ln in lines if gl in ln.casefold()]
        if head_lines is not None and head_lines >= 0:
            if len(lines) > head_lines:
                truncated = True
            lines = lines[:head_lines]
        if tail_lines is not None and tail_lines >= 0:
            if len(lines) > tail_lines:
                truncated = True
            lines = lines[-tail_lines:] if tail_lines > 0 else []
        joined = "\n".join(lines)

    if len(joined) > max_output_chars:
        joined = joined[:max_output_chars] + f"\n...[truncated to {max_output_chars} chars]"
        truncated = True
    return joined, total_lines, truncated


@dataclass
class VirtualJob:
    job_id: str
    command: str
    cwd: str
    started_at: float
    status: str = "running"  # "running" | "completed" | "failed" | "stopped"
    returncode: int | None = None
    finished_at: float | None = None
    pid: int | None = None
    used_pty: bool = False
    sudo_prompts_handled: int = 0
    saved_path: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _stdout_chunks: deque[str] = field(default_factory=deque, repr=False)
    _stderr_chunks: deque[str] = field(default_factory=deque, repr=False)
    _stdout_bytes: int = 0
    _stderr_bytes: int = 0
    _stdout_lines_seen: int = 0
    _stderr_lines_seen: int = 0
    _stdout_dropped: bool = False
    _stderr_dropped: bool = False
    _done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _proc: subprocess.Popen[Any] | None = field(default=None, repr=False)
    _master_fd: int | None = field(default=None, repr=False)
    _save_fh: TextIO | None = field(default=None, repr=False)
    _save_strip_ansi: bool = False
    _secrets_to_redact: list[str] = field(default_factory=list, repr=False)

    def _redact(self, chunk: str) -> str:
        for secret in self._secrets_to_redact:
            if secret and secret in chunk:
                chunk = chunk.replace(secret, "[REDACTED]")
        return chunk

    def _stream_save(self, chunk: str) -> None:
        fh = self._save_fh
        if fh is None:
            return
        try:
            fh.write(_ANSI_RE.sub("", chunk) if self._save_strip_ansi else chunk)
        except OSError:
            pass

    def _trim_deque(self, buf: deque[str], cur_bytes: int, limit: int) -> tuple[int, bool]:
        dropped = False
        while cur_bytes > limit and len(buf) > 1:
            removed = buf.popleft()
            cur_bytes -= len(removed)
            dropped = True
        return cur_bytes, dropped

    def append_stdout(self, chunk: str) -> None:
        if not chunk:
            return
        with self._lock:
            chunk = self._redact(chunk)
            self._stream_save(chunk)
            self._stdout_chunks.append(chunk)
            self._stdout_bytes += len(chunk)
            self._stdout_lines_seen += chunk.count("\n")
            if self._stdout_bytes > _MAX_STDOUT_BYTES:
                self._stdout_bytes, dropped = self._trim_deque(self._stdout_chunks, self._stdout_bytes, _MAX_STDOUT_BYTES)
                if dropped:
                    self._stdout_dropped = True

    def append_stderr(self, chunk: str) -> None:
        if not chunk:
            return
        with self._lock:
            chunk = self._redact(chunk)
            self._stream_save(chunk)
            self._stderr_chunks.append(chunk)
            self._stderr_bytes += len(chunk)
            self._stderr_lines_seen += chunk.count("\n")
            if self._stderr_bytes > _MAX_STDERR_BYTES:
                self._stderr_bytes, dropped = self._trim_deque(self._stderr_chunks, self._stderr_bytes, _MAX_STDERR_BYTES)
                if dropped:
                    self._stderr_dropped = True

    def _compact_after_finish(self) -> None:
        """Silently shrink finished job buffers & clear secret list without losing /jobs functionality."""
        with self._lock:
            if self._save_fh is not None:
                try:
                    self._save_fh.flush()
                    self._save_fh.close()
                except OSError:
                    pass
                self._save_fh = None
            self._secrets_to_redact.clear()
            if self._stdout_bytes > _COMPACT_STDOUT_BYTES:
                self._stdout_bytes, dropped = self._trim_deque(
                    self._stdout_chunks, self._stdout_bytes, _COMPACT_STDOUT_BYTES
                )
                if dropped:
                    self._stdout_dropped = True
            if self._stderr_bytes > _COMPACT_STDERR_BYTES:
                self._stderr_bytes, dropped = self._trim_deque(
                    self._stderr_chunks, self._stderr_bytes, _COMPACT_STDERR_BYTES
                )
                if dropped:
                    self._stderr_dropped = True
            self._proc = None

    def raw_stdout(self) -> str:
        with self._lock:
            return "".join(self._stdout_chunks)

    def raw_stderr(self) -> str:
        with self._lock:
            return "".join(self._stderr_chunks)

    def elapsed(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.monotonic()
        return round(max(0.0, end - self.started_at), 2)

    def snapshot(
        self,
        *,
        strip_ansi: bool = True,
        grep_pat: str = "",
        head_lines: int | None = None,
        tail_lines: int | None = None,
        max_output_chars: int = 12000,
    ) -> dict[str, Any]:
        out_txt, out_lines, out_trunc = shape_output(
            self.raw_stdout(),
            strip_ansi=strip_ansi,
            grep_pat=grep_pat,
            head_lines=head_lines,
            tail_lines=tail_lines,
            max_output_chars=max_output_chars,
        )
        err_txt, err_lines, err_trunc = shape_output(
            self.raw_stderr(),
            strip_ansi=strip_ansi,
            grep_pat=grep_pat,
            head_lines=head_lines,
            tail_lines=tail_lines,
            max_output_chars=max_output_chars,
        )
        ok = (self.status == "running") or (self.status == "completed" and self.returncode == 0)
        return {
            "ok": ok,
            "job_id": self.job_id,
            "status": self.status,
            "background": self.status == "running",
            "command": self.command,
            "cwd": self.cwd,
            "pid": self.pid,
            "returncode": self.returncode,
            "elapsed_sec": self.elapsed(),
            "used_pty": self.used_pty,
            "sudo_prompts_handled": self.sudo_prompts_handled,
            "stdout": out_txt,
            "stderr": err_txt,
            "total_stdout_lines": max(out_lines, self._stdout_lines_seen),
            "total_stderr_lines": max(err_lines, self._stderr_lines_seen),
            "stdout_truncated": out_trunc or self._stdout_dropped,
            "stderr_truncated": err_trunc or self._stderr_dropped,
            "saved_path": self.saved_path,
        }


class VirtualJobManager:
    """Global registry of background virtual-computer shell jobs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counter = 0
        self._jobs: dict[str, VirtualJob] = {}

    def _next_id(self) -> str:
        with self._lock:
            self._counter += 1
            return f"job-{self._counter}"

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        return [
            {
                "job_id": j.job_id,
                "status": j.status,
                "command": j.command,
                "cwd": j.cwd,
                "pid": j.pid,
                "returncode": j.returncode,
                "elapsed_sec": j.elapsed(),
                "sudo_prompts_handled": j.sudo_prompts_handled,
            }
            for j in jobs
        ]

    def active_jobs(self) -> list[dict[str, Any]]:
        """Return metadata for currently running background command processes."""
        with self._lock:
            jobs = [j for j in self._jobs.values() if j.status == "running"]
        return [
            {
                "job_id": j.job_id,
                "status": j.status,
                "command": j.command,
                "cwd": j.cwd,
                "pid": j.pid,
                "elapsed_sec": j.elapsed(),
            }
            for j in jobs
        ]

    def _prune_finished(self) -> None:
        """Silently keep only the latest _MAX_FINISHED_JOBS finished jobs in memory."""
        with self._lock:
            finished = [j for j in self._jobs.values() if j.status != "running"]
            if len(finished) <= _MAX_FINISHED_JOBS:
                return
            finished.sort(key=lambda j: j.finished_at or 0.0)
            for old in finished[: len(finished) - _MAX_FINISHED_JOBS]:
                self._jobs.pop(old.job_id, None)

    def get(self, job_id: str) -> VirtualJob | None:
        with self._lock:
            return self._jobs.get(job_id.strip())

    def stop(self, job_id: str, timeout: float = 3.0) -> dict[str, Any]:
        job = self.get(job_id)
        if not job:
            return {"ok": False, "error": f"No job found with id '{job_id}'."}
        proc = job._proc
        if proc is None or job.status != "running":
            return {"ok": True, "job_id": job.job_id, "status": job.status, "note": "Job already finished."}
        try:
            if os.name == "posix" and job.pid:
                try:
                    os.killpg(os.getpgid(job.pid), signal.SIGTERM)
                except OSError:
                    proc.terminate()
            else:
                proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix" and job.pid:
                    try:
                        os.killpg(os.getpgid(job.pid), signal.SIGKILL)
                    except OSError:
                        proc.kill()
                else:
                    proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        except OSError as exc:
            return {"ok": False, "error": f"Could not stop {job_id}: {exc}"}
        if job._master_fd is not None:
            try:
                os.close(job._master_fd)
            except OSError:
                pass
            job._master_fd = None
        with job._lock:
            job.status = "stopped"
            job.returncode = proc.returncode if proc.returncode is not None else -15
            job.finished_at = time.monotonic()
            job._done_event.set()
        job._compact_after_finish()
        self._prune_finished()
        return {
            "ok": True,
            "job_id": job.job_id,
            "status": "stopped",
            "returncode": job.returncode,
            "elapsed_sec": job.elapsed(),
        }

    def terminate_all(self, timeout: float = 2.0) -> list[dict[str, Any]]:
        """Stop all currently running background command processes cleanly."""
        running_ids = [j["job_id"] for j in self.active_jobs()]
        return [self.stop(jid, timeout=timeout) for jid in running_ids]

    def start_command(
        self,
        command: str,
        cwd: Path,
        env: dict[str, str],
        *,
        stdin_text: str | None = None,
        watch_timeout: float = 15.0,
        background: bool = False,
        strip_ansi: bool = True,
        grep_pat: str = "",
        head_lines: int | None = None,
        tail_lines: int | None = None,
        max_output_chars: int = 12000,
        merge_stderr: bool = False,
        save_to_file: Path | None = None,
        allow_interactive_sudo: bool = True,
        password_prompt_fn: Callable[[str], str | None] | None = None,
    ) -> dict[str, Any]:
        """
        Launch a command as a virtual computer job.
        - On POSIX with TTY (or injected password_prompt_fn), runs inside a real PTY so `sudo`
          prompts are answered silently by the user without interrupting or restarting the AI.
        - If the command finishes within `watch_timeout`, returns the final result immediately.
        - If it keeps running (downloads, builds, installs), returns status='running' + job_id
          instead of falsely timing out!
        """
        job_id = self._next_id()
        job = VirtualJob(job_id=job_id, command=command, cwd=str(cwd), started_at=time.monotonic())
        if save_to_file is not None:
            try:
                save_to_file.parent.mkdir(parents=True, exist_ok=True)
                job._save_fh = open(save_to_file, "w", encoding="utf-8", errors="replace")
                job._save_strip_ansi = strip_ansi
                job.saved_path = str(save_to_file)
            except OSError:
                job._save_fh = None
        with self._lock:
            self._jobs[job_id] = job

        use_pty = (
            allow_interactive_sudo
            and pty is not None
            and select is not None
            and stdin_text is None
            and (password_prompt_fn is not None or (sys.stdin.isatty() and sys.stdout.isatty()))
        )

        if use_pty:
            self._launch_pty(job, command, cwd, env, save_to_file, strip_ansi, password_prompt_fn)
        else:
            self._launch_pipe(job, command, cwd, env, stdin_text, merge_stderr, save_to_file, strip_ansi)

        wait_s = 0.25 if background else max(0.2, min(120.0, float(watch_timeout)))
        finished = job._done_event.wait(timeout=wait_s)

        if finished:
            snap = job.snapshot(
                strip_ansi=strip_ansi,
                grep_pat=grep_pat,
                head_lines=head_lines,
                tail_lines=tail_lines,
                max_output_chars=max_output_chars,
            )
            snap["timed_out"] = False
            snap["background"] = False
            snap["ok"] = (job.returncode == 0 and job.status == "completed")
            return snap

        # Still running — keep alive in background virtual computer instead of killing!
        snap = job.snapshot(
            strip_ansi=strip_ansi,
            grep_pat=grep_pat,
            head_lines=head_lines,
            tail_lines=tail_lines if tail_lines is not None else 25,
            max_output_chars=max_output_chars,
        )
        snap["ok"] = True
        snap["timed_out"] = False
        snap["background"] = True
        snap["status"] = "running"
        snap["note"] = (
            f"Still running in background as {job_id} (not timed out!). "
            f"Use check_command_job(job_id='{job_id}') or wait_for_command(job_id='{job_id}') "
            "to watch progress and continue once it finishes."
        )
        return snap

    def _finalize_save(self, job: VirtualJob, save_to_file: Path | None, strip_ansi: bool) -> None:
        # Output is streamed live to save_to_file when configured — just flush & close cleanly.
        if job._save_fh is not None:
            with job._lock:
                try:
                    job._save_fh.flush()
                    job._save_fh.close()
                except OSError:
                    pass
                job._save_fh = None
        elif save_to_file is not None and not job.saved_path:
            try:
                save_to_file.parent.mkdir(parents=True, exist_ok=True)
                content = job.raw_stdout()
                err = job.raw_stderr()
                if err:
                    content += f"\n--- STDERR ---\n{err}"
                if strip_ansi:
                    content = _ANSI_RE.sub("", content)
                save_to_file.write_text(content, encoding="utf-8")
                job.saved_path = str(save_to_file)
            except OSError:
                pass

    def _launch_pty(
        self,
        job: VirtualJob,
        command: str,
        cwd: Path,
        env: dict[str, str],
        save_to_file: Path | None,
        strip_ansi: bool,
        password_prompt_fn: Callable[[str], str | None] | None,
    ) -> None:
        assert pty is not None and select is not None
        master_fd, slave_fd = pty.openpty()
        job.used_pty = True
        job._master_fd = master_fd
        prompt_fn = password_prompt_fn or _default_terminal_password_prompt

        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(cwd),
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            start_new_session=True,
        )
        os.close(slave_fd)
        job._proc = proc
        job.pid = proc.pid

        def _reader() -> None:
            last_prompt_tail = ""
            try:
                while True:
                    try:
                        ready, _, _ = select.select([master_fd], [], [], 0.15)
                    except (OSError, ValueError):
                        break
                    if ready:
                        try:
                            data = os.read(master_fd, 4096)
                        except OSError:
                            break
                        if not data:
                            break
                        text = data.decode("utf-8", errors="replace")
                        job.append_stdout(text)
                        rolling = (last_prompt_tail + text)[-320:]
                        if detect_password_prompt(rolling) and rolling != last_prompt_tail:
                            prompt_label = _ANSI_RE.sub("", rolling).strip().splitlines()[-1].strip() or "sudo password"
                            pw = prompt_fn(prompt_label)
                            if pw is None:
                                # User cancelled password entry cleanly
                                try:
                                    os.write(master_fd, b"\x03")
                                except OSError:
                                    pass
                                last_prompt_tail = ""
                            else:
                                with job._lock:
                                    if pw:
                                        job._secrets_to_redact.append(pw)
                                    job.sudo_prompts_handled += 1
                                try:
                                    os.write(master_fd, (pw + "\n").encode("utf-8"))
                                except OSError:
                                    break
                                last_prompt_tail = ""
                        else:
                            last_prompt_tail = rolling
                    elif proc.poll() is not None:
                        # Drain any remaining bytes cleanly
                        try:
                            r2, _, _ = select.select([master_fd], [], [], 0.05)
                            if r2:
                                tail_data = os.read(master_fd, 4096)
                                if tail_data:
                                    job.append_stdout(tail_data.decode("utf-8", errors="replace"))
                                    continue
                        except (OSError, ValueError):
                            pass
                        break
            finally:
                if job._master_fd is not None:
                    try:
                        os.close(job._master_fd)
                    except OSError:
                        pass
                    job._master_fd = None
                rc = proc.wait()
                self._finalize_save(job, save_to_file, strip_ansi)
                with job._lock:
                    if job.status == "running":
                        job.status = "completed" if rc == 0 else "failed"
                    job.returncode = rc
                    job.finished_at = time.monotonic()
                    job._done_event.set()
                job._compact_after_finish()
                self._prune_finished()

        t = threading.Thread(target=_reader, name=f"dysfunc-{job.job_id}", daemon=True)
        t.start()

    def _launch_pipe(
        self,
        job: VirtualJob,
        command: str,
        cwd: Path,
        env: dict[str, str],
        stdin_text: str | None,
        merge_stderr: bool,
        save_to_file: Path | None,
        strip_ansi: bool,
    ) -> None:
        kwargs: dict[str, Any] = {
            "shell": True,
            "cwd": str(cwd),
            "env": env,
            "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT if merge_stderr else subprocess.PIPE,
            "text": True,
            "bufsize": 1,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(command, **kwargs)
        job._proc = proc
        job.pid = proc.pid

        if stdin_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except OSError:
                pass

        def _pump_out() -> None:
            if proc.stdout is None:
                return
            try:
                for line in proc.stdout:
                    job.append_stdout(line)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

        def _pump_err() -> None:
            if merge_stderr or proc.stderr is None:
                return
            try:
                for line in proc.stderr:
                    job.append_stderr(line)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    proc.stderr.close()
                except OSError:
                    pass

        def _supervisor() -> None:
            t_out = threading.Thread(target=_pump_out, daemon=True)
            t_err = threading.Thread(target=_pump_err, daemon=True)
            t_out.start()
            t_err.start()
            rc = proc.wait()
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._finalize_save(job, save_to_file, strip_ansi)
            with job._lock:
                if job.status == "running":
                    job.status = "completed" if rc == 0 else "failed"
                job.returncode = rc
                job.finished_at = time.monotonic()
                job._done_event.set()
            job._compact_after_finish()
            self._prune_finished()

        t = threading.Thread(target=_supervisor, name=f"dysfunc-{job.job_id}", daemon=True)
        t.start()


GLOBAL_JOB_MANAGER = VirtualJobManager()
