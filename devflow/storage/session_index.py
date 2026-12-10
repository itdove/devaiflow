"""Shared locking and atomic persistence helpers for the session index."""

import json
import os
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from devflow.config.models import SessionIndex
from devflow.exceptions import SessionIndexError

SESSION_INDEX_RECOVERY_HINT = (
    "Run 'daf maintenance rebuild-index' to recover sessions.json."
)


@contextmanager
def session_index_lock(sessions_file: Path) -> Iterator[None]:
    """Serialize session-index reads and writes across DAF processes.

    The lock lives beside, but separately from, ``sessions.json`` so atomic
    replacement of the index never invalidates a lock held by another process.
    """
    lock_file_path = sessions_file.with_name(f".{sessions_file.name}.lock")
    lock_file_path.parent.mkdir(parents=True, exist_ok=True)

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

        try:
            yield
        finally:
            if sys.platform != "win32":
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            else:
                import msvcrt

                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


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
