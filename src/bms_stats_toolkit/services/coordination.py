"""Process-local coordination for all durable multi-store mutations."""

from __future__ import annotations

from contextlib import contextmanager
import threading
from typing import ContextManager, Iterator


class MutationGate:
    """One bounded, re-entrant service-wide mutation/snapshot boundary."""

    def __init__(self, *, timeout_seconds: int) -> None:
        if timeout_seconds <= 0:
            raise ValueError("write barrier timeout must be positive")
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()

    @contextmanager
    def _acquire(self) -> Iterator[None]:
        if not self._lock.acquire(timeout=self.timeout_seconds):
            raise TimeoutError("service write barrier timed out")
        try:
            yield
        finally:
            self._lock.release()

    def mutation(self) -> ContextManager[None]:
        return self._acquire()

    def snapshot(self) -> ContextManager[None]:
        return self._acquire()
