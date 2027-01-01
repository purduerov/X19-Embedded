"""Interruptible waits for the short CAN command deadlines."""

from __future__ import annotations

import select
import sys
import threading
import time
from contextlib import closing, suppress


def _timer(identifier: int, seconds: float):
    # Darwin <sys/event.h>. Python exposes EVFILT_TIMER but omits these flags.
    # https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/event.h
    note_nseconds = 0x04
    note_critical = 0x20
    return select.kevent(
        identifier, filter=select.KQ_FILTER_TIMER, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
        fflags=note_nseconds | note_critical, data=max(1, int(seconds * 1e9)),
    )


class ControlStop(threading.Event):
    """One stop event per control worker, with a single waiting thread.

    macOS can coalesce a 50 ms timeout into a 200 ms wait. Use a one-shot
    timer with minimal coalescing there. A second timer wakes the same queue
    immediately on stop, including a stop just before the worker blocks.
    """

    def __init__(self):
        super().__init__()
        self._guard = threading.Lock()
        self._queue = None

    def set(self):
        with self._guard:
            super().set()
            if self._queue is not None:
                with suppress(OSError):
                    self._queue.control([_timer(2, 0)], 0, 0)

    def wait(self, timeout=None):
        if self.is_set():
            return True
        if sys.platform != "darwin" or timeout is None or not 0 < timeout <= 1:
            return super().wait(timeout)
        end = time.monotonic() + timeout
        try:
            with closing(select.kqueue()) as queue:
                with self._guard:
                    if self.is_set():
                        return True
                    self._queue = queue
                try:
                    remaining = max(0.0, end - time.monotonic())
                    queue.control([_timer(1, remaining)], 1, remaining)
                finally:
                    with self._guard:
                        self._queue = None
        except OSError:
            return super().wait(max(0.0, end - time.monotonic()))
        return self.is_set()


def command_sleep(seconds: float) -> None:
    if sys.platform == "darwin" and 0 < seconds <= 1:
        ControlStop().wait(seconds)
    else:
        time.sleep(seconds)
