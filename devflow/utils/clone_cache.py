"""Conservative retention for verified, reproducible DAF clone-cache entries.

Ownership, activity, process leases and eviction tombstones live in DAF state,
not in session/agent storage. A matching in-directory nonce prevents a replaced
or unrelated directory from becoming an eviction candidate. Locks are shared
with agent startup and explicit cleanup; process leases protect the interval
between allocation/reopen and the agent's lifetime lock.
"""

import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlparse

import psutil
from pydantic import BaseModel, Field, ValidationError

from devflow.cli.utils import console_print
from devflow.config.models import CloneRetentionConfig, Config
from devflow.utils.clone_lifecycle import (
    TemporaryDirectoryInUseError,
    assert_temp_directory_unused,
    clone_cache_record_path,
    get_temp_directory_root,
    temporary_directory_lock,
)

MARKER = ".daf-managed-clone"


class _Repository(BaseModel):
    remote_url: str | None = None
    branch: str | None = None
    local_files: dict[str, str] | None = None


class _Entry(BaseModel):
    version: Literal[1] = 1
    root: str
    base: str
    token: str
    repositories: dict[str, _Repository]
    last_used: float = Field(allow_inf_nan=False, ge=0)
    leases: dict[str, float] = Field(default_factory=dict)
    evicted_at: float | None = Field(default=None, allow_inf_nan=False, ge=0)
    restore_pending: bool = False


@dataclass(frozen=True)
class CloneCacheEntry:
    """A user-facing snapshot of one managed clone-cache root."""

    root: Path
    last_used: float | None
    size: int | None
    status: str
    reason: str
    repositories: tuple[str, ...] = ()
    reason_code: str = "ready"
    ignored_paths: tuple[str, ...] = ()
    ignored_fingerprint: str | None = None

    @property
    def eligible(self) -> bool:
        """Whether explicit cleanup may remove this entry."""
        return self.status == "eligible"


