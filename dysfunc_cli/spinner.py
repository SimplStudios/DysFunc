"""Cute, zero-dependency threaded loading spinner for DysFunc terminal actions."""

from __future__ import annotations

import itertools
import sys
import threading
import time

from .ascii_art import Style


FRAMES_DOTS = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
FRAMES_ORBIT = ("◐", "◓", "◑", "◒")


class Spinner:
    """
    Context manager rendering a crisp loading wheel during reading, writing,
    scanning, hashing, and AI calls. Safe no-op in non-TTY pipes.
    """

    def __init__(self, message: str, style: Style | None = None, frames: tuple[str, ...] = FRAMES_DOTS, interval: float = 0.08) -> None:
        self.message = message
        self.style = style or Style()
        self.frames = frames
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = sys.stdout.isatty() and self.style.enabled

    def update(self, message: str) -> None:
        self.message = message

    def _run(self) -> None:
        cycle = itertools.cycle(self.frames)
        while not self._stop_event.is_set():
            frame = next(cycle)
            line = f"\r  {self.style.bright_cyan(frame)} {self.style.dim(self.message)}\033[K"
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except OSError:
                break
            self._stop_event.wait(self.interval)

    def __enter__(self) -> "Spinner":
        if self._active:
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._active:
            self._stop_event.set()
            if self._thread is not None:
                self._thread.join(timeout=0.5)
            try:
                sys.stdout.write("\r\033[K")
                sys.stdout.flush()
            except OSError:
                pass
