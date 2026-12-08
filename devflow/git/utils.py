"""Git utilities for branch management."""

import re
import subprocess
from pathlib import Path
from typing import Optional

from devflow.utils.dependencies import require_tool


_REMOTE_BRANCH_TIMEOUT_SECONDS = 10


class RemoteBranchDiscoveryError(RuntimeError):
    """Remote branch lookup failure with credential-safe diagnostic text."""


class GitUtils:
    """Utilities for git operations."""

    @staticmethod
    def is_git_repository(path: Path) -> bool:
        """Check if path is inside a git repository.

        Args:
            path: Directory path to check

        Returns:
            True if path is in a git repository, False otherwise
        """
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--git-dir"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_current_branch(path: Path) -> Optional[str]:
        """Get the current branch name.

        Args:
            path: Repository path

        Returns:
            Current branch name or None if not in a git repo
        """
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def get_current_commit_sha(path: Path) -> Optional[str]:
        """Get the current commit SHA (HEAD).

        Args:
            path: Repository path

        Returns:
            Current commit SHA or None if not in a git repo
        """
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def get_default_branch(path: Path, remote: str | None = None) -> str | None:
        """Get the default branch (main/master/develop).

        Checks remotes in priority order:
        1. upstream (for fork workflows)
        2. origin (standard workflows)
        3. Common branch names (main, master, develop)

        Args:
            path: Repository path
            remote: If provided, resolve only this remote's HEAD, without falling
                back to other remotes or common local branch names. The live
                remote HEAD is preferred over a potentially stale local
                remote-tracking symbolic ref. A URL is accepted when the target
                repository has no configured remote.

        Returns:
            Default branch name or None if not found
        """

        try:
            if remote is not None:
                # The local remote-tracking HEAD can lag behind a remote's
                # default-branch change. Ask this remote first so a stale local
                # target cannot hide an available branch from the picker.
                try:
                    result = subprocess.run(
                        ["git", "ls-remote", "--symref", remote, "HEAD"],
                        cwd=path,
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                except (subprocess.TimeoutExpired, FileNotFoundError):
                    result = None

                if result is not None and result.returncode == 0:
                    for line in result.stdout.splitlines():
                        ref, _, name = line.partition("\t")
                        symref_prefix = "ref: refs/heads/"
                        if name == "HEAD" and ref.startswith(symref_prefix):
                            branch = ref.removeprefix(symref_prefix)
                            if branch:
                                return branch

                # Keep working offline when possible, but use the cached value
                # only when the live remote did not provide a usable HEAD.
                remote_ref_prefix = f"refs/remotes/{remote}/"
                result = subprocess.run(
                    ["git", "symbolic-ref", f"{remote_ref_prefix}HEAD"],
                    cwd=path,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if result.returncode == 0:
                    ref = result.stdout.strip()
                    if (
                        ref.startswith(remote_ref_prefix)
                        and ref[len(remote_ref_prefix) :]
                    ):
                        return ref[len(remote_ref_prefix) :]
                return None

            # Priority 1: Try upstream remote (for fork workflows)
            result = subprocess.run(
                ["git", "symbolic-ref", "refs/remotes/upstream/HEAD"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                # Output is like: refs/remotes/upstream/main
                return result.stdout.strip().split("/")[-1]

            # Priority 2: Try origin remote (standard workflows)
            result = subprocess.run(
                ["git", "symbolic-ref", "refs/remotes/origin/HEAD"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                # Output is like: refs/remotes/origin/main
                return result.stdout.strip().split("/")[-1]

            # Priority 3: Check common branch names locally
            for branch in ["main", "master", "develop"]:
                result = subprocess.run(
                    ["git", "rev-parse", "--verify", f"refs/heads/{branch}"],
                    cwd=path,
                    capture_output=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    return branch

            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def branch_exists(path: Path, branch_name: str) -> bool:
        """Check if a branch exists.

        Args:
            path: Repository path
            branch_name: Branch name to check

        Returns:
            True if branch exists, False otherwise
        """
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--verify", f"refs/heads/{branch_name}"],
                cwd=path,
                capture_output=True,
                timeout=5,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def create_branch(path: Path, branch_name: str, from_branch: Optional[str] = None) -> tuple[bool, Optional[str]]:
        """Create a new branch.

        Args:
            path: Repository path
            branch_name: Name of new branch
            from_branch: Branch to create from (None = current HEAD)

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed

        Raises:
            ToolNotFoundError: If git is not installed
        """
        require_tool("git", "create branch")

        try:
            cmd = ["git", "checkout", "-b", branch_name]
            if from_branch:
                cmd.append(from_branch)

            result = subprocess.run(
                cmd,
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return (True, None)
            else:
                error_msg = result.stderr.strip() if result.stderr else "Failed to create branch"
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def checkout_branch(path: Path, branch_name: str) -> tuple[bool, Optional[str]]:
        """Switch to an existing branch.

        Args:
            path: Repository path
            branch_name: Branch name to checkout

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed
        """
        try:
            result = subprocess.run(
                ["git", "checkout", branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return (True, None)
            else:
                error_msg = result.stderr.strip() if result.stderr else "Failed to checkout branch"
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def fetch_origin(path: Path) -> tuple[bool, Optional[str]]:
        """Fetch latest from origin.

        Args:
            path: Repository path

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed
        """
        return GitUtils.fetch_remote(path, "origin")

    @staticmethod
    def fetch_remote(path: Path, remote: str) -> tuple[bool, str | None]:
        """Fetch a specific configured remote.

        Args:
            path: Repository path
            remote: Remote name

        Returns:
            Success flag and an optional error message.
        """
        try:
            result = subprocess.run(
                ["git", "fetch", remote],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return (True, None)
            else:
                error_msg = (
                    result.stderr.strip() if result.stderr else f"Failed to fetch from {remote}"
                )
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def pull_current_branch(path: Path) -> tuple[bool, Optional[str]]:
        """Pull latest for current branch.

        Args:
            path: Repository path

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed
        """
        try:
            result = subprocess.run(
                ["git", "pull"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return (True, None)
            else:
                error_msg = result.stderr.strip() if result.stderr else "Failed to pull"
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def slugify(text: str) -> str:
        """Convert text to a git branch-safe slug.

        Args:
            text: Text to slugify

        Returns:
            Slugified text suitable for branch names
        """
        # Convert to lowercase
        text = text.lower()
        # Replace spaces and underscores with hyphens
        text = re.sub(r"[\s_]+", "-", text)
        # Remove non-alphanumeric characters except hyphens
        text = re.sub(r"[^a-z0-9\-]", "", text)
        # Remove leading/trailing hyphens
        text = text.strip("-")
        # Collapse multiple hyphens
        text = re.sub(r"-+", "-", text)
        # Limit length
        return text[:50]

    @staticmethod
    def generate_branch_name(
        issue_key: str,
        goal: Optional[str] = None,
        pattern: str = "{issue_key}-{goal_slug}",
        use_issue_key_only: bool = True,
        backend: str = "jira"
    ) -> str:
        """Generate a branch name from issue key and goal.

        Args:
            issue_key: issue tracker key (e.g., PROJ-58868, #123, owner/repo#123)
            goal: Session goal (optional)
            pattern: Branch naming pattern (ignored if use_issue_key_only=True)
            use_issue_key_only: Use only issue key without goal slug
            backend: Issue tracker backend ("jira", "github", "gitlab")

        Returns:
            Generated branch name

        Examples:
            >>> generate_branch_name("PROJ-12345", use_issue_key_only=True, backend="jira")
            'proj-12345'
            >>> generate_branch_name("#123", use_issue_key_only=True, backend="github")
            '123'
            >>> generate_branch_name("owner/repo#123", use_issue_key_only=True, backend="github")
            '123'
            >>> generate_branch_name("PROJ-12345", "Fix bug", use_issue_key_only=False)
            'proj-12345-fix-bug'
        """
        if use_issue_key_only:
            # For GitHub/GitLab, extract just the issue number
            if backend in ["github", "gitlab"]:
                # Parse formats: #123, owner/repo#123, 123
                # Only extract if it looks like an actual issue reference,
                # not an arbitrary session name that happens to end with digits
                if re.match(r'^#?\d+$', issue_key) or re.match(r'^[\w.-]+/[\w.-]+#\d+$', issue_key):
                    match = re.search(r'#?(\d+)$', issue_key)
                    if match:
                        return match.group(1)  # Just the number
                # Not a recognized issue reference - use as-is (sanitized)
                return GitUtils.slugify(issue_key)
            # For JIRA or other backends, use lowercase issue key
            return issue_key.lower()

        # Original behavior (current implementation)
        # If no goal provided, use just the issue key
        if not goal:
            return issue_key.lower()

        # Strip issue key prefix from goal if present (e.g., "PROJ-12345: Fix bug" -> "Fix bug")
        # Pattern matches: <PROJECT>-<NUMBER>: at the start of the goal
        goal_cleaned = re.sub(r'^[A-Z]+-\d+:\s*', '', goal)

        goal_slug = GitUtils.slugify(goal_cleaned)
        branch_name = pattern.format(
            issue_key=issue_key.lower(),
            goal_slug=goal_slug,
        )
        return branch_name

    @staticmethod
    def has_uncommitted_changes(path: Path) -> bool:
        """Check if there are uncommitted changes in the repository.

        Args:
            path: Repository path

        Returns:
            True if there are uncommitted changes (staged or unstaged), False otherwise
        """
        try:
            result = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                # Output is non-empty if there are changes
                return bool(result.stdout.strip())
            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_status_summary(path: Path) -> str:
        """Get a human-readable summary of git status.

        Args:
            path: Repository path

        Returns:
            Git status summary (empty string if no changes or error)
        """
        try:
            result = subprocess.run(
                ["git", "status", "--short"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return ""
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return ""

    @staticmethod
    def get_uncommitted_diff(path: Path) -> Optional[str]:
        """Get diff of all uncommitted changes (both staged and unstaged).

        This includes both staged changes (git diff --cached) and unstaged changes (git diff).

        Args:
            path: Repository path

        Returns:
            Unified diff of all uncommitted changes, or None if no changes or error
        """
        try:
            # Get staged changes (what would be committed with git commit)
            staged_result = subprocess.run(
                ["git", "diff", "--cached"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )

            # Get unstaged changes (modified files not yet staged)
            unstaged_result = subprocess.run(
                ["git", "diff"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )

            if staged_result.returncode != 0 or unstaged_result.returncode != 0:
                return None

            # Combine both diffs
            staged_diff = staged_result.stdout.strip()
            unstaged_diff = unstaged_result.stdout.strip()

            # Return combined diff (both staged and unstaged)
            if staged_diff and unstaged_diff:
                return f"{staged_diff}\n\n{unstaged_diff}"
            elif staged_diff:
                return staged_diff
            elif unstaged_diff:
                return unstaged_diff
            else:
                return None

        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def commit_all(path: Path, message: str) -> tuple[bool, Optional[str]]:
        """Stage all changes and create a commit.

        Args:
            path: Repository path
            message: Commit message

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed

        Raises:
            ToolNotFoundError: If git is not installed
        """
        require_tool("git", "commit changes")

        try:
            # Stage all changes
            add_result = subprocess.run(
                ["git", "add", "-A"],
                cwd=path,
                capture_output=True,
                timeout=10,
            )
            if add_result.returncode != 0:
                error_msg = add_result.stderr.decode("utf-8").strip() if add_result.stderr else "Failed to stage changes"
                return (False, error_msg)

            # Create commit
            commit_result = subprocess.run(
                ["git", "commit", "-m", message],
                cwd=path,
                capture_output=True,
                timeout=10,
            )
            if commit_result.returncode == 0:
                return (True, None)
            else:
                error_msg = commit_result.stderr.decode("utf-8").strip() if commit_result.stderr else "Commit failed"
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def detect_repo_type(path: Path) -> Optional[str]:
        """Detect if repository is GitHub or GitLab based on remote URL.

        Args:
            path: Repository path

        Returns:
            "github" | "gitlab" | None
        """
        try:
            result = subprocess.run(
                ["git", "remote", "get-url", "origin"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                remote_url = result.stdout.strip().lower()
                if "github.com" in remote_url:
                    return "github"
                elif "gitlab" in remote_url:
                    return "gitlab"
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def is_branch_pushed(path: Path, branch_name: str) -> bool:
        """Check if a branch exists on remote.

        Args:
            path: Repository path
            branch_name: Branch name to check

        Returns:
            True if branch exists on remote, False otherwise
        """
        try:
            result = subprocess.run(
                ["git", "ls-remote", "--heads", "origin", branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                # Output is non-empty if branch exists on remote
                return bool(result.stdout.strip())
            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def has_unpushed_commits(path: Path, branch_name: Optional[str]) -> bool:
        """Check if a branch has commits ahead of the default branch on remote.

        Compares against origin/{default_branch} rather than origin/{branch_name}
        to avoid false negatives from stale remote tracking refs (e.g., when a
        branch was previously pushed, merged, and deleted on remote but the
        local ref origin/{branch} is still cached).

        Args:
            path: Repository path
            branch_name: Branch name to check

        Returns:
            True if there are commits ahead of the remote default branch
        """
        if not branch_name or not branch_name.strip():
            return False

        try:
            default_branch = GitUtils.get_default_branch(path) or "main"
            result = subprocess.run(
                ["git", "log", f"origin/{default_branch}..{branch_name}", "--oneline"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return bool(result.stdout.strip())

            # Fallback: origin/{default_branch} unavailable (no remote configured)
            result = subprocess.run(
                ["git", "rev-parse", "--verify", f"refs/heads/{branch_name}"],
                cwd=path,
                capture_output=True,
                timeout=5,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def has_unpushed_branch_commits(path: Path, branch_name: Optional[str]) -> bool:
        """Check if a local branch is ahead of its same-named origin branch.

        This check is for deciding whether ``git push`` is needed.  It is
        intentionally separate from :meth:`has_unpushed_commits`, which
        compares a feature branch with the default branch to determine whether
        a PR would contain changes.

        Args:
            path: Repository path
            branch_name: Local branch name to check

        Returns:
            True if the branch is not on origin or has local commits that are
            not present on the remote branch. False when the branch is missing
            locally or the local branch is up to date.
        """
        if not branch_name or not branch_name.strip():
            return False

        try:
            if not GitUtils.branch_exists(path, branch_name):
                return False

            remote_result = subprocess.run(
                ["git", "ls-remote", "--heads", "origin", branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            # A local branch without a remote counterpart needs to be pushed.
            # Treat a failed remote lookup the same way so callers can report
            # the push error instead of silently skipping the operation.
            if remote_result.returncode != 0 or not remote_result.stdout.strip():
                return True

            remote_lines = [
                line.split()
                for line in remote_result.stdout.splitlines()
                if line.split()
            ]
            if not remote_lines:
                return True
            remote_commit = remote_lines[0][0]
            result = subprocess.run(
                [
                    "git",
                    "rev-list",
                    "--count",
                    f"{remote_commit}..refs/heads/{branch_name}",
                ],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if result.returncode == 0:
                try:
                    return int(result.stdout.strip() or "0") > 0
                except ValueError:
                    return False

            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def has_commits_ahead(path: Path, source_branch: str, target_branch: str) -> bool:
        """Check if source branch has commits not in target branch.

        This is used to determine if a PR would have content (commits to merge).
        For example, to check if a story branch has commits to merge into feature branch.

        Args:
            path: Repository path
            source_branch: Branch to check for new commits (e.g., story branch)
            target_branch: Branch to compare against (e.g., feature branch)

        Returns:
            True if source_branch has commits not in target_branch, False otherwise

        Examples:
            # Check if story branch has commits to merge into feature branch
            has_commits = GitUtils.has_commits_ahead(
                path,
                "feature/demo1-aap-70184",  # source
                "feature/demo1"              # target
            )
        """
        try:
            # Use git log to check commits in source_branch not in target_branch
            # Format: git log target_branch..source_branch
            result = subprocess.run(
                ["git", "log", f"{target_branch}..{source_branch}", "--oneline"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                # Output is non-empty if there are commits in source not in target
                return bool(result.stdout.strip())
            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def push_branch(path: Path, branch_name: Optional[str], set_upstream: bool = True) -> tuple[bool, Optional[str]]:
        """Push a branch to remote.

        Args:
            path: Repository path
            branch_name: Branch name to push
            set_upstream: Set upstream tracking (default: True)

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if failed

        Raises:
            ToolNotFoundError: If git is not installed
        """
        if not branch_name or not branch_name.strip():
            return (False, "Cannot push: branch name is missing")

        require_tool("git", "push branch")

        try:
            cmd = ["git", "push"]
            if set_upstream:
                cmd.extend(["-u", "origin", branch_name])
            else:
                cmd.extend(["origin", branch_name])

            result = subprocess.run(
                cmd,
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return (True, None)
            else:
                error_msg = result.stderr.strip() if result.stderr else "Failed to push branch"
                return (False, error_msg)
        except subprocess.TimeoutExpired:
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def get_commit_log(path: Path, base_branch: Optional[str] = None, current_branch: Optional[str] = None) -> Optional[str]:
        """Get commit log from base branch to current branch.

        Args:
            path: Repository path
            base_branch: Base branch to compare from (e.g., 'main')
            current_branch: Current branch (defaults to HEAD)

        Returns:
            Commit log output or None if error
        """
        try:
            if not base_branch:
                base_branch = GitUtils.get_default_branch(path)
            if not base_branch:
                return None

            if not current_branch:
                current_branch = "HEAD"

            # Get commits from base branch to current branch
            result = subprocess.run(
                ["git", "log", f"{base_branch}..{current_branch}", "--pretty=format:%s"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def get_diff_summary(path: Path, base_branch: Optional[str] = None, current_branch: Optional[str] = None) -> Optional[str]:
        """Get diff summary showing changed files from base branch to current branch.

        Args:
            path: Repository path
            base_branch: Base branch to compare from (e.g., 'main')
            current_branch: Current branch (defaults to HEAD)

        Returns:
            Diff summary (stat) or None if error
        """
        try:
            if not base_branch:
                base_branch = GitUtils.get_default_branch(path)
            if not base_branch:
                return None

            if not current_branch:
                current_branch = "HEAD"

            # Get diff stat showing which files changed
            result = subprocess.run(
                ["git", "diff", f"{base_branch}...{current_branch}", "--stat"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def get_changed_files_with_status(
        path: Path,
        base_branch: Optional[str] = None,
        current_branch: Optional[str] = None,
    ) -> tuple[bool, list[str]]:
        """Get changed files and whether the Git comparison succeeded.

        Args:
            path: Repository path
            base_branch: Base branch to compare from (e.g., 'main')
            current_branch: Current branch (defaults to HEAD)

        Returns:
            Tuple of (comparison_succeeded, changed_file_paths). A failed
            comparison is distinct from a successful comparison with no files.
        """
        try:
            if not base_branch:
                base_branch = GitUtils.get_default_branch(path)
            if not base_branch:
                return False, []

            if not current_branch:
                current_branch = "HEAD"

            # Get list of changed files
            result = subprocess.run(
                ["git", "diff", f"{base_branch}...{current_branch}", "--name-only"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                files = result.stdout.strip().split("\n")
                return True, [f for f in files if f]
            return False, []
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False, []

    @staticmethod
    def get_changed_files(path: Path, base_branch: Optional[str] = None, current_branch: Optional[str] = None) -> list[str]:
        """Get list of files changed from base branch to current branch.

        Existing callers receive the historical empty-list-on-error behavior.
        Use :meth:`get_changed_files_with_status` when a failed comparison must
        be distinguished from a successful comparison with no changes.
        """
        success, files = GitUtils.get_changed_files_with_status(
            path,
            base_branch=base_branch,
            current_branch=current_branch,
        )
        return files if success else []

    @staticmethod
    def commits_behind(path: Path, branch: str, base_branch: str) -> int:
        """Count commits the current branch is behind the base branch.

        Args:
            path: Repository path
            branch: Current branch name
            base_branch: Base branch/ref to compare against. A legacy unqualified
                name (e.g., 'main') is compared with origin/main; remote-qualified
                and fully qualified refs are compared exactly as provided.

        Returns:
            Number of commits behind (0 if up-to-date or error)
        """
        try:
            base_ref = base_branch
            if not base_ref.startswith("refs/"):
                remotes = GitUtils.get_remote_names(path)
                if (
                    not any(base_ref.startswith(f"{remote}/") for remote in remotes)
                    and not base_ref.startswith(("origin/", "upstream/"))
                ):
                    base_ref = f"origin/{base_ref}"

            # Compare the saved or selected ref exactly; legacy names retain the
            # previous origin/<branch> behavior.
            # IMPORTANT: Use branch parameter instead of HEAD to get accurate count
            result = subprocess.run(
                ["git", "rev-list", "--count", f"{branch}..{base_ref}"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                count_str = result.stdout.strip()
                return int(count_str) if count_str.isdigit() else 0
            return 0
        except (subprocess.TimeoutExpired, FileNotFoundError, ValueError):
            return 0

    @staticmethod
    def merge_branch(path: Path, branch: str) -> tuple[bool, Optional[str]]:
        """Merge a branch into the current branch.

        Args:
            path: Repository path
            branch: Branch name to merge (e.g., 'main')

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if conflicts or error occurred
        """
        try:
            result = subprocess.run(
                ["git", "merge", branch],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )

            # Check if merge was successful
            if result.returncode == 0:
                return (True, None)

            # Capture error message before aborting
            error_msg = result.stderr.strip() if result.stderr else "Merge failed"

            # If merge failed (likely conflicts), abort it
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=path,
                capture_output=True,
                timeout=10,
            )
            return (False, error_msg)
        except subprocess.TimeoutExpired:
            # Try to abort merge in case of error
            try:
                subprocess.run(
                    ["git", "merge", "--abort"],
                    cwd=path,
                    capture_output=True,
                    timeout=10,
                )
            except:
                pass
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def rebase_branch(path: Path, base_branch: str) -> tuple[bool, Optional[str]]:
        """Rebase current branch onto base branch.

        Args:
            path: Repository path
            base_branch: Base branch to rebase onto (e.g., 'main')

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
            - (True, None) if successful
            - (False, error_message) if conflicts or error occurred
        """
        try:
            result = subprocess.run(
                ["git", "rebase", base_branch],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )

            # Check if rebase was successful
            if result.returncode == 0:
                return (True, None)

            # Capture error message before aborting
            error_msg = result.stderr.strip() if result.stderr else "Rebase failed"

            # If rebase failed (likely conflicts), abort it
            subprocess.run(
                ["git", "rebase", "--abort"],
                cwd=path,
                capture_output=True,
                timeout=10,
            )
            return (False, error_msg)
        except subprocess.TimeoutExpired:
            # Try to abort rebase in case of error
            try:
                subprocess.run(
                    ["git", "rebase", "--abort"],
                    cwd=path,
                    capture_output=True,
                    timeout=10,
                )
            except:
                pass
            return (False, "Git command timed out")
        except FileNotFoundError:
            return (False, "Git command not found")

    @staticmethod
    def fetch_and_checkout_branch(path: Path, branch_name: str) -> bool:
        """Fetch a branch from remote and checkout as local branch.

        Args:
            path: Repository path
            branch_name: Branch name to fetch and checkout

        Returns:
            True if successful, False otherwise
        """
        try:
            # First, fetch the branch from remote
            fetch_result = subprocess.run(
                ["git", "fetch", "origin", branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if fetch_result.returncode != 0:
                return False

            # Checkout the remote branch as a local tracking branch
            checkout_result = subprocess.run(
                ["git", "checkout", "-b", branch_name, f"origin/{branch_name}"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            return checkout_result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def remote_branch_exists(path: Path, branch_name: str) -> bool:
        """Check if a branch exists on remote.

        Args:
            path: Repository path
            branch_name: Branch name to check

        Returns:
            True if branch exists on remote, False otherwise
        """
        try:
            # Same as is_branch_pushed but more clearly named
            result = subprocess.run(
                ["git", "ls-remote", "--heads", "origin", branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return bool(result.stdout.strip())
            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def has_merge_conflicts(path: Path) -> bool:
        """Check if there are unresolved merge conflicts.

        Args:
            path: Repository path

        Returns:
            True if there are unresolved merge conflicts, False otherwise
        """
        try:
            # Check for files with merge conflicts using git diff
            # Files with conflicts will show up with "U" (unmerged) status
            result = subprocess.run(
                ["git", "diff", "--name-only", "--diff-filter=U"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                # Non-empty output means there are unmerged files (conflicts)
                return bool(result.stdout.strip())
            return False
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_conflicted_files(path: Path) -> list[str]:
        """Get list of files with unresolved merge conflicts.

        Args:
            path: Repository path

        Returns:
            List of file paths with merge conflicts (empty list if none or error)
        """
        try:
            result = subprocess.run(
                ["git", "diff", "--name-only", "--diff-filter=U"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                files = result.stdout.strip().split("\n")
                return [f for f in files if f]
            return []
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return []

    @staticmethod
    def get_conflict_details(path: Path, file_path: str) -> Optional[dict]:
        """Get details about conflicts in a specific file.

        Args:
            path: Repository path
            file_path: Path to the conflicted file (relative to repo root)

        Returns:
            Dictionary with conflict details or None if error:
            {
                'conflict_count': int,
                'preview': str,  # First few lines of first conflict
                'file_size': int,
                'ours_branch': str,
                'theirs_branch': str
            }
        """
        try:
            full_path = path / file_path
            if not full_path.exists():
                return None

            with open(full_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()

            # Count conflict markers
            conflict_count = content.count('<<<<<<< ')

            if conflict_count == 0:
                return None

            # Extract first conflict preview
            lines = content.split('\n')
            preview_lines = []
            in_conflict = False
            conflict_start = 0
            ours_branch = "HEAD"
            theirs_branch = "incoming"

            for i, line in enumerate(lines):
                if line.startswith('<<<<<<< '):
                    in_conflict = True
                    conflict_start = i
                    ours_branch = line.replace('<<<<<<< ', '').strip()
                    preview_lines.append(line)
                elif in_conflict:
                    preview_lines.append(line)
                    if line.startswith('>>>>>>> '):
                        theirs_branch = line.replace('>>>>>>> ', '').strip()
                        # Include a few lines of context
                        if i - conflict_start > 15:
                            preview_lines.append("... (conflict continues)")
                        break

            preview = '\n'.join(preview_lines[:20])  # Limit to 20 lines

            return {
                'conflict_count': conflict_count,
                'preview': preview,
                'file_size': len(lines),
                'ours_branch': ours_branch,
                'theirs_branch': theirs_branch
            }
        except Exception:
            return None

    @staticmethod
    def get_merge_head_info(path: Path) -> Optional[dict]:
        """Get information about the current merge operation.

        Args:
            path: Repository path

        Returns:
            Dictionary with merge info or None:
            {
                'merge_msg': str,  # The merge message
                'merge_head': str,  # The commit being merged
                'merge_mode': str  # 'merge' or 'rebase'
            }
        """
        try:
            git_dir = path / ".git"
            merge_msg_file = git_dir / "MERGE_MSG"
            merge_head_file = git_dir / "MERGE_HEAD"
            rebase_dir = git_dir / "rebase-merge"

            merge_mode = "merge"
            if rebase_dir.exists():
                merge_mode = "rebase"

            merge_msg = ""
            if merge_msg_file.exists():
                with open(merge_msg_file, 'r') as f:
                    merge_msg = f.read().strip()

            merge_head = ""
            if merge_head_file.exists():
                with open(merge_head_file, 'r') as f:
                    merge_head = f.read().strip()[:8]  # Short hash

            if not merge_msg and not merge_head:
                return None

            return {
                'merge_msg': merge_msg,
                'merge_head': merge_head,
                'merge_mode': merge_mode
            }
        except Exception:
            return None

    @staticmethod
    def get_remote_url(path: Path, remote: str = "origin") -> Optional[str]:
        """Get the remote URL of the repository.

        Args:
            path: Repository path
            remote: Remote name (default: "origin")

        Returns:
            Remote URL or None if not a git repo or remote doesn't exist
        """
        try:
            result = subprocess.run(
                ["git", "remote", "get-url", remote],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def get_branch_remote_url(path: Path, branch: str) -> Optional[str]:
        """Get the remote URL for a specific branch's upstream.

        Args:
            path: Repository path
            branch: Branch name

        Returns:
            Remote URL where branch is pushed, or None if no upstream set
        """
        try:
            # Get the upstream remote name for the branch
            result = subprocess.run(
                ["git", "config", f"branch.{branch}.remote"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                remote_name = result.stdout.strip()
                # Now get the URL for that remote
                return GitUtils.get_remote_url(path, remote_name)
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def add_remote(path: Path, remote_name: str, remote_url: str) -> bool:
        """Add a new git remote.

        Args:
            path: Repository path
            remote_name: Name for the remote
            remote_url: URL of the remote

        Returns:
            True if successful, False otherwise
        """
        try:
            result = subprocess.run(
                ["git", "remote", "add", remote_name, remote_url],
                cwd=path,
                capture_output=True,
                timeout=10,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_remote_name_for_url(path: Path, url: str) -> Optional[str]:
        """Find the remote name for a given URL.

        Args:
            path: Repository path
            url: Remote URL to find

        Returns:
            Remote name if found, None otherwise
        """
        try:
            # List all remotes with URLs
            result = subprocess.run(
                ["git", "remote", "-v"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                # Parse output: "origin  https://github.com/user/repo.git (fetch)"
                for line in result.stdout.strip().split('\n'):
                    parts = line.split()
                    if len(parts) >= 2:
                        remote_name = parts[0]
                        remote_url = parts[1]
                        # Normalize URLs (remove .git suffix, handle ssh vs https)
                        if GitUtils._normalize_git_url(remote_url) == GitUtils._normalize_git_url(url):
                            return remote_name
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None

    @staticmethod
    def _normalize_git_url(url: str) -> str:
        """Normalize git URL for comparison.

        Args:
            url: Git URL

        Returns:
            Normalized URL
        """
        # Remove .git suffix
        normalized = url.rstrip('/')
        if normalized.endswith('.git'):
            normalized = normalized[:-4]

        # Convert SSH to HTTPS for comparison
        # git@github.com:user/repo -> https://github.com/user/repo
        if normalized.startswith('git@'):
            normalized = normalized.replace('git@', 'https://').replace(':', '/', 1)

        return normalized.lower()

    @staticmethod
    def clone_repository(remote_url: str, target_path: Path, branch: Optional[str] = None) -> bool:
        """Clone a git repository to a target directory.

        Args:
            remote_url: Git remote URL to clone from
            target_path: Target directory path (will be created)
            branch: Optional branch to checkout after cloning

        Returns:
            True if successful, False otherwise
        """
        try:
            # Clone the repository
            cmd = ["git", "clone", remote_url, str(target_path)]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,  # 2 minutes timeout for clone
            )
            if result.returncode != 0:
                return False

            # If a specific branch was requested, checkout that branch
            if branch:
                checkout_result = subprocess.run(
                    ["git", "checkout", branch],
                    cwd=target_path,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return checkout_result.returncode == 0

            return True
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_remote_names(path: Path) -> list[str]:
        """Get list of all remote names in a repository.

        Args:
            path: Repository path

        Returns:
            List of remote names (e.g., ['origin', 'upstream', 'alice'])
        """
        try:
            result = subprocess.run(
                ["git", "remote"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                remotes = [line.strip() for line in result.stdout.strip().split('\n') if line.strip()]
                return remotes
            return []
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return []

    @staticmethod
    def list_local_branches(path: Path) -> list[str]:
        """List all local branches in a repository.

        Args:
            path: Repository path

        Returns:
            Sorted list of branch names (empty list if error or no branches)

        Example:
            branches = GitUtils.list_local_branches(Path("/path/to/repo"))
            # Returns: ["main", "feature/new-ui", "bugfix/critical"]
        """
        try:
            result = subprocess.run(
                ["git", "branch", "--format=%(refname:short)"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                branches = [line.strip() for line in result.stdout.strip().split('\n') if line.strip()]
                return sorted(branches)
            return []
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return []

    @staticmethod
    def list_remote_branches(
        path: Path, remote: str = "origin", *, raise_on_error: bool = False
    ) -> list[str]:
        """List all branches from a remote repository.

        Uses `git ls-remote --heads <remote>` to fetch remote branches.

        Args:
            path: Repository path
            remote: Remote name (default: "origin")
            raise_on_error: Raise a credential-safe error on discovery failure
                instead of returning an empty list. Successful empty results
                still return an empty list.

        Returns:
            Sorted list of branch names (empty list if error or no branches)

        Raises:
            RemoteBranchDiscoveryError: If discovery fails and raise_on_error
                is True. Raw Git output and exception details are omitted.

        Example:
            branches = GitUtils.list_remote_branches(Path("/path/to/repo"), "origin")
            # Returns: ["main", "release/2.5", "release/3.0", "develop"]
        """
        try:
            result = subprocess.run(
                ["git", "ls-remote", "--heads", remote],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=_REMOTE_BRANCH_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            if raise_on_error:
                raise RemoteBranchDiscoveryError(
                    f"Git branch discovery timed out after {_REMOTE_BRANCH_TIMEOUT_SECONDS} "
                    "seconds. Check network/VPN access to the selected remote."
                ) from None
            return []
        except FileNotFoundError:
            if raise_on_error:
                raise RemoteBranchDiscoveryError(
                    "Git executable or repository directory not found. "
                    "Check Git is installed on PATH and the repository path exists."
                ) from None
            return []
        except OSError:
            if raise_on_error:
                raise RemoteBranchDiscoveryError(
                    "Git could not start. Check repository access and Git executable permissions."
                ) from None
            return []

        if result.returncode != 0:
            if raise_on_error:
                raise RemoteBranchDiscoveryError(
                    f"git ls-remote failed (exit code {result.returncode}). "
                    "Check the selected remote's configuration and "
                    "Git transport authentication/access."
                )
            return []

        # Parse output: "commit_sha\trefs/heads/branch_name"
        branches = []
        for line in result.stdout.strip().split('\n'):
            if line and '\t' in line:
                ref = line.split('\t')[1]
                if ref.startswith('refs/heads/'):
                    branches.append(ref.removeprefix('refs/heads/'))
        return sorted(branches)

    @staticmethod
    def has_upstream_remote(path: Path) -> bool:
        """Quick local check: does a remote named 'upstream' exist?

        No network calls — just checks local git config.
        Used to decide whether to prefetch branches from multiple remotes.
        """
        try:
            result = subprocess.run(
                ["git", "remote", "get-url", "upstream"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=2,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def get_fork_upstream_info(path: Path, prompt_for_remote: bool = False) -> Optional[dict]:
        """Get upstream repository information for a fork.

        Detects if the current repository is a fork and returns information
        about the upstream (parent) repository.

        Git Remote Conventions:
        - 'origin' typically points to your fork
        - 'upstream' typically points to the parent/upstream repository
        These are common conventions but not enforced by git.

        Args:
            path: Repository path
            prompt_for_remote: If True and no upstream detected, prompt user for remote name

        Returns:
            Dictionary with upstream info or None:
            {
                'upstream_url': str,  # URL of upstream repository
                'upstream_owner': str,  # Owner/org of upstream
                'upstream_repo': str,  # Repository name
                'detection_method': str  # How upstream was detected
            }
        """
        # Method 1: Try GitHub CLI (fastest and most reliable for GitHub repos)
        try:
            result = subprocess.run(
                ["gh", "repo", "view", "--json", "parent"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                import json
                data = json.loads(result.stdout)
                if data.get("parent"):
                    parent = data["parent"]
                    url = parent.get("url")
                    if url:
                        # Extract owner and repo from URL
                        import re
                        match = re.search(r'github\.com[:/]([^/]+)/([^/.]+)', url)
                        if match:
                            return {
                                'upstream_url': url,
                                'upstream_owner': match.group(1),
                                'upstream_repo': match.group(2),
                                'detection_method': 'gh_cli'
                            }
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

        # Method 2: Try GitLab CLI
        try:
            result = subprocess.run(
                ["glab", "repo", "view", "--json"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                import json
                data = json.loads(result.stdout)
                forked_from = data.get("forked_from_project")
                if forked_from:
                    url = forked_from.get("web_url")
                    path_with_namespace = forked_from.get("path_with_namespace", "")
                    if url and "/" in path_with_namespace:
                        owner, repo = path_with_namespace.split("/", 1)
                        return {
                            'upstream_url': url,
                            'upstream_owner': owner,
                            'upstream_repo': repo,
                            'detection_method': 'glab_cli'
                        }
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

        # Method 3: Check for 'upstream' remote (common git convention)
        upstream_url = GitUtils.get_remote_url(path, "upstream")
        if upstream_url:
            # Extract owner and repo from URL
            import re
            # Try GitHub/GitLab pattern
            match = re.search(r'[:/]([^/]+)/([^/.]+?)(?:\.git)?$', upstream_url)
            if match:
                return {
                    'upstream_url': upstream_url,
                    'upstream_owner': match.group(1),
                    'upstream_repo': match.group(2),
                    'detection_method': 'upstream_remote'
                }

        # Method 4: If prompt_for_remote=True, ask user which remote is upstream
        if prompt_for_remote:
            from rich.console import Console
            from rich.prompt import Prompt
            console = Console()

            # Get list of available remotes
            remotes = GitUtils.get_remote_names(path)
            if len(remotes) > 1:
                console.print("\n[yellow]Could not auto-detect upstream repository for fork[/yellow]")
                console.print("[dim]Available remotes:[/dim]")
                for remote in remotes:
                    remote_url = GitUtils.get_remote_url(path, remote)
                    console.print(f"  - {remote}: {remote_url}")

                console.print("\n[cyan]Which remote points to the upstream (parent) repository?[/cyan]")
                console.print("[dim]Common convention: 'upstream' for parent repo, 'origin' for your fork[/dim]")
                remote_name = Prompt.ask("Upstream remote name", choices=remotes + ["none"], default="none")

                if remote_name != "none":
                    remote_url = GitUtils.get_remote_url(path, remote_name)
                    if remote_url:
                        import re
                        match = re.search(r'[:/]([^/]+)/([^/.]+?)(?:\.git)?$', remote_url)
                        if match:
                            return {
                                'upstream_url': remote_url,
                                'upstream_owner': match.group(1),
                                'upstream_repo': match.group(2),
                                'detection_method': 'user_prompt'
                            }

        # No upstream detected
        return None