def _write(path: Path, text: str) -> None:
    """Atomically publish state without exposing partially written records."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _git(repo: Path, *args: str) -> str:
    """Run a bounded, non-interactive Git check; errors always protect the clone."""
    result = subprocess.run(
        [
            "git",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(repo),
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
    )
    return result.stdout if "-z" in args else result.stdout.strip()


def _local_files(repo: Path) -> dict[str, str]:
    """Fingerprint non-reproducible metadata established by the initial clone."""
    result = {}
    git_dir = repo / ".git"
    for item in (git_dir / "description", git_dir / "hooks", git_dir / "info"):
        paths = item.rglob("*") if item.is_dir() else [item]
        for path in paths:
            if path.is_symlink():
                raise OSError("Symlink in Git metadata")
            if path.is_file():
                result[str(path.relative_to(git_dir))] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
    return result


def _linked_worktree_common_dir(repo: Path) -> Path:
    """Validate a linked worktree whose shared repository survives root removal."""
    pointer = repo / ".git"
    if pointer.is_symlink() or not pointer.is_file():
        raise ValueError("worktree Git pointer is missing or symlinked")
    git_dir = Path(_git(repo, "rev-parse", "--absolute-git-dir"))
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    root = repo.parent
    if (
        git_dir == common
        or git_dir.parent != common / "worktrees"
        or git_dir != git_dir.resolve()
        or common != common.resolve()
        or common == root
        or root in common.parents
        or not common.is_dir()
    ):
        raise ValueError("Git pointer is not a linked worktree with an external source")
    if (git_dir / "gitdir").is_symlink() or Path(
        (git_dir / "gitdir").read_text().strip()
    ) != pointer:
        raise ValueError("worktree Git backpointer does not match its path")
    if (git_dir / "locked").exists():
        raise ValueError("Git worktree is locked; release its owner before cleanup")
    allowed = {
        "HEAD",
        "ORIG_HEAD",
        "FETCH_HEAD",
        "COMMIT_EDITMSG",
        "index",
        "logs",
        "gitdir",
        "commondir",
        "refs",
    }
    for path in git_dir.iterdir():
        if path.name not in allowed or path.is_symlink():
            raise ValueError(
                f"worktree has additional Git metadata or an operation in progress: {path.name}"
            )
    if any(
        path.is_file() or path.is_symlink() for path in (git_dir / "refs").rglob("*")
    ):
        raise ValueError("worktree has private Git refs")
    listing = _git(common, "worktree", "list", "--porcelain", "-z")
    if f"worktree {repo}\0" not in listing + "\0":
        raise ValueError("worktree is not registered with its external source")
    return common


def _worktree_branch_reason(
    repo: Path, advertised: dict[str, str]
) -> tuple[str, str] | None:
    try:
        ref = _git(repo, "symbolic-ref", "-q", "HEAD")
        oid = _git(repo, "rev-parse", "HEAD")
    except subprocess.SubprocessError:
        return "detached_worktree_head", "worktree HEAD is detached or unavailable"
    if not ref.startswith("refs/heads/"):
        return "detached_worktree_head", "worktree HEAD is detached"
    if advertised.get(ref) == oid:
        return None
    try:
        tracking = _git(
            repo,
            "show-ref",
            "--verify",
            "--hash",
            f"refs/remotes/origin/{ref.removeprefix('refs/heads/')}",
        )
    except subprocess.SubprocessError:
        return (
            "local_refs_not_reproducible",
            "worktree branch has no recoverable remote ref",
        )
    if advertised and ref not in advertised and tracking == oid:
        return None
    if ref in advertised:
        try:
            _git(repo, "merge-base", "--is-ancestor", oid, advertised[ref])
            return None
        except subprocess.SubprocessError:
            pass
    return (
        "local_refs_not_reproducible",
        "worktree branch is ahead of or diverged from origin",
    )


def _reproducible_worktree(
    repo: Path, baseline: _Repository, *, include_ignored: bool = False
) -> bool:
    """Check only data whose removal affects a linked worktree."""
    return (
        _reproducibility_reason(repo, baseline, include_ignored=include_ignored) is None
    )


def _reproducible(
    repo: Path, baseline: _Repository, *, include_ignored: bool = False
) -> bool:
    """Prove all work and Git objects can be recovered from the recorded origin.

    Remote-tracking refs alone are not proof: confirm current advertised refs.
    Offline/auth failures, ignored files, stashes, dangling/reflog-only objects,
    local tags/config/hooks, worktrees, submodules and unknown metadata pin entries.
    """
    git_dir = repo / ".git"
    if git_dir.is_symlink():
        return False
    if git_dir.is_file():
        return _reproducible_worktree(repo, baseline, include_ignored=include_ignored)
    if git_dir.is_symlink() or not git_dir.is_dir():
        return False
    allowed = {
        "HEAD",
        "config",
        "description",
        "hooks",
        "info",
        "objects",
        "refs",
        "logs",
        "index",
        "packed-refs",
        "FETCH_HEAD",
        "ORIG_HEAD",
        "COMMIT_EDITMSG",
    }
    if any(child.name not in allowed for child in git_dir.iterdir()):
        return False
    if any(path.is_symlink() for path in git_dir.rglob("*")):
        return False
    if (git_dir / "objects" / "info" / "alternates").exists():
        return False
    if (git_dir / "objects" / "info" / "http-alternates").exists():
        return False
    object_layout = re.compile(
        r"(?:[0-9a-f]{2}/[0-9a-f]{38}|pack/pack-[0-9a-f]{40}\.(?:pack|idx|rev|bitmap)"
        r"|info/(?:packs|commit-graph|commit-graphs/(?:commit-graph-chain|graph-[0-9a-f]{40}\.graph)))"
    )
    for path in (git_dir / "objects").rglob("*"):
        if path.is_file() and not object_layout.fullmatch(
            path.relative_to(git_dir / "objects").as_posix()
        ):
            return False  # Git fsck can ignore arbitrary non-object files here.
    if baseline.local_files is None or _local_files(repo) != baseline.local_files:
        return False
    # A custom init template may have installed local-only metadata on day one.
    # A clone-time fingerprint does not make active hooks or excludes reproducible.
    if any(
        path.is_file() and not path.name.endswith(".sample")
        for path in (git_dir / "hooks").rglob("*")
    ):
        return False
    exclude = git_dir / "info" / "exclude"
    if exclude.exists() and any(
        line.strip() and not line.lstrip().startswith("#")
        for line in exclude.read_text().splitlines()
    ):
        return False
    if any(
        path.is_file() and path.name != "exclude"
        for path in (git_dir / "info").rglob("*")
    ):
        return False
    description = git_dir / "description"
    if description.exists() and description.read_text().strip() != (
        "Unnamed repository; edit this file 'description' to name the repository."
    ):
        return False
    if _git(repo, "rev-parse", "--show-toplevel") != str(repo):
        return False
    if _git(
        repo,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        *(() if include_ignored else ("--ignored=matching",)),
    ):
        return False
    # Additional local configuration is not recreated by git clone.
    keys = _git(repo, "config", "--local", "--name-only", "--list").splitlines()
    if len(keys) != len(set(keys)):
        return False
    for key in keys:
        if key in {
            "core.repositoryformatversion",
            "core.filemode",
            "core.bare",
            "core.logallrefupdates",
            "core.ignorecase",
            "core.precomposeunicode",
            "remote.origin.url",
            "remote.origin.fetch",
        }:
            continue
        if (
            key.startswith("branch.")
            and key.endswith(".remote")
            and _git(repo, "config", "--get", key) == "origin"
        ):
            continue
        if (
            key.startswith("branch.")
            and key.endswith(".merge")
            and _git(repo, "config", "--get", key) == f"refs/heads/{key[7:-6]}"
        ):
            continue
        return False
    remote = _git(repo, "config", "--get", "remote.origin.url")
    if not remote or remote != baseline.remote_url:
        return False
    parsed = urlparse(remote)
    local_remote = None
    if parsed.scheme == "file" and parsed.netloc in {"", "localhost"}:
        local_remote = Path(unquote(parsed.path))
    elif Path(remote).is_absolute() or ":" not in remote:
        local_remote = Path(remote).expanduser()
    if local_remote is not None:
        resolved = (repo / local_remote).resolve()
        if resolved == repo.parent or repo.parent in resolved.parents:
            return False  # Two repositories in this removal root cannot back each other up.
    if (
        _git(repo, "config", "--get", "remote.origin.fetch")
        != "+refs/heads/*:refs/remotes/origin/*"
    ):
        return False
    advertised = {
        ref: oid
        for oid, ref in (
            line.split()
            for line in _git(repo, "ls-remote", "--refs", "origin").splitlines()
        )
    }
    remote_ids = set(advertised.values())
    recoverable = set()
    allowed_logs = {"HEAD"}
    for line in _git(
        repo, "for-each-ref", "--format=%(refname) %(objectname)"
    ).splitlines():
        ref, oid = line.split()
        allowed_logs.add(ref)
        tracked_branch = False
        if ref.startswith(("refs/heads/", "refs/tags/")):
            if advertised.get(ref) != oid:
                if not ref.startswith("refs/heads/"):
                    return False
                try:
                    _git(repo, "merge-base", "--is-ancestor", oid, advertised[ref])
                    tracked_branch = True
                except (KeyError, subprocess.SubprocessError):
                    return False
        elif not ref.startswith("refs/remotes/origin/"):
            return False
        if oid in remote_ids or tracked_branch:
            recoverable.add(oid)
    for path in (git_dir / "logs").rglob("*"):
        if (
            path.is_file()
            and path.relative_to(git_dir / "logs").as_posix() not in allowed_logs
        ):
            return False
    if not recoverable:
        return False
    if _git(
        repo,
        "rev-list",
        "--objects",
        "--branches",
        "--tags",
        "--reflog",
        "HEAD",
        "--not",
        *sorted(recoverable),
    ):
        return False
    # Includes unreachable loose objects not named by branches, tags or reflogs.
    return not _git(repo, "fsck", "--full", "--unreachable", "--no-progress")


def _reproducibility_reason(
    repo: Path, baseline: _Repository, *, include_ignored: bool = False
) -> tuple[str, str] | None:
    """Return a stable category and actionable message for a failed check."""
    git_dir = repo / ".git"
    if git_dir.is_symlink():
        return "repository_missing_or_incomplete", "Git metadata pointer is symlinked"
    if git_dir.is_file():
        try:
            _linked_worktree_common_dir(repo)
        except ValueError as error:
            return "worktree_verification_failed", str(error)
        if _git(repo, "rev-parse", "--show-toplevel") != str(repo):
            return (
                "repository_path_mismatch",
                "worktree path does not match its Git root",
            )
        status = _git(
            repo,
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            *(() if include_ignored else ("--ignored=matching",)),
        )
        if status:
            lines = status.splitlines()
            if any(line.startswith("!!") for line in lines):
                return "ignored_files_present", "ignored files are present"
            if any(line.startswith("??") for line in lines):
                return "untracked_files_present", "untracked files are present"
            return "dirty_worktree", "tracked working-tree changes are present"
        remote = _git(repo, "config", "--get", "remote.origin.url")
        if not remote or remote != baseline.remote_url:
            return (
                "remote_mismatch",
                "worktree remote does not match the recorded origin",
            )
        if (
            _git(repo, "config", "--get", "remote.origin.fetch")
            != "+refs/heads/*:refs/remotes/origin/*"
        ):
            return (
                "remote_fetch_configuration",
                "worktree origin fetch configuration has changed",
            )
        advertised = {
            ref: oid
            for oid, ref in (
                line.split()
                for line in _git(repo, "ls-remote", "--refs", "origin").splitlines()
            )
        }
        return _worktree_branch_reason(repo, advertised)
    if git_dir.is_symlink() or not git_dir.is_dir():
        return (
            "repository_missing_or_incomplete",
            "repository directory is missing or incomplete",
        )
    if baseline.local_files is None:
        return (
            "metadata_baseline_missing",
            "legacy repository metadata baseline is missing",
        )
    allowed = {
        "HEAD",
        "config",
        "description",
        "hooks",
        "info",
        "objects",
        "refs",
        "logs",
        "index",
        "packed-refs",
        "FETCH_HEAD",
        "ORIG_HEAD",
        "COMMIT_EDITMSG",
    }
    if any(child.name not in allowed for child in git_dir.iterdir()):
        return "git_metadata_changed", "unexpected Git metadata is present"
    if any(path.is_symlink() for path in git_dir.rglob("*")):
        return "git_metadata_changed", "symlinks are present in Git metadata"
    if (git_dir / "objects" / "info" / "alternates").exists():
        return "local_git_metadata", "Git alternates point to local-only objects"
    if (git_dir / "objects" / "info" / "http-alternates").exists():
        return "local_git_metadata", "Git HTTP alternates point to external objects"
    object_layout = re.compile(
        r"(?:[0-9a-f]{2}/[0-9a-f]{38}|pack/pack-[0-9a-f]{40}\.(?:pack|idx|rev|bitmap)"
        r"|info/(?:packs|commit-graph|commit-graphs/(?:commit-graph-chain|graph-[0-9a-f]{40}\.graph)))"
    )
    if any(
        path.is_file()
        and not object_layout.fullmatch(
            path.relative_to(git_dir / "objects").as_posix()
        )
        for path in (git_dir / "objects").rglob("*")
    ):
        return "git_metadata_changed", "unexpected Git object data is present"
    if any(
        path.is_file() and not path.name.endswith(".sample")
        for path in (git_dir / "hooks").rglob("*")
    ):
        return "local_git_metadata", "active local Git hooks are present"
    exclude = git_dir / "info" / "exclude"
    if exclude.exists() and any(
        line.strip() and not line.lstrip().startswith("#")
        for line in exclude.read_text().splitlines()
    ):
        return "local_git_metadata", "local Git excludes are present"
    if any(
        path.is_file() and path.name != "exclude"
        for path in (git_dir / "info").rglob("*")
    ):
        return "local_git_metadata", "additional Git info metadata is present"
    description = git_dir / "description"
    if description.exists() and description.read_text().strip() != (
        "Unnamed repository; edit this file 'description' to name the repository."
    ):
        return "local_git_metadata", "the Git repository description has changed"
    if _git(repo, "rev-parse", "--show-toplevel") != str(repo):
        return (
            "repository_path_mismatch",
            "repository path does not match its clone path",
        )
    status = _git(
        repo,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        *(() if include_ignored else ("--ignored=matching",)),
    )
    if status:
        lines = status.splitlines()
        if any(line.startswith("!!") for line in lines):
            return "ignored_files_present", "ignored files are present"
        if any(line.startswith("??") for line in lines):
            return "untracked_files_present", "untracked files are present"
        return "dirty_worktree", "tracked working-tree changes are present"
    if baseline.local_files is not None and _local_files(repo) != baseline.local_files:
        return "local_git_metadata", "local Git metadata has changed"
    keys = _git(repo, "config", "--local", "--name-only", "--list").splitlines()
    allowed_keys = {
        "core.repositoryformatversion",
        "core.filemode",
        "core.bare",
        "core.logallrefupdates",
        "core.ignorecase",
        "core.precomposeunicode",
        "remote.origin.url",
        "remote.origin.fetch",
    }
    if len(keys) != len(set(keys)) or any(
        key not in allowed_keys
        and not (key.startswith("branch.") and key.endswith((".remote", ".merge")))
        for key in keys
    ):
        return (
            "local_git_configuration",
            "additional local Git configuration is present",
        )
    remote = _git(repo, "config", "--get", "remote.origin.url")
    if not remote or remote != baseline.remote_url:
        return "remote_mismatch", "repository remote does not match the recorded origin"
    if (
        _git(repo, "config", "--get", "remote.origin.fetch")
        != "+refs/heads/*:refs/remotes/origin/*"
    ):
        return "remote_fetch_configuration", "origin fetch configuration has changed"
    try:
        advertised = {
            ref: oid
            for oid, ref in (
                line.split()
                for line in _git(repo, "ls-remote", "--refs", "origin").splitlines()
            )
        }
    except subprocess.SubprocessError:
        return "remote_unavailable", "the recorded origin could not be checked"
    remote_ids = set(advertised.values())
    recoverable = set()
    allowed_logs = {"HEAD"}
    for line in _git(
        repo, "for-each-ref", "--format=%(refname) %(objectname)"
    ).splitlines():
        ref, oid = line.split()
        allowed_logs.add(ref)
        tracked_branch = False
        if ref.startswith(("refs/heads/", "refs/tags/")):
            if advertised.get(ref) != oid:
                if not ref.startswith("refs/heads/"):
                    return (
                        "local_refs_not_reproducible",
                        "local tags differ from origin",
                    )
                if ref not in advertised:
                    return (
                        "remote_branch_missing",
                        "local branch is missing from origin",
                    )
                try:
                    _git(repo, "merge-base", "--is-ancestor", oid, advertised[ref])
                    tracked_branch = True
                except (KeyError, subprocess.SubprocessError):
                    return (
                        "local_refs_not_reproducible",
                        "local branch ancestry to the current origin could not be verified",
                    )
        elif not ref.startswith("refs/remotes/origin/"):
            return (
                "local_refs_not_reproducible",
                "local Git refs are not recoverable from origin",
            )
        if oid in remote_ids or tracked_branch:
            recoverable.add(oid)
    if any(
        path.is_file()
        and path.relative_to(git_dir / "logs").as_posix() not in allowed_logs
        for path in (git_dir / "logs").rglob("*")
    ):
        return "local_refs_not_reproducible", "local reflog data is not reproducible"
    if not recoverable:
        return (
            "remote_unavailable_or_empty",
            "origin has no recoverable repository refs",
        )
    if _git(
        repo,
        "rev-list",
        "--objects",
        "--branches",
        "--tags",
        "--reflog",
        "HEAD",
        "--not",
        *sorted(recoverable),
    ):
        return "local_git_objects", "local-only Git objects are present"
    if _git(repo, "fsck", "--full", "--unreachable", "--no-progress"):
        return "local_git_objects", "unreachable Git objects are present"
    if not _reproducible(repo, baseline, include_ignored=include_ignored):
        return (
            "unreproducible_repository_data",
            "local or unreproducible repository data is present",
        )
    return None


def _ignored_snapshot(
    root: Path, repositories: tuple[str, ...]
) -> tuple[tuple[str, ...], str]:
    """Fingerprint ignored files without reading their contents or following links."""
    paths = []
    digest = hashlib.sha256()
    for name in repositories:
        repo = root / name
        for value in _git(
            repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"
        ).split("\0"):
            if not value:
                continue
            relative = Path(value)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Invalid ignored file path")
            path = repo / relative
            if any(
                parent.is_symlink()
                for parent in path.parents
                if parent != root and root in parent.parents
            ):
                raise ValueError("Symlink in ignored file parent")
            label = f"{name}/{value}"
            paths.append(label)
            contents = [path]
            if path.is_dir() and not path.is_symlink():
                contents.extend(sorted(path.rglob("*")))
            for item in contents:
                stat = item.lstat()
                digest.update(
                    repr(
                        (
                            str(item.relative_to(root)),
                            stat.st_mode,
                            stat.st_size,
                            stat.st_mtime_ns,
                            stat.st_ctime_ns,
                            stat.st_ino,
                        )
                    ).encode()
                )
    return tuple(paths), digest.hexdigest()


def _size(path: Path) -> int:
    """Count apparent bytes, including .git, without following any symlinks."""
    size = path.lstat().st_size
    if path.is_symlink() or not path.is_dir():
        return size
    with os.scandir(path) as children:
        return size + sum(_size(Path(child.path)) for child in children)


def _live_leases(entry: _Entry) -> dict[str, float]:
    """Discard stale/reused PIDs while conservatively retaining uninspectable leases."""
    live = {}
    for pid, started in entry.leases.items():
        try:
            process = psutil.Process(int(pid))
            if process.is_running() and process.create_time() == started:
                live[pid] = started
        except (psutil.NoSuchProcess, psutil.ZombieProcess, ValueError):
            continue
        except psutil.AccessDenied:
            live[pid] = started
    return live


class CloneCache:
    """Apply one policy to allocation, reopen, recovery and post-clone accounting."""

    def __init__(self, config: Config | None = None) -> None:
        from devflow.utils.temp_directory import get_clone_base_dir

        self.base = get_clone_base_dir(config).resolve()
        policy = getattr(config, "clone_retention", None)
        self.policy = (
            policy
            if isinstance(policy, CloneRetentionConfig)
            else CloneRetentionConfig()
        )

    def _root(self, path: Path) -> Path | None:
        # Do not resolve a symlinked entry into another (potentially managed) entry.
        path = Path(os.path.abspath(path.expanduser()))
        root = (
            path.parent
            if path.parent.parent == self.base
            and path.parent.name.startswith("daf-session-")
            else path
        )
        if root.parent != self.base or not root.name.startswith(
            ("daf-session-", "daf-investigation-")
        ):
            return None
        if root.is_symlink() or path.is_symlink():
            return None
        return root

    def _read(self, root: Path, *, other_base: bool = False) -> _Entry | None:
        try:
            state_path = clone_cache_record_path(root)
            if state_path.is_symlink():
                return None
            entry = _Entry.model_validate_json(state_path.read_text())
            if entry.root != str(root) or entry.base != str(root.parent):
                return None
            if not other_base and entry.base != str(self.base):
                return None
            if any(
                name in {"", ".", ".."} or Path(name).name != name
                for name in entry.repositories
            ):
                return None
            if not math.isfinite(entry.last_used):
                return None
            if any(
                not pid.isdigit() or int(pid) <= 0 or not math.isfinite(started)
                for pid, started in entry.leases.items()
            ):
                return None
            return entry
        except (OSError, ValueError, ValidationError):
            return None

    def _recorded_root(self, path: Path) -> Path | None:
        """Keep recovery/activity working if clone_dir was changed after allocation."""
        root = path.parent if path.parent.name.startswith("daf-session-") else path
        if (
            not root.name.startswith(("daf-session-", "daf-investigation-"))
            or root.is_symlink()
            or path.is_symlink()
            or root != root.resolve()
        ):
            return None
        return root if self._read(root, other_base=True) else None

    def lock_path(self, path: Path) -> str:
        """Resolve the same enclosing lock before initial registration and after eviction."""
        path = Path(os.path.abspath(path.expanduser()))
        return str(
            self._root(path)
            or self._recorded_root(path)
            or get_temp_directory_root(str(path))
        )

    def use(
        self,
        path: Path,
        *,
        created: bool = False,
        remote_url: str | None = None,
        locked: bool = False,
    ) -> None:
        """Refresh actual activity and lease an entry through this CLI process's lifetime.

        Legacy session clones may be registered on reopen, but without an initial
        metadata baseline they remain protected from automatic eviction.
        ``locked`` is for callers already holding the matching lifecycle lock.
        """
        path = Path(os.path.abspath(path.expanduser()))
        root = self._root(path) or self._recorded_root(path)
        if root is None or not root.is_dir():
            return
        with nullcontext() if locked else temporary_directory_lock(str(root)):
            entry = self._read(root, other_base=True)
            marker = root / MARKER
            if entry is None:
                if marker.exists():
                    return  # Lost/corrupt ownership state: never adopt a replacement.
                entry = _Entry(
                    root=str(root),
                    base=str(self.base),
                    token=uuid.uuid4().hex,
                    repositories={},
                    last_used=time.time(),
                )
                _write(marker, entry.token)
            elif (
                not marker.exists()
                and (entry.evicted_at is not None or entry.restore_pending)
                and created
            ):
                _write(marker, entry.token)
            elif (
                not marker.is_file()
                or marker.is_symlink()
                or marker.read_text() != entry.token
            ):
                return
            if path != root:
                previous = entry.repositories.get(
                    path.name, _Repository(remote_url=remote_url)
                )
                if not (path / ".git").is_symlink() and (path / ".git").exists():
                    try:
                        previous.remote_url = _git(
                            path, "config", "--get", "remote.origin.url"
                        )
                        previous.branch = None
                        previous.branch = _git(path, "symbolic-ref", "--short", "HEAD")
                        if created and (path / ".git").is_dir():
                            previous.local_files = _local_files(path)
                    except (OSError, subprocess.SubprocessError):
                        pass  # Unknown Git state cannot become an eviction candidate.
                entry.repositories[path.name] = previous
            entry.leases = _live_leases(entry)
            entry.leases[str(os.getpid())] = psutil.Process().create_time()
            entry.last_used = time.time()
            entry.evicted_at = None
            entry.restore_pending = False
            _write(clone_cache_record_path(root), entry.model_dump_json())

    def begin_restore(self, path: Path, remote_url: str, branch: str | None) -> None:
        """Record an incomplete attempt under the caller's lifecycle lock, before Git runs."""
        root = self._root(path) or self._recorded_root(path)
        if root is None:
            return
        entry = self._read(root, other_base=True) or _Entry(
            root=str(root),
            base=str(root.parent),
            token=uuid.uuid4().hex,
            repositories={},
            last_used=time.time(),
        )
        repo = entry.repositories.setdefault(path.name, _Repository())
        repo.remote_url = remote_url
        repo.branch = branch
        entry.restore_pending = True
        entry.leases = _live_leases(entry)
        entry.leases[str(os.getpid())] = psutil.Process().create_time()
        _write(clone_cache_record_path(root), entry.model_dump_json())

    def pending_recovery(self, path: Path) -> bool:
        """Detect a partial clone/failed checkout instead of launching its default branch."""
        root = self._root(path) or self._recorded_root(path)
        entry = self._read(root, other_base=True) if root else None
        return bool(entry and entry.restore_pending)

    def recovery(self, path: Path) -> tuple[str | None, str | None, bool]:
        """Return saved origin, branch and known-retention cause without altering identity."""
        path = Path(os.path.abspath(path.expanduser()))
        root = self._root(path) or self._recorded_root(path)
        entry = self._read(root, other_base=True) if root else None
        if not entry:
            return None, None, False
        repo = entry.repositories.get(path.name, _Repository())
        return repo.remote_url, repo.branch, entry.evicted_at is not None

    def inspect(self, *, include_ignored: bool = False) -> list[CloneCacheEntry]:
        """List managed and unmanaged roots with conservative protection reasons.

        Inspection never changes cache state. A root is eligible only when the
        same checks used by automatic eviction prove that it can be recreated.
        """
        if not self.base.is_dir():
            return []
        entries: list[CloneCacheEntry] = []
        for root in sorted(self.base.iterdir(), key=lambda item: item.name):
            size: int | None
            try:
                size = _size(root)
            except OSError:
                size = None
            if self._root(root) != root or not root.is_dir():
                entries.append(
                    CloneCacheEntry(
                        root,
                        None,
                        size,
                        "protected",
                        "outside managed clone layout",
                        reason_code="outside_managed_layout",
                    )
                )
                continue
            entry = self._read(root)
            if entry is None:
                entries.append(
                    CloneCacheEntry(
                        root,
                        None,
                        size,
                        "protected",
                        "unknown or corrupt ownership record",
                        reason_code="ownership_record_invalid",
                    )
                )
                continue
            repositories = tuple(sorted(entry.repositories))
            reason = self._protection_reason(root, entry)
            ignored_paths: tuple[str, ...] = ()
            ignored_fingerprint = None
            if include_ignored and reason == "ignored files are present":
                try:
                    remaining = self._protection_reason(
                        root, entry, include_ignored=True
                    )
                    if remaining is None:
                        ignored_paths, ignored_fingerprint = _ignored_snapshot(
                            root, repositories
                        )
                    else:
                        reason = remaining
                except (OSError, subprocess.SubprocessError, ValueError):
                    reason = "contents could not be safely verified"
            entries.append(
                CloneCacheEntry(
                    root,
                    entry.last_used,
                    size,
                    (
                        "review_required"
                        if ignored_paths
                        else "eligible" if reason is None else "protected"
                    ),
                    "ready for explicit removal" if reason is None else reason,
                    repositories,
                    (
                        "ignored_files_present"
                        if ignored_paths
                        else self._protection_reason_code(
                            root, entry, reason, include_ignored=include_ignored
                        )
                    ),
                    ignored_paths,
                    ignored_fingerprint,
                )
            )
        return sorted(
            entries,
            key=lambda item: (
                item.last_used is None,
                item.last_used or 0,
                str(item.root),
            ),
        )

    def _protection_reason(
        self, root: Path, entry: _Entry, *, include_ignored: bool = False
    ) -> str | None:
        """Return the first conservative reason a root cannot be removed."""
        if entry.restore_pending:
            return "recovery is incomplete"
        if _live_leases(entry):
            return "an active lease is present"
        marker = root / MARKER
        try:
            if (
                self._root(root) != root
                or marker.is_symlink()
                or marker.read_text() != entry.token
            ):
                return "ownership marker is missing or changed"
            actual = {child.name for child in root.iterdir()}
            expected = {MARKER, *entry.repositories}
            assert_temp_directory_unused(str(root))
            missing = expected - actual
            if missing:
                if actual == {MARKER}:
                    return None
                return "repository directory is missing or incomplete"
            if actual - expected:
                return "unexpected files are present"
            for name, repository in entry.repositories.items():
                project = root / name
                if project.is_symlink():
                    return "repository directory is missing or incomplete"
                detail = _reproducibility_reason(
                    project, repository, include_ignored=include_ignored
                )
                if detail is not None:
                    return detail[1]
        except TemporaryDirectoryInUseError as error:
            return str(error)
        except (OSError, subprocess.SubprocessError, ValueError):
            return "contents could not be safely verified"
        return None

    def _protection_reason_code(
        self,
        root: Path,
        entry: _Entry,
        reason: str | None,
        *,
        include_ignored: bool = False,
    ) -> str:
        """Return a stable diagnostic category matching the displayed reason."""
        if reason is None:
            return "ready"
        direct = {
            "recovery is incomplete": "recovery_incomplete",
            "an active lease is present": "active_lease",
            "ownership marker is missing or changed": "ownership_marker_changed",
            "repository directory is missing or incomplete": "repository_missing_or_incomplete",
            "unexpected files are present": "unexpected_files",
            "contents could not be safely verified": "verification_failed",
        }
        if reason in direct:
            return direct[reason]
        if reason.startswith("Temporary directory "):
            return "directory_in_use"
        try:
            for name, repository in entry.repositories.items():
                detail = _reproducibility_reason(
                    root / name, repository, include_ignored=include_ignored
                )
                if detail is not None and detail[1] == reason:
                    return detail[0]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return "verification_failed"

    def remove(
        self, root: Path, *, approved_ignored: CloneCacheEntry | None = None
    ) -> tuple[bool, str | None]:
        """Remove one explicitly selected root using eviction safeguards."""
        root = Path(os.path.abspath(root.expanduser()))
        if self._root(root) != root:
            return False, "path is outside managed clone storage"
        if approved_ignored is not None and (
            approved_ignored.root != root
            or approved_ignored.status != "review_required"
            or not approved_ignored.ignored_paths
            or approved_ignored.ignored_fingerprint is None
        ):
            return False, "ignored-data approval does not match the selected entry"
        try:
            if self._evict(
                root,
                now=time.time(),
                size_pressure=True,
                approved_ignored=approved_ignored,
            ):
                return True, None
        except (
            OSError,
            subprocess.SubprocessError,
            TemporaryDirectoryInUseError,
            ValueError,
        ) as error:
            return False, str(error)
        inspected = next((item for item in self.inspect() if item.root == root), None)
        return False, (
            inspected.reason
            if inspected
            else "entry disappeared or could not be verified"
        )

    def _evict(
        self,
        root: Path,
        *,
        now: float,
        size_pressure: bool,
        approved_ignored: CloneCacheEntry | None = None,
    ) -> bool:
        with temporary_directory_lock(str(root)):
            entry = self._read(root)
            if entry is None or entry.restore_pending or _live_leases(entry):
                return False
            expired = (
                self.policy.max_idle_days
                and now - entry.last_used >= self.policy.max_idle_days * 86400
            )
            if not expired and not size_pressure:
                return False  # Activity may have refreshed since candidate discovery.
            marker = root / MARKER
            if (
                self._root(root) != root
                or marker.is_symlink()
                or marker.read_text() != entry.token
            ):
                return False
            expected = {MARKER, *entry.repositories}
            actual = {child.name for child in root.iterdir()}
            if actual != expected and actual != {MARKER}:
                return False
            assert_temp_directory_unused(str(root))
            worktrees = []
            for name, repo in entry.repositories.items():
                project = root / name
                if actual == {MARKER}:
                    break
                if project.is_symlink() or not _reproducible(
                    project, repo, include_ignored=approved_ignored is not None
                ):
                    return False
                repo.branch = _git(project, "symbolic-ref", "--short", "HEAD")
                if (project / ".git").is_file():
                    worktrees.append((project, _linked_worktree_common_dir(project)))
            if approved_ignored is not None:
                snapshot = _ignored_snapshot(root, tuple(sorted(entry.repositories)))
                if snapshot != (
                    approved_ignored.ignored_paths,
                    approved_ignored.ignored_fingerprint,
                ):
                    raise ValueError(
                        "ignored data changed since review; inspect and confirm again"
                    )
                for name in entry.repositories:
                    if _git(
                        root / name, "status", "--porcelain=v1", "--untracked-files=all"
                    ):
                        raise ValueError(
                            "working-tree data changed since review; inspect again"
                        )
            # Tombstone first: failures preserve recovery information even if removal is partial.
            entry.evicted_at = now
            _write(clone_cache_record_path(root), entry.model_dump_json())
            assert_temp_directory_unused(str(root))
            for project, common in worktrees:
                if _linked_worktree_common_dir(project) != common:
                    raise ValueError("worktree source changed since review")
                _git(
                    common,
                    "worktree",
                    "remove",
                    *(("--force",) if approved_ignored else ()),
                    "--",
                    str(project),
                )
            shutil.rmtree(root)
            console_print(f"[dim]Clone cache retention removed: {root}[/dim]")
            return True

    def prune(self, *, exclude_paths: set[Path] | None = None) -> None:
        """Expire idle entries, then remove reproducible LRU entries until within budget."""
        if not self.base.is_dir() or not (
            self.policy.max_idle_days or self.policy.max_size_mb
        ):
            return
        excluded_roots = {
            root
            for path in exclude_paths or set()
            if (root := self._root(path) or self._recorded_root(path)) is not None
        }
        try:
            with temporary_directory_lock(
                str(clone_cache_record_path(self.base).with_suffix(".maintenance"))
            ):
                now = time.time()
                total = 0
                unknown_size = False
                candidates = []
                for root in sorted(self.base.iterdir()):
                    try:
                        size = _size(root)
                        total += size
                        entry = self._read(root) if self._root(root) == root else None
                        if (
                            entry
                            and root not in excluded_roots
                            and root.is_dir()
                            and not root.is_symlink()
                        ):
                            candidates.append((entry.last_used, root.name, root, size))
                    except OSError:
                        unknown_size = True
                budget = self.policy.max_size_mb * 1024 * 1024
                for _, _, root, size in sorted(candidates):
                    over = bool(budget and total > budget)
                    try:
                        if self._evict(root, now=now, size_pressure=over):
                            total -= size
                    except (
                        OSError,
                        subprocess.SubprocessError,
                        TemporaryDirectoryInUseError,
                        ValueError,
                    ):
                        continue  # Permission errors, races and uncertain reproducibility pin clones.
                if unknown_size or (budget and total > budget):
                    console_print(
                        "[yellow]⚠[/yellow] Clone cache cannot meet its size budget: live, local-only, "
                        "unknown or inaccessible data is protected. Push/back up local work, exit agents, "
                        "then delete unneeded sessions explicitly, or increase clone_retention.max_size_mb."
                    )
        except (OSError, TemporaryDirectoryInUseError) as error:
            console_print(f"[yellow]⚠[/yellow] Clone cache retention deferred: {error}")
