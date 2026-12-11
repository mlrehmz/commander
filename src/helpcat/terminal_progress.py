"""Show progress on stderr and keep piped output plain."""

from contextlib import contextmanager
import os
import shutil
import sys
from threading import Event, RLock, Thread
from time import monotonic

from .terminal_review import visible_text

_OUTPUT_LOCK = RLock()


class TerminalProgress:
    """Own one stderr progress display and its optional waiting thread.

    The waiting context stops and joins its thread when work ends."""

    def __init__(self):
        self.live = sys.stderr.isatty() and os.environ.get("TERM") != "dumb"
        self.color = self.live and "NO_COLOR" not in os.environ
        self.active = False

    def message(self, message, *, color=None):
        """Clear the live line and print safe text under the output lock."""
        message = visible_text(message)
        with _OUTPUT_LOCK:
            self.clear()
            if self.color and color:
                message = f"\x1b[{color}m{message}\x1b[0m"
            print(message, file=sys.stderr, flush=True)

    def draw(self, message, *, color="36"):
        """Replace the live progress line when stderr is a terminal."""
        if self.live:
            with _OUTPUT_LOCK:
                width = shutil.get_terminal_size().columns
                line = visible_text(message)[: max(width - 1, 0)]
                if self.color:
                    line = f"\x1b[{color}m{line}\x1b[0m"
                print(f"\r\x1b[K{line}", end="", file=sys.stderr, flush=True)
                self.active = True

    def clear(self):
        """Clear this display's active terminal line under the output lock."""
        with _OUTPUT_LOCK:
            if self.active:
                print("\r\x1b[K", end="", file=sys.stderr, flush=True)
                self.active = False

    def batch(self, stage, done, total, latest, workers):
        """Show capture progress without writing animation to piped logs."""
        percent = done * 100 // total
        message = f"{stage}  {percent:3}%  {done}/{total} pages"
        if done != total:
            message += f"  ·  {workers} workers"
        if done == total:
            color = "33" if latest.startswith("Skipped ") else "32"
            self.message(f"{message}  ·  {latest}", color=color)
        elif self.live:
            filled = percent // 10
            color = "33" if latest.startswith("Skipped ") else "36"
            self.draw(
                f"[{'#' * filled}{'.' * (10 - filled)}]  {message}  ·  {latest}",
                color=color,
            )
        elif done == 0:
            self.message(message)

    @contextmanager
    def waiting(self, message):
        """Show elapsed work time and stop the spinner on exit or failure."""
        if not self.live:
            self.message(message)
            yield
            return
        stop = Event()
        start = monotonic()
        self.draw(f"{message}  0s")

        def update():
            frames = "|/-\\"
            frame = 0
            while not stop.wait(0.2):
                self.draw(f"{frames[frame % len(frames)]}  {message}  {monotonic() - start:.0f}s")
                frame += 1

        thread = Thread(target=update, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            self.clear()


def progress(message, *, color="36"):
    """Write one safe progress message on stderr."""
    TerminalProgress().message(message, color=color)
