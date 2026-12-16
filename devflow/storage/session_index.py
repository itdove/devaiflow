"""Shared locking and atomic persistence helpers for the session index."""

import json
import os
import stat
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from devflow.config.models import SessionIndex
from devflow.exceptions import SessionIndexError

SESSION_INDEX_RECOVERY_HINT = (
    "Run 'daf maintenance rebuild-index' to recover sessions.json."
)
_SESSION_INDEX_LOCK_STATE = threading.local()
_SESSION_INDEX_PROCESS_LOCKS: dict[tuple[int, str], threading.RLock] = {}
_SESSION_INDEX_PROCESS_LOCKS_GUARD = threading.Lock()


def _process_lock(process_id: int, lock_key: str) -> threading.RLock:
    """Return the per-index lock that serializes threads in this process."""
    registry_key = (process_id, lock_key)
    with _SESSION_INDEX_PROCESS_LOCKS_GUARD:
        process_lock = _SESSION_INDEX_PROCESS_LOCKS.get(registry_key)
        if process_lock is None:
            process_lock = threading.RLock()
            _SESSION_INDEX_PROCESS_LOCKS[registry_key] = process_lock
        return process_lock


@contextmanager
def session_index_lock(sessions_file: Path) -> Iterator[None]:
    """Serialize session-index reads and writes across DAF processes.

    The lock lives beside, but separately from, ``sessions.json`` so atomic
    replacement of the index never invalidates a lock held by another process.
    Nested calls on the same thread reuse the outer OS lock rather than opening
    a second file description and deadlocking against themselves.
    """
    lock_file_path = sessions_file.with_name(f".{sessions_file.name}.lock")
    lock_file_path.parent.mkdir(parents=True, exist_ok=True)
    lock_key = str(lock_file_path.resolve())
    process_id = os.getpid()
    process_lock = _process_lock(process_id, lock_key)
    process_lock.acquire()

    active_locks = getattr(_SESSION_INDEX_LOCK_STATE, "active_locks", None)
    if active_locks is None:
        active_locks = {}
        _SESSION_INDEX_LOCK_STATE.active_locks = active_locks

    try:
        active_lock = active_locks.get(lock_key)
        if active_lock is not None and active_lock[0] == process_id:
            active_locks[lock_key] = (process_id, active_lock[1] + 1)
            try:
                yield
            finally:
                current_lock = active_locks.get(lock_key)
                if current_lock is not None and current_lock[0] == process_id:
                    if current_lock[1] <= 1:
                        active_locks.pop(lock_key, None)
                    else:
                        active_locks[lock_key] = (process_id, current_lock[1] - 1)
            return

        # A child process may inherit thread-local state across fork. Its lock
        # must still be acquired independently from the parent process.
        if active_lock is not None:
            active_locks.pop(lock_key, None)

        with open(lock_file_path, "a+") as lock_file:
            if sys.platform != "win32":
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            else:
                import msvcrt

                lock_file.seek(0, 2)
                if lock_file.tell() == 0:
                    lock_file.write(" ")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)

            active_locks[lock_key] = (process_id, 1)
            try:
                yield
            finally:
                try:
                    if sys.platform != "win32":
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                    else:
                        import msvcrt

                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                finally:
                    active_locks.pop(lock_key, None)
    finally:
        process_lock.release()


def load_session_index(sessions_file: Path) -> SessionIndex:
    """Load a session index, or return an empty index when it is absent."""
    if not sessions_file.exists():
        return SessionIndex()

    try:
        with open(sessions_file, "r", encoding="utf-8") as index_file:
            data = json.load(index_file)
        return SessionIndex(**data)
    except Exception as error:
        raise SessionIndexError(
            f"Failed to load sessions: {error}. {SESSION_INDEX_RECOVERY_HINT}"
        ) from error


def save_session_index(sessions_file: Path, index: SessionIndex) -> None:
    """Write a complete session index and atomically replace the target file."""
    atomic_write_json(sessions_file, index.model_dump())


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON to a same-directory temporary file and replace ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    original_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None

    try:
        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary_path = Path(temporary_name)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            json.dump(data, temporary_file, indent=2, default=str)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())

        if original_mode is not None:
            os.chmod(temporary_path, original_mode)
        os.replace(temporary_path, path)
        temporary_path = None
        _fsync_directory(path.parent)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass


def _fsync_directory(directory: Path) -> None:
    """Persist a directory entry after an atomic replacement where supported."""
    if sys.platform == "win32":
        return

    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        directory_fd = os.open(directory, flags)
    except OSError:
        return

    try:
        try:
            os.fsync(directory_fd)
        except OSError:
            # Some filesystems do not support directory fsync. The file itself
            # was already fsynced and atomically replaced.
            pass
    finally:
        os.close(directory_fd)
