"""Bounded parallel work for crawl and evaluate (DEC-038). Threads only, no processes started here.

Builds run in their own threads, each with its own database connection. AI calls of all builds
share one pool per AI, so the number of CLI processes stays bounded however many builds run.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor


class AIPool:
    """One thread pool per AI adapter (`[parallel]` in config.toml); unknown adapters get one thread."""

    def __init__(self, limits: dict[str, int] | None = None):
        self._limits = limits or {}
        self._pools: dict[str, ThreadPoolExecutor] = {}
        self._lock = threading.Lock()

    def submit(self, adapter, fn, *args) -> Future:
        with self._lock:
            pool = self._pools.get(adapter.name)
            if pool is None:
                pool = self._pools[adapter.name] = ThreadPoolExecutor(
                    self._limits.get(adapter.name, 1), thread_name_prefix=f"ai-{adapter.name}")
        return pool.submit(fn, *args)

    def __enter__(self) -> "AIPool":
        return self

    def __exit__(self, *exc) -> None:
        for pool in self._pools.values():
            pool.shutdown(wait=True, cancel_futures=True)


class Claims:
    """Lines under review right now. Forks share most of their code: a line claimed by one build is
    not sent to the AI a second time by another build, which waits for the stored verdict instead.

    A build must release its own claims before it waits, so builds can never wait for each other.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._held: set[str] = set()

    def take(self, keys: set[str]) -> set[str]:
        """Claim every key nobody holds; returns the claimed ones."""
        with self._cond:
            mine = keys - self._held
            self._held |= mine
            return mine

    def release(self, keys: set[str]) -> None:
        with self._cond:
            self._held -= keys
            self._cond.notify_all()

    def wait(self, keys: set[str]) -> None:
        with self._cond:
            self._cond.wait_for(lambda: not (keys & self._held))
