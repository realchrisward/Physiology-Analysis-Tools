"""Per-recording locks for the in-memory beat state.

FastAPI runs these sync endpoints in a threadpool, so detection, arrhythmia
runs, manual edits, review actions and persistence for the same recording
really do overlap. Every one of them that READS `beat_cache[path]`, works on
it, and WRITES a result back must hold `path_lock(path)` for that whole
read-modify-write; otherwise a slow writer (an arrhythmia run takes seconds)
overwrites an edit made while it computed, silently resurrecting a deleted
beat or dropping a review.

Rules that keep this deadlock-free:
- hold at most ONE path's lock at a time, and never call into code that takes
  a different path's lock while holding one;
- take the path lock BEFORE opening a SQLite connection / starting a write
  transaction, never while already holding one;
- read-only endpoints (the window routes) stay lock-free: they read a frame
  that is never mutated after it is published, only replaced.
"""

import threading
from contextlib import contextmanager

_registry: dict[str, threading.RLock] = {}
_registry_lock = threading.Lock()


def beat_epoch(state, path: str) -> int:
    """How many times the recording's beats were swapped for a saved review
    from outside the detector (a report replacing the review, a backup being
    restored). Beat detection reads it before it starts and refuses to store
    its result if it changed meanwhile: that result would replace the newly
    saved beats in memory while SQLite holds the others."""
    return getattr(state, "beat_epochs", {}).get(path, 0)


def bump_beat_epoch(state, path: str) -> None:
    """Call while holding `path_lock(path)`."""
    epochs = getattr(state, "beat_epochs", None)
    if epochs is None:
        epochs = state.beat_epochs = {}
    epochs[path] = epochs.get(path, 0) + 1


def path_lock(path: str) -> threading.RLock:
    """The re-entrant lock for `path`, created on first use.

    Locks are never removed from the registry (one small object per distinct
    path): dropping one while a thread still waits on it would let two
    threads hold different locks for the same recording.
    """
    with _registry_lock:
        lock = _registry.get(path)
        if lock is None:
            lock = _registry[path] = threading.RLock()
        return lock


@contextmanager
def all_path_locks():
    """Hold every recording's lock, for swapping the whole database (restoring
    a snapshot): no edit, review action or detection result is mid-way while
    it happens.

    The one place more than one path lock is held. Safe all the same: they are
    taken in one fixed order, and every other thread holds at most one and
    never waits for a second, so no thread can be waiting on this one while
    holding a lock it needs. Recordings that get their first lock meanwhile
    were never edited, so nothing of theirs is in flight."""
    with _registry_lock:
        locks = [lock for _, lock in sorted(_registry.items())]
    acquired = []
    try:
        for lock in locks:
            lock.acquire()
            acquired.append(lock)
        yield
    finally:
        for lock in reversed(acquired):
            lock.release()
