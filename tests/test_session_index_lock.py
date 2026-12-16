"""Session-index lock regression tests."""

import sys

from devflow.storage.session_index import session_index_lock


def test_session_index_lock_reuses_outer_lock_for_nested_calls(tmp_path, monkeypatch):
    """Re-entering the same index lock on one thread does not acquire flock twice."""
    calls = []

    if sys.platform == "win32":
        import msvcrt

        monkeypatch.setattr(
            msvcrt, "locking", lambda _fd, operation, _count: calls.append(operation)
        )
        acquire_operation = msvcrt.LK_LOCK
        release_operation = msvcrt.LK_UNLCK
    else:
        import fcntl

        monkeypatch.setattr(
            fcntl, "flock", lambda _fd, operation: calls.append(operation)
        )
        acquire_operation = fcntl.LOCK_EX
        release_operation = fcntl.LOCK_UN

    sessions_file = tmp_path / "sessions.json"
    with session_index_lock(sessions_file):
        assert calls == [acquire_operation]
        with session_index_lock(sessions_file):
            assert calls == [acquire_operation]
        assert calls == [acquire_operation]

    assert calls == [acquire_operation, release_operation]


def test_session_index_lock_releases_outer_lock_after_nested_error(
    tmp_path, monkeypatch
):
    """An exception from a nested scope leaves the lock reusable."""
    calls = []

    if sys.platform == "win32":
        import msvcrt

        monkeypatch.setattr(
            msvcrt, "locking", lambda _fd, operation, _count: calls.append(operation)
        )
        acquire_operation = msvcrt.LK_LOCK
        release_operation = msvcrt.LK_UNLCK
    else:
        import fcntl

        monkeypatch.setattr(
            fcntl, "flock", lambda _fd, operation: calls.append(operation)
        )
        acquire_operation = fcntl.LOCK_EX
        release_operation = fcntl.LOCK_UN

    sessions_file = tmp_path / "sessions.json"
    try:
        with session_index_lock(sessions_file), session_index_lock(sessions_file):
            raise RuntimeError("nested failure")
    except RuntimeError as error:
        assert str(error) == "nested failure"

    with session_index_lock(sessions_file):
        pass

    assert calls == [
        acquire_operation,
        release_operation,
        acquire_operation,
        release_operation,
    ]
