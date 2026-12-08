"""Tests for Git utilities."""

import shutil
import subprocess
from unittest.mock import Mock

import pytest

from devflow.git.utils import GitUtils, RemoteBranchDiscoveryError


@pytest.mark.parametrize("remote", ["origin", "upstream", "parent"])
def test_fetch_remote(monkeypatch, tmp_path, remote):
    """Fetch the selected remote, not a hard-coded origin."""
    commands = []

    def run(command, **kwargs):
        commands.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)

    assert GitUtils.fetch_remote(tmp_path, remote) == (True, None)
    assert commands == [
        (
            ["git", "fetch", remote],
            {"cwd": tmp_path, "capture_output": True, "text": True, "timeout": 30},
        )
    ]


@pytest.mark.parametrize("failure", ["stderr", "empty", "timeout", "missing"])
def test_fetch_remote_failure(monkeypatch, tmp_path, failure):
    """Remote fetch errors retain actionable diagnostics."""

    def run(command, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 30)
        if failure == "missing":
            raise FileNotFoundError("git")
        return subprocess.CompletedProcess(
            command, 1, "", "Fetch failed" if failure == "stderr" else ""
        )

    monkeypatch.setattr(subprocess, "run", run)
    success, error = GitUtils.fetch_remote(tmp_path, "upstream")
    assert success is False
    expected_errors = {
        "stderr": "Fetch failed",
        "empty": "Failed to fetch from upstream",
        "timeout": "Git command timed out",
        "missing": "Git command not found",
    }
    assert error == expected_errors[failure]


def test_slugify_basic():
    """Test basic slugification."""
    result = GitUtils.slugify("Implement backup feature")

    assert result == "implement-backup-feature"


def test_slugify_special_characters():
    """Test slugify removes special characters."""
    result = GitUtils.slugify("Fix bug: authentication failed!")

    assert result == "fix-bug-authentication-failed"


def test_slugify_multiple_spaces():
    """Test slugify handles multiple spaces."""
    result = GitUtils.slugify("multiple   spaces   here")

    assert result == "multiple-spaces-here"


def test_slugify_underscores():
    """Test slugify converts underscores to hyphens."""
    result = GitUtils.slugify("test_with_underscores")

    assert result == "test-with-underscores"


def test_slugify_leading_trailing_hyphens():
    """Test slugify removes leading/trailing hyphens."""
    result = GitUtils.slugify("  - leading and trailing -  ")

    assert result == "leading-and-trailing"


def test_slugify_uppercase():
    """Test slugify converts to lowercase."""
    result = GitUtils.slugify("UPPERCASE TEXT")

    assert result == "uppercase-text"


def test_slugify_max_length():
    """Test slugify limits length to 50 characters."""
    long_text = "a" * 100
    result = GitUtils.slugify(long_text)

    assert len(result) == 50


def test_slugify_collapse_hyphens():
    """Test slugify collapses multiple hyphens."""
    result = GitUtils.slugify("multiple---hyphens---here")

    assert result == "multiple-hyphens-here"


def test_generate_branch_name():
    """Test generating branch name from issue key and goal."""
    result = GitUtils.generate_branch_name("PROJ-12345", "Implement backup feature", use_issue_key_only=False)

    assert result == "proj-12345-implement-backup-feature"


def test_generate_branch_name_with_special_chars():
    """Test branch name generation with special characters in goal."""
    result = GitUtils.generate_branch_name("PROJ-99999", "Fix bug: auth failed!", use_issue_key_only=False)

    assert result == "proj-99999-fix-bug-auth-failed"


def test_generate_branch_name_custom_pattern():
    """Test branch name generation with custom pattern."""
    result = GitUtils.generate_branch_name(
        "PROJ-12345",
        "Feature",
        pattern="feature/{issue_key}/{goal_slug}",
        use_issue_key_only=False
    )

    assert result == "feature/proj-12345/feature"


def test_generate_branch_name_with_issue_key_in_goal():
    """Test branch name generation when goal contains issue key prefix."""
    result = GitUtils.generate_branch_name("PROJ-12345", "PROJ-12345: Fix login bug", use_issue_key_only=False)

    # Should strip the duplicate issue key from goal
    assert result == "proj-12345-fix-login-bug"


def test_generate_branch_name_with_issue_key_in_goal_no_space():
    """Test branch name generation when goal has issue key with no space after colon."""
    result = GitUtils.generate_branch_name("PROJ-99999", "PROJ-99999:Refactor authentication", use_issue_key_only=False)

    # Should strip the issue key even without space
    assert result == "proj-99999-refactor-authentication"


def test_generate_branch_name_without_issue_key_in_goal():
    """Test branch name generation when goal does not contain issue key."""
    result = GitUtils.generate_branch_name("PROJ-12345", "Fix login bug", use_issue_key_only=False)

    # Should work normally without issue key in goal
    assert result == "proj-12345-fix-login-bug"


def test_generate_branch_name_different_issue_key_in_goal():
    """Test branch name generation when goal contains a different issue key."""
    result = GitUtils.generate_branch_name("PROJ-12345", "Related to PROJ-99999: Fix bug", use_issue_key_only=False)

    # Should only strip issue key at the beginning
    assert result == "proj-12345-related-to-proj-99999-fix-bug"


def test_generate_branch_name_issue_key_in_middle_of_goal():
    """Test that issue key in middle of goal is not stripped."""
    result = GitUtils.generate_branch_name("PROJ-12345", "Fix PROJ-99999 related bug", use_issue_key_only=False)

    # Should only strip issue key at the start, not in middle
    assert result == "proj-12345-fix-proj-99999-related-bug"


def test_generate_branch_name_multiple_colons_in_goal():
    """Test branch name generation with multiple colons in goal."""
    result = GitUtils.generate_branch_name("PROJ-12345", "PROJ-12345: Fix bug: authentication failed", use_issue_key_only=False)

    # Should strip the issue key prefix but keep other colons
    assert result == "proj-12345-fix-bug-authentication-failed"


# Tests for use_issue_key_as_branch feature


def test_generate_branch_name_jira_issue_key_only():
    """Test JIRA branch name generation with use_issue_key_only=True."""
    result = GitUtils.generate_branch_name(
        "PROJ-12345",
        "Add caching layer",
        use_issue_key_only=True,
        backend="jira"
    )

    # Should return lowercase issue key only
    assert result == "proj-12345"


def test_generate_branch_name_github_hash_format():
    """Test GitHub branch name generation with #123 format."""
    result = GitUtils.generate_branch_name(
        "#123",
        "Add feature",
        use_issue_key_only=True,
        backend="github"
    )

    # Should extract just the number
    assert result == "123"


def test_generate_branch_name_github_owner_repo_format():
    """Test GitHub branch name generation with owner/repo#123 format."""
    result = GitUtils.generate_branch_name(
        "owner/repo#123",
        "Fix bug",
        use_issue_key_only=True,
        backend="github"
    )

    # Should extract just the number
    assert result == "123"


def test_generate_branch_name_github_plain_number():
    """Test GitHub branch name generation with plain number format."""
    result = GitUtils.generate_branch_name(
        "123",
        "Refactor code",
        use_issue_key_only=True,
        backend="github"
    )

    # Should return the number as-is
    assert result == "123"


def test_generate_branch_name_gitlab_hash_format():
    """Test GitLab branch name generation with #456 format."""
    result = GitUtils.generate_branch_name(
        "#456",
        "Update docs",
        use_issue_key_only=True,
        backend="gitlab"
    )

    # Should extract just the number
    assert result == "456"


def test_generate_branch_name_gitlab_owner_repo_format():
    """Test GitLab branch name generation with owner/repo#456 format."""
    result = GitUtils.generate_branch_name(
        "owner/repo#456",
        "Fix typo",
        use_issue_key_only=True,
        backend="gitlab"
    )

    # Should extract just the number
    assert result == "456"


def test_generate_branch_name_fallback_with_use_issue_key_only_false():
    """Test fallback behavior when use_issue_key_only=False."""
    result = GitUtils.generate_branch_name(
        "PROJ-12345",
        "Add feature",
        use_issue_key_only=False,
        backend="jira"
    )

    # Should use original behavior with goal slug
    assert result == "proj-12345-add-feature"


def test_generate_branch_name_github_fallback_with_use_issue_key_only_false():
    """Test GitHub fallback behavior when use_issue_key_only=False."""
    result = GitUtils.generate_branch_name(
        "#123",
        "Add feature",
        use_issue_key_only=False,
        backend="github"
    )

    # Should use original behavior (lowercase issue key + goal slug)
    assert result == "#123-add-feature"


def test_generate_branch_name_no_goal_use_issue_key_only_true():
    """Test branch name generation without goal when use_issue_key_only=True."""
    result = GitUtils.generate_branch_name(
        "PROJ-12345",
        use_issue_key_only=True,
        backend="jira"
    )

    # Should return lowercase issue key
    assert result == "proj-12345"


def test_generate_branch_name_no_goal_github():
    """Test GitHub branch name generation without goal."""
    result = GitUtils.generate_branch_name(
        "#123",
        use_issue_key_only=True,
        backend="github"
    )

    # Should extract just the number
    assert result == "123"


def test_generate_branch_name_default_parameters():
    """Test that default parameters maintain backward compatibility."""
    # Default use_issue_key_only=True, backend="jira"
    result_with_goal = GitUtils.generate_branch_name("PROJ-12345", "Add feature")

    # With use_issue_key_only=True (default), should return just the issue key
    assert result_with_goal == "proj-12345"


def test_generate_branch_name_custom_pattern_ignored_when_use_issue_key_only():
    """Test that custom pattern is ignored when use_issue_key_only=True."""
    result = GitUtils.generate_branch_name(
        "PROJ-12345",
        "Add feature",
        pattern="feature/{issue_key}/{goal_slug}",
        use_issue_key_only=True,
        backend="jira"
    )

    # Pattern should be ignored when use_issue_key_only=True
    assert result == "proj-12345"


def test_is_git_repository_not_git(tmp_path):
    """Test is_git_repository with non-git directory."""
    result = GitUtils.is_git_repository(tmp_path)

    assert result is False


def test_is_git_repository_nonexistent(tmp_path):
    """Test is_git_repository with nonexistent directory."""
    nonexistent = tmp_path / "does-not-exist"
    result = GitUtils.is_git_repository(nonexistent)

    assert result is False


def test_get_current_branch_not_git(tmp_path):
    """Test get_current_branch with non-git directory."""
    result = GitUtils.get_current_branch(tmp_path)

    assert result is None


def test_get_default_branch_not_git(tmp_path):
    """Test get_default_branch with non-git directory."""
    result = GitUtils.get_default_branch(tmp_path)

    assert result is None


@pytest.mark.parametrize("remote", ["origin", "upstream", "parent"])
def test_get_default_branch_scoped_to_remote_preserves_branch_path(monkeypatch, tmp_path, remote):
    """Prefer the requested remote's live HEAD and preserve its branch path."""
    commands = []

    def mock_run(command, **kwargs):
        commands.append(command)
        assert kwargs["cwd"] == tmp_path
        return subprocess.CompletedProcess(
            command, 0, "ref: refs/heads/release/stable\tHEAD\nabc123\tHEAD\n", ""
        )

    monkeypatch.setattr("devflow.git.utils.subprocess.run", mock_run)

    assert GitUtils.get_default_branch(tmp_path, remote=remote) == "release/stable"
    assert commands == [["git", "ls-remote", "--symref", remote, "HEAD"]]


@pytest.mark.parametrize("remote", ["parent", "https://example.com/parent/repo.git"])
@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("ref: refs/heads/release/stable\tHEAD\nabc123\tHEAD\n", "release/stable"),
        ("ref: refs/heads/trunk\tHEAD\n", "trunk"),
        ("abc123\tHEAD\n", None),
        ("ref: refs/heads/trunk\trefs/heads/trunk\n", None),
        ("ref: refs/heads/\tHEAD\n", None),
        ("", None),
    ],
)
def test_get_default_branch_remote_head_without_local_symbolic_ref(
    monkeypatch, tmp_path, remote, output, expected
):
    """Missing remote HEAD metadata must not fall back to another repository."""
    commands = []

    def mock_run(command, **kwargs):
        commands.append(command)
        if command[1] == "symbolic-ref":
            return subprocess.CompletedProcess(command, 1, "", "")
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr("devflow.git.utils.subprocess.run", mock_run)

    assert GitUtils.get_default_branch(tmp_path, remote=remote) == expected
    expected_commands = [["git", "ls-remote", "--symref", remote, "HEAD"]]
    if expected is None:
        expected_commands.append(["git", "symbolic-ref", f"refs/remotes/{remote}/HEAD"])
    assert commands == expected_commands


@pytest.mark.parametrize("failure", ["nonzero", "timeout", "missing_git"])
def test_get_default_branch_remote_failure_does_not_guess(monkeypatch, tmp_path, failure):
    """An unavailable remote must fail gracefully rather than guess a local base."""
    commands = []

    def mock_run(command, **kwargs):
        commands.append(command)
        if command[1] == "ls-remote":
            if failure == "timeout":
                raise subprocess.TimeoutExpired(command, 10)
            if failure == "missing_git":
                raise FileNotFoundError("git")
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr("devflow.git.utils.subprocess.run", mock_run)

    assert GitUtils.get_default_branch(tmp_path, remote="parent") is None
    assert len(commands) == 2
    assert commands == [
        ["git", "ls-remote", "--symref", "parent", "HEAD"],
        ["git", "symbolic-ref", "refs/remotes/parent/HEAD"],
    ]


def test_get_default_branch_uses_cached_remote_head_when_live_lookup_fails(
    monkeypatch, tmp_path
):
    """Retain offline support when the remote lookup fails but its cache exists."""

    def mock_run(command, **kwargs):
        if command[1] == "ls-remote":
            return subprocess.CompletedProcess(command, 128, "", "")
        return subprocess.CompletedProcess(
            command, 0, "refs/remotes/origin/release/stable\n", ""
        )

    monkeypatch.setattr("devflow.git.utils.subprocess.run", mock_run)

    assert GitUtils.get_default_branch(tmp_path, remote="origin") == "release/stable"


def test_branch_exists_not_git(tmp_path):
    """Test branch_exists with non-git directory."""
    result = GitUtils.branch_exists(tmp_path, "main")

    assert result is False


def test_create_branch_not_git(tmp_path):
    """Test create_branch with non-git directory."""
    success, error_msg = GitUtils.create_branch(tmp_path, "new-branch")

    assert success is False
    assert error_msg is not None


def test_checkout_branch_not_git(tmp_path):
    """Test checkout_branch with non-git directory."""
    success, error_msg = GitUtils.checkout_branch(tmp_path, "main")

    assert success is False
    assert error_msg is not None


def test_fetch_origin_not_git(tmp_path):
    """Test fetch_origin with non-git directory."""
    success, error_msg = GitUtils.fetch_origin(tmp_path)

    assert success is False
    assert error_msg is not None


def test_pull_current_branch_not_git(tmp_path):
    """Test pull_current_branch with non-git directory."""
    success, error_msg = GitUtils.pull_current_branch(tmp_path)

    assert success is False
    assert error_msg is not None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_is_git_repository_with_real_git(tmp_path):
    """Test is_git_repository with actual git repo."""
    # Initialize a git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)

    result = GitUtils.is_git_repository(tmp_path)

    assert result is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_current_branch_with_real_git(tmp_path):
    """Test get_current_branch with actual git repo."""
    # Initialize a git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create an initial commit to establish branch
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.get_current_branch(tmp_path)

    assert result in ["main", "master"]  # Depends on git configuration


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_current_commit_sha_with_real_git(tmp_path):
    """Test get_current_commit_sha with actual git repo."""
    # Initialize a git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create an initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.get_current_commit_sha(tmp_path)

    # Should return a 40-character hex SHA
    assert result is not None
    assert len(result) == 40
    assert all(c in "0123456789abcdef" for c in result)


def test_get_current_commit_sha_not_git(tmp_path):
    """Test get_current_commit_sha with non-git directory."""
    result = GitUtils.get_current_commit_sha(tmp_path)

    assert result is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_branch_exists_with_real_git(tmp_path):
    """Test branch_exists with actual git repo."""
    # Initialize a git repo with a branch
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create an initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    current_branch = GitUtils.get_current_branch(tmp_path)

    # Current branch should exist
    assert GitUtils.branch_exists(tmp_path, current_branch) is True

    # Non-existent branch should not exist
    assert GitUtils.branch_exists(tmp_path, "nonexistent-branch") is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_branch_exists_not_fooled_by_sha_prefix(tmp_path):
    """Test that branch_exists does not match commit SHA prefixes (#511)."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=tmp_path, capture_output=True, text=True,
    )
    full_sha = result.stdout.strip()
    sha_prefix = full_sha[:4]

    assert GitUtils.branch_exists(tmp_path, sha_prefix) is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_create_and_checkout_branch(tmp_path):
    """Test creating and checking out branches."""
    # Initialize a git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create an initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Create new branch
    success, error_msg = GitUtils.create_branch(tmp_path, "feature-branch")
    assert success is True
    assert error_msg is None

    # Verify we're on the new branch
    current = GitUtils.get_current_branch(tmp_path)
    assert current == "feature-branch"

    # Switch back to default branch
    default_branch = GitUtils.get_current_branch(tmp_path)
    if default_branch != "feature-branch":
        success, error_msg = GitUtils.checkout_branch(tmp_path, default_branch)
    else:
        # We're on feature-branch, checkout main/master
        for branch in ["main", "master"]:
            if GitUtils.branch_exists(tmp_path, branch):
                success, error_msg = GitUtils.checkout_branch(tmp_path, branch)
                break

    assert success is True or default_branch == "feature-branch"
    if success:
        assert error_msg is None


def test_get_changed_files_with_status_reports_success(monkeypatch, tmp_path):
    """A successful empty or non-empty diff is distinguishable from failure."""
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, "feature.txt\n", ""
        ),
    )

    result = GitUtils.get_changed_files_with_status(tmp_path, "main", "feature")

    assert result == (True, ["feature.txt"])


def test_get_changed_files_with_status_reports_failure(monkeypatch, tmp_path):
    """A failed Git diff does not look like a clean comparison."""
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 128, "", "error"),
    )

    result = GitUtils.get_changed_files_with_status(tmp_path, "main", "feature")

    assert result == (False, [])


def test_has_uncommitted_changes_not_git(tmp_path):
    """Test has_uncommitted_changes with non-git directory."""
    result = GitUtils.has_uncommitted_changes(tmp_path)

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_uncommitted_changes_clean_repo(tmp_path):
    """Test has_uncommitted_changes with clean repository."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.has_uncommitted_changes(tmp_path)

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_uncommitted_changes_with_changes(tmp_path):
    """Test has_uncommitted_changes with uncommitted changes."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Make uncommitted change
    (tmp_path / "test.txt").write_text("modified")

    result = GitUtils.has_uncommitted_changes(tmp_path)

    assert result is True


def test_get_status_summary_not_git(tmp_path):
    """Test get_status_summary with non-git directory."""
    result = GitUtils.get_status_summary(tmp_path)

    assert result == ""


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_status_summary_with_changes(tmp_path):
    """Test get_status_summary with uncommitted changes."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Make uncommitted change
    (tmp_path / "test.txt").write_text("modified")

    result = GitUtils.get_status_summary(tmp_path)

    assert " M test.txt" in result or "M test.txt" in result


@pytest.mark.parametrize("branch_name", [None, "", "   "])
def test_has_unpushed_commits_missing_branch_returns_false(tmp_path, branch_name):
    """A missing branch must not be treated as an unpushed branch."""
    assert GitUtils.has_unpushed_commits(tmp_path, branch_name) is False


@pytest.mark.parametrize("branch_name", [None, "", "   "])
def test_push_branch_missing_branch_returns_clear_error(tmp_path, branch_name):
    """A missing branch must not produce an invalid git refspec."""
    success, error_message = GitUtils.push_branch(tmp_path, branch_name)

    assert success is False
    assert error_message == "Cannot push: branch name is missing"


def test_commit_all_not_git(tmp_path):
    """Test commit_all with non-git directory."""
    success, error_msg = GitUtils.commit_all(tmp_path, "Test commit")

    assert success is False
    assert error_msg is not None  # Should have an error message


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_commit_all_success(tmp_path):
    """Test commit_all with valid changes."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Make uncommitted change
    (tmp_path / "test.txt").write_text("modified")

    success, error_msg = GitUtils.commit_all(tmp_path, "Test commit message")

    assert success is True
    assert error_msg is None  # No error message on success
    assert not GitUtils.has_uncommitted_changes(tmp_path)


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_commit_all_with_pre_commit_hook_failure(tmp_path):
    """Test commit_all returns error message when pre-commit hook fails."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create .git/hooks directory
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(exist_ok=True)

    # Create a pre-commit hook that always fails with an error message
    hook_file = hooks_dir / "pre-commit"
    hook_file.write_text("""#!/bin/sh
echo "[ERROR] Pre-commit hook blocked the commit" >&2
echo "[ERROR] Trailing whitespace found in file.py:42" >&2
echo "[ERROR] Missing import sorting in utils.py" >&2
exit 1
""")
    hook_file.chmod(0o755)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial", "--no-verify"], cwd=tmp_path, capture_output=True)

    # Make uncommitted change
    (tmp_path / "test.txt").write_text("modified")

    # Attempt to commit (pre-commit hook will block it)
    success, error_msg = GitUtils.commit_all(tmp_path, "Test commit message")

    # Should fail with error message
    assert success is False
    assert error_msg is not None
    assert "Pre-commit hook blocked the commit" in error_msg or "pre-commit" in error_msg.lower()


def test_detect_repo_type_not_git(tmp_path):
    """Test detect_repo_type with non-git directory."""
    result = GitUtils.detect_repo_type(tmp_path)

    assert result is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_detect_repo_type_github(tmp_path):
    """Test detect_repo_type with GitHub repository."""
    # Initialize git repo with GitHub remote
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/test/repo.git"],
        cwd=tmp_path,
        capture_output=True
    )

    result = GitUtils.detect_repo_type(tmp_path)

    assert result == "github"


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_detect_repo_type_gitlab(tmp_path):
    """Test detect_repo_type with GitLab repository."""
    # Initialize git repo with GitLab remote
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://gitlab.com/test/repo.git"],
        cwd=tmp_path,
        capture_output=True
    )

    result = GitUtils.detect_repo_type(tmp_path)

    assert result == "gitlab"


def test_is_branch_pushed_not_git(tmp_path):
    """Test is_branch_pushed with non-git directory."""
    result = GitUtils.is_branch_pushed(tmp_path, "main")

    assert result is False


def test_push_branch_not_git(tmp_path):
    """Test push_branch with non-git directory."""
    success, error_msg = GitUtils.push_branch(tmp_path, "main")

    assert success is False
    assert error_msg is not None


def test_commits_behind_not_git(tmp_path):
    """Test commits_behind with non-git directory."""
    result = GitUtils.commits_behind(tmp_path, "feature", "main")

    assert result == 0


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_commits_behind_up_to_date(tmp_path):
    """Test commits_behind when branch is up-to-date."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get current branch
    current_branch = GitUtils.get_current_branch(tmp_path)

    # Should be 0 commits behind (no remote)
    result = GitUtils.commits_behind(tmp_path, current_branch, current_branch)

    assert result == 0


def test_merge_branch_not_git(tmp_path):
    """Test merge_branch with non-git directory."""
    success, error_msg = GitUtils.merge_branch(tmp_path, "main")

    assert success is False
    assert error_msg is not None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_merge_branch_success(tmp_path):
    """Test merge_branch with successful merge."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    success, error_msg = GitUtils.create_branch(tmp_path, "feature")
    assert success is True

    # Add commit to feature branch
    (tmp_path / "feature.txt").write_text("feature")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    success, error_msg = GitUtils.checkout_branch(tmp_path, default_branch)
    assert success is True

    # Merge feature branch into default
    success, error_msg = GitUtils.merge_branch(tmp_path, "feature")

    assert success is True
    assert error_msg is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_merge_branch_conflict(tmp_path):
    """Test merge_branch with merge conflict."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict.txt").write_text("original")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    success, error_msg = GitUtils.create_branch(tmp_path, "feature")
    assert success is True

    # Modify file on feature branch
    (tmp_path / "conflict.txt").write_text("feature change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature change"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    success, error_msg = GitUtils.checkout_branch(tmp_path, default_branch)
    assert success is True

    # Modify same file on default branch
    (tmp_path / "conflict.txt").write_text("main change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main change"], cwd=tmp_path, capture_output=True)

    # Attempt merge - should conflict and be aborted
    success, error_msg = GitUtils.merge_branch(tmp_path, "feature")

    assert success is False
    assert error_msg is not None  # Should have an error message
    # Verify merge was aborted (no MERGE_HEAD file)
    assert not (tmp_path / ".git" / "MERGE_HEAD").exists()


def test_rebase_branch_not_git(tmp_path):
    """Test rebase_branch with non-git directory."""
    success, error_msg = GitUtils.rebase_branch(tmp_path, "main")

    assert success is False
    assert error_msg is not None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_rebase_branch_success(tmp_path):
    """Test rebase_branch with successful rebase."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    success, error_msg = GitUtils.create_branch(tmp_path, "feature")
    assert success is True

    # Add commit to feature branch
    (tmp_path / "feature.txt").write_text("feature")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch and add another commit
    success, error_msg = GitUtils.checkout_branch(tmp_path, default_branch)
    assert success is True
    (tmp_path / "main.txt").write_text("main")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main commit"], cwd=tmp_path, capture_output=True)

    # Switch back to feature branch
    success, error_msg = GitUtils.checkout_branch(tmp_path, "feature")
    assert success is True

    # Rebase feature branch onto default
    success, error_msg = GitUtils.rebase_branch(tmp_path, default_branch)

    assert success is True
    assert error_msg is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_rebase_branch_conflict(tmp_path):
    """Test rebase_branch with rebase conflict."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict.txt").write_text("original")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    success, error_msg = GitUtils.create_branch(tmp_path, "feature")
    assert success is True

    # Modify file on feature branch
    (tmp_path / "conflict.txt").write_text("feature change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature change"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    success, error_msg = GitUtils.checkout_branch(tmp_path, default_branch)
    assert success is True

    # Modify same file on default branch
    (tmp_path / "conflict.txt").write_text("main change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main change"], cwd=tmp_path, capture_output=True)

    # Switch back to feature branch
    success, error_msg = GitUtils.checkout_branch(tmp_path, "feature")
    assert success is True

    # Attempt rebase - should conflict and be aborted
    success, error_msg = GitUtils.rebase_branch(tmp_path, default_branch)

    assert success is False
    assert error_msg is not None  # Should have an error message
    # Verify rebase was aborted (check we're not in rebase state)
    assert not (tmp_path / ".git" / "rebase-merge").exists()
    assert not (tmp_path / ".git" / "rebase-apply").exists()


def test_remote_branch_exists_not_git(tmp_path):
    """Test remote_branch_exists with non-git directory."""
    result = GitUtils.remote_branch_exists(tmp_path, "main")

    assert result is False


def test_fetch_and_checkout_branch_not_git(tmp_path):
    """Test fetch_and_checkout_branch with non-git directory."""
    result = GitUtils.fetch_and_checkout_branch(tmp_path, "feature")

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_remote_branch_exists_no_remote(tmp_path):
    """Test remote_branch_exists with no remote configured."""
    # Initialize git repo without remote
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.remote_branch_exists(tmp_path, "main")

    # Should return False (no remote configured)
    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_fetch_and_checkout_branch_no_remote(tmp_path):
    """Test fetch_and_checkout_branch with no remote configured."""
    # Initialize git repo without remote
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.fetch_and_checkout_branch(tmp_path, "feature")

    # Should return False (no remote configured)
    assert result is False


def test_has_merge_conflicts_not_git(tmp_path):
    """Test has_merge_conflicts with non-git directory."""
    result = GitUtils.has_merge_conflicts(tmp_path)

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_merge_conflicts_clean_repo(tmp_path):
    """Test has_merge_conflicts with clean repository."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.has_merge_conflicts(tmp_path)

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_merge_conflicts_with_conflicts(tmp_path):
    """Test has_merge_conflicts with unresolved merge conflicts."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict.txt").write_text("original")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    GitUtils.create_branch(tmp_path, "feature")

    # Modify file on feature branch
    (tmp_path / "conflict.txt").write_text("feature change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature change"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    GitUtils.checkout_branch(tmp_path, default_branch)

    # Modify same file on default branch
    (tmp_path / "conflict.txt").write_text("main change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main change"], cwd=tmp_path, capture_output=True)

    # Attempt merge without abort - this will leave conflicts
    subprocess.run(
        ["git", "merge", "feature"],
        cwd=tmp_path,
        capture_output=True
    )

    # Should detect conflicts
    result = GitUtils.has_merge_conflicts(tmp_path)

    assert result is True

    # Clean up - abort the merge
    subprocess.run(["git", "merge", "--abort"], cwd=tmp_path, capture_output=True)


def test_get_conflicted_files_not_git(tmp_path):
    """Test get_conflicted_files with non-git directory."""
    result = GitUtils.get_conflicted_files(tmp_path)

    assert result == []


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_conflicted_files_clean_repo(tmp_path):
    """Test get_conflicted_files with clean repository."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    result = GitUtils.get_conflicted_files(tmp_path)

    assert result == []


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_conflicted_files_with_conflicts(tmp_path):
    """Test get_conflicted_files returns list of conflicted files."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict1.txt").write_text("original1")
    (tmp_path / "conflict2.txt").write_text("original2")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    GitUtils.create_branch(tmp_path, "feature")

    # Modify files on feature branch
    (tmp_path / "conflict1.txt").write_text("feature change 1")
    (tmp_path / "conflict2.txt").write_text("feature change 2")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature changes"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    GitUtils.checkout_branch(tmp_path, default_branch)

    # Modify same files on default branch
    (tmp_path / "conflict1.txt").write_text("main change 1")
    (tmp_path / "conflict2.txt").write_text("main change 2")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main changes"], cwd=tmp_path, capture_output=True)

    # Attempt merge without abort - this will leave conflicts
    subprocess.run(
        ["git", "merge", "feature"],
        cwd=tmp_path,
        capture_output=True
    )

    # Should return list of conflicted files
    result = GitUtils.get_conflicted_files(tmp_path)

    assert len(result) == 2
    assert "conflict1.txt" in result
    assert "conflict2.txt" in result

    # Clean up - abort the merge
    subprocess.run(["git", "merge", "--abort"], cwd=tmp_path, capture_output=True)


def test_get_conflict_details_not_git(tmp_path):
    """Test get_conflict_details with non-git directory."""
    result = GitUtils.get_conflict_details(tmp_path, "test.txt")

    assert result is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_conflict_details_with_conflicts(tmp_path):
    """Test get_conflict_details returns detailed conflict information."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict.txt").write_text("original content")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    GitUtils.create_branch(tmp_path, "feature")

    # Modify file on feature branch
    (tmp_path / "conflict.txt").write_text("feature change\nmore lines\nhere")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature change"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    GitUtils.checkout_branch(tmp_path, default_branch)

    # Modify same file on default branch
    (tmp_path / "conflict.txt").write_text("main change\ndifferent lines\nhere")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main change"], cwd=tmp_path, capture_output=True)

    # Attempt merge without abort - this will leave conflicts
    subprocess.run(
        ["git", "merge", "feature"],
        cwd=tmp_path,
        capture_output=True
    )

    # Get conflict details
    details = GitUtils.get_conflict_details(tmp_path, "conflict.txt")

    assert details is not None
    assert details['conflict_count'] >= 1
    assert 'preview' in details
    assert 'ours_branch' in details
    assert 'theirs_branch' in details
    assert details['file_size'] > 0

    # Clean up - abort the merge
    subprocess.run(["git", "merge", "--abort"], cwd=tmp_path, capture_output=True)


def test_get_conflict_details_no_conflicts(tmp_path):
    """Test get_conflict_details with file that has no conflicts."""
    # Create a file without conflicts
    (tmp_path / "test.txt").write_text("no conflicts here")

    result = GitUtils.get_conflict_details(tmp_path, "test.txt")

    assert result is None


def test_get_merge_head_info_not_in_merge(tmp_path):
    """Test get_merge_head_info when not in a merge."""
    result = GitUtils.get_merge_head_info(tmp_path)

    assert result is None


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_get_merge_head_info_during_merge(tmp_path):
    """Test get_merge_head_info during an active merge."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "conflict.txt").write_text("original")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get the default branch name
    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create and switch to feature branch
    GitUtils.create_branch(tmp_path, "feature")

    # Modify file on feature branch
    (tmp_path / "conflict.txt").write_text("feature change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature change"], cwd=tmp_path, capture_output=True)

    # Switch back to default branch
    GitUtils.checkout_branch(tmp_path, default_branch)

    # Modify same file on default branch
    (tmp_path / "conflict.txt").write_text("main change")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Main change"], cwd=tmp_path, capture_output=True)

    # Attempt merge - will create conflict and MERGE_HEAD/MERGE_MSG files
    subprocess.run(
        ["git", "merge", "feature"],
        cwd=tmp_path,
        capture_output=True
    )

    # Get merge info
    info = GitUtils.get_merge_head_info(tmp_path)

    assert info is not None
    assert 'merge_msg' in info
    assert 'merge_head' in info
    assert 'merge_mode' in info
    assert info['merge_mode'] == 'merge'
    assert len(info['merge_head']) > 0  # Should have a commit hash

    # Clean up - abort the merge
    subprocess.run(["git", "merge", "--abort"], cwd=tmp_path, capture_output=True)


def test_has_unpushed_commits_not_git(tmp_path):
    """Test has_unpushed_commits with non-git directory."""
    result = GitUtils.has_unpushed_commits(tmp_path, "main")

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_commits_no_remote(tmp_path):
    """Test has_unpushed_commits when branch doesn't exist on remote."""
    # Initialize git repo without remote
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get current branch
    current_branch = GitUtils.get_current_branch(tmp_path)

    # Should return True (branch exists locally but not on remote)
    result = GitUtils.has_unpushed_commits(tmp_path, current_branch)

    assert result is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_commits_with_unpushed_commits(tmp_path):
    """Test has_unpushed_commits when there are local commits not pushed."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get current branch
    current_branch = GitUtils.get_current_branch(tmp_path)

    # Create a bare repo to act as remote (use unique name to avoid test pollution)
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)

    # Add remote and push
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", current_branch], cwd=tmp_path, capture_output=True)

    # Make another commit locally (not pushed)
    (tmp_path / "test2.txt").write_text("test2")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Second commit"], cwd=tmp_path, capture_output=True)

    # Should return True (we have unpushed commits)
    result = GitUtils.has_unpushed_commits(tmp_path, current_branch)

    assert result is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_commits_up_to_date(tmp_path):
    """Test has_unpushed_commits when branch is up-to-date with remote."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Get current branch
    current_branch = GitUtils.get_current_branch(tmp_path)

    # Create a bare repo to act as remote (use unique name to avoid test pollution)
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)

    # Add remote and push
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", current_branch], cwd=tmp_path, capture_output=True)

    # Should return False (branch is up-to-date with remote)
    result = GitUtils.has_unpushed_commits(tmp_path, current_branch)

    assert result is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_commits_stale_remote_ref(tmp_path):
    """Test has_unpushed_commits detects commits when remote tracking ref is stale.

    Reproduces #503: branch previously pushed and merged, remote deletes it,
    but local origin/{branch} ref is still cached. New commits on the reused
    branch name should still be detected.
    """
    # Initialize repo with a default branch
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    (tmp_path / "test.txt").write_text("initial")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create bare remote and push default branch
    remote_path = tmp_path.parent / "remote_stale"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", default_branch], cwd=tmp_path, capture_output=True)

    # Create and push a feature branch (simulating first session)
    subprocess.run(["git", "checkout", "-b", "feature-503"], cwd=tmp_path, capture_output=True)
    (tmp_path / "feature.txt").write_text("feature work")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature work"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "feature-503"], cwd=tmp_path, capture_output=True)

    # Simulate GitHub auto-delete: remove branch from remote but keep local tracking ref
    subprocess.run(
        ["git", "push", "origin", "--delete", "feature-503"],
        cwd=tmp_path, capture_output=True,
    )
    # Local origin/feature-503 ref is now stale

    # Make a new commit on the local branch (simulating second session)
    (tmp_path / "feature2.txt").write_text("new feature work")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "New feature work"], cwd=tmp_path, capture_output=True)

    # Should return True — new commit ahead of default branch
    result = GitUtils.has_unpushed_commits(tmp_path, "feature-503")
    assert result is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_commits_fresh_branch_no_remote_ref(tmp_path):
    """Test has_unpushed_commits works for fresh branches with no remote ref."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    (tmp_path / "test.txt").write_text("initial")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    default_branch = GitUtils.get_current_branch(tmp_path)

    # Create bare remote and push default branch
    remote_path = tmp_path.parent / "remote_fresh"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", default_branch], cwd=tmp_path, capture_output=True)

    # Create a fresh feature branch (never pushed)
    subprocess.run(["git", "checkout", "-b", "fresh-branch"], cwd=tmp_path, capture_output=True)
    (tmp_path / "new.txt").write_text("new work")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "New work"], cwd=tmp_path, capture_output=True)

    # Should return True — commits ahead of default branch
    result = GitUtils.has_unpushed_commits(tmp_path, "fresh-branch")
    assert result is True


@pytest.mark.parametrize("branch_name", [None, "", "   "])
def test_has_unpushed_branch_commits_missing_branch_returns_false(tmp_path, branch_name):
    """A missing branch must not be treated as needing a push."""
    assert GitUtils.has_unpushed_branch_commits(tmp_path, branch_name) is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_branch_commits_without_remote_returns_true(tmp_path):
    """A local branch without an origin branch needs to be pushed."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    branch_name = GitUtils.get_current_branch(tmp_path)

    assert GitUtils.has_unpushed_branch_commits(tmp_path, branch_name) is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_branch_commits_for_branch_missing_on_remote(tmp_path):
    """A branch absent from an otherwise configured remote needs a push."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    default_branch = GitUtils.get_current_branch(tmp_path)
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", default_branch], cwd=tmp_path, capture_output=True)

    subprocess.run(["git", "checkout", "-b", "feature-unpublished"], cwd=tmp_path, capture_output=True)
    (tmp_path / "feature.txt").write_text("feature")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Feature commit"], cwd=tmp_path, capture_output=True)

    assert GitUtils.has_unpushed_branch_commits(tmp_path, "feature-unpublished") is True


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_branch_commits_up_to_date_with_remote(tmp_path):
    """A local branch at the remote tip does not need another push."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    branch_name = GitUtils.get_current_branch(tmp_path)
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", branch_name], cwd=tmp_path, capture_output=True)

    assert GitUtils.has_unpushed_branch_commits(tmp_path, branch_name) is False


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_has_unpushed_branch_commits_detects_commits_ahead_of_remote(tmp_path):
    """A local commit beyond the remote branch requires a push."""
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    branch_name = GitUtils.get_current_branch(tmp_path)
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", branch_name], cwd=tmp_path, capture_output=True)

    (tmp_path / "second.txt").write_text("second")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Second commit"], cwd=tmp_path, capture_output=True)

    assert GitUtils.has_unpushed_branch_commits(tmp_path, branch_name) is True


@pytest.mark.parametrize("raise_on_error", [False, True])
def test_list_remote_branches_with_mock(monkeypatch, tmp_path, raise_on_error):
    """Test list_remote_branches with mocked git output."""
    from unittest.mock import Mock

    def mock_run(cmd, *args, **kwargs):
        if cmd == ["git", "ls-remote", "--heads", "origin"]:
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout = (
                "abc123\trefs/heads/main\n"
                "def456\trefs/heads/release/2.5\n"
                "ghi789\trefs/heads/release/3.0\n"
                "jkl012\trefs/heads/develop\n"
                "mno345\trefs/heads/feature/refs/heads/custom\n"
            )
            return mock_result
        return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", mock_run)

    branches = GitUtils.list_remote_branches(tmp_path, "origin", raise_on_error=raise_on_error)

    assert branches == [
        "develop",
        "feature/refs/heads/custom",
        "main",
        "release/2.5",
        "release/3.0",
    ]


@pytest.mark.parametrize("raise_on_error", [False, True])
def test_list_remote_branches_empty(monkeypatch, tmp_path, raise_on_error):
    """Test list_remote_branches with no branches."""
    from unittest.mock import Mock

    def mock_run(cmd, *args, **kwargs):
        if cmd == ["git", "ls-remote", "--heads", "origin"]:
            mock_result = Mock()
            mock_result.returncode = 0
            mock_result.stdout = ""
            return mock_result
        return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", mock_run)

    branches = GitUtils.list_remote_branches(tmp_path, "origin", raise_on_error=raise_on_error)

    assert branches == []


def test_list_remote_branches_error(monkeypatch, tmp_path):
    """Test list_remote_branches with git command error."""
    from unittest.mock import Mock

    def mock_run(cmd, *args, **kwargs):
        if cmd == ["git", "ls-remote", "--heads", "origin"]:
            mock_result = Mock()
            mock_result.returncode = 128
            mock_result.stdout = ""
            mock_result.stderr = "fatal: 'origin' does not appear to be a git repository"
            return mock_result
        return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", mock_run)

    branches = GitUtils.list_remote_branches(tmp_path, "origin")

    assert branches == []


def test_list_remote_branches_timeout(monkeypatch, tmp_path):
    """Test list_remote_branches with timeout."""
    def mock_run(cmd, *args, **kwargs):
        if cmd == ["git", "ls-remote", "--heads", "origin"]:
            raise subprocess.TimeoutExpired(cmd, 10)
        return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", mock_run)

    branches = GitUtils.list_remote_branches(tmp_path, "origin")

    assert branches == []


def test_list_remote_branches_git_not_found(monkeypatch, tmp_path):
    """Test list_remote_branches when git command is not found."""
    def mock_run(cmd, *args, **kwargs):
        if cmd == ["git", "ls-remote", "--heads", "origin"]:
            raise FileNotFoundError("git command not found")
        return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", mock_run)

    branches = GitUtils.list_remote_branches(tmp_path, "origin")

    assert branches == []


@pytest.mark.parametrize("returncode", [1, 128, -9])
def test_list_remote_branches_strict_nonzero_exit(monkeypatch, tmp_path, returncode):
    """Strict discovery reports failure without exposing partial output or stderr."""
    run = Mock(
        return_value=subprocess.CompletedProcess(
            ["git", "ls-remote", "--heads", "upstream"],
            returncode,
            "PRIVATE_STDOUT\trefs/heads/main\n",
            "PRIVATE_STDERR",
        )
    )
    monkeypatch.setattr(subprocess, "run", run)

    with pytest.raises(RemoteBranchDiscoveryError) as error:
        GitUtils.list_remote_branches(tmp_path, "upstream", raise_on_error=True)

    assert f"exit code {returncode}" in str(error.value)
    assert "Git transport authentication/access" in str(error.value)
    assert "PRIVATE_" not in str(error.value)
    run.assert_called_once_with(
        ["git", "ls-remote", "--heads", "upstream"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_list_remote_branches_strict_timeout(monkeypatch, tmp_path):
    """Timeout diagnostics omit captured streams and the original exception."""
    failure = subprocess.TimeoutExpired(
        ["git", "PRIVATE_COMMAND"], 10, output="PRIVATE_STDOUT", stderr="PRIVATE_STDERR"
    )
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=failure))

    with pytest.raises(RemoteBranchDiscoveryError) as error:
        GitUtils.list_remote_branches(tmp_path, "origin", raise_on_error=True)

    assert "timed out after 10 seconds" in str(error.value)
    assert "network/VPN" in str(error.value)
    assert "PRIVATE_" not in str(error.value)
    assert error.value.__suppress_context__


@pytest.mark.parametrize(
    ("exception_type", "expected"),
    [
        (FileNotFoundError, "Git executable or repository directory not found"),
        (PermissionError, "Git could not start"),
        (OSError, "Git could not start"),
    ],
)
@pytest.mark.parametrize("raise_on_error", [False, True])
def test_list_remote_branches_spawn_failure(
    monkeypatch, tmp_path, exception_type, expected, raise_on_error
):
    """Spawn errors remain empty for legacy callers and explicit for strict callers."""
    monkeypatch.setattr(
        subprocess, "run", Mock(side_effect=exception_type("PRIVATE_EXCEPTION_DETAIL"))
    )

    if raise_on_error:
        with pytest.raises(RemoteBranchDiscoveryError) as error:
            GitUtils.list_remote_branches(tmp_path, "origin", raise_on_error=True)
        assert expected in str(error.value)
        assert "PRIVATE_" not in str(error.value)
        assert error.value.__suppress_context__
    else:
        assert GitUtils.list_remote_branches(tmp_path, "origin") == []


@pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git not available"
)
def test_list_remote_branches_with_real_git(tmp_path):
    """Test list_remote_branches with actual git repo."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, capture_output=True)

    # Create initial commit on main
    (tmp_path / "test.txt").write_text("test")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial"], cwd=tmp_path, capture_output=True)

    # Create additional branches
    subprocess.run(["git", "checkout", "-b", "release/2.5"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test2.txt").write_text("test2")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Release 2.5"], cwd=tmp_path, capture_output=True)

    subprocess.run(["git", "checkout", "-b", "develop"], cwd=tmp_path, capture_output=True)
    (tmp_path / "test3.txt").write_text("test3")
    subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Develop branch"], cwd=tmp_path, capture_output=True)

    # Create a bare repo to act as remote
    remote_path = tmp_path.parent / "remote"
    subprocess.run(["git", "init", "--bare", str(remote_path)], capture_output=True)

    # Add remote and push all branches
    subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=tmp_path, capture_output=True)
    subprocess.run(["git", "push", "origin", "--all"], cwd=tmp_path, capture_output=True)

    # List remote branches
    branches = GitUtils.list_remote_branches(tmp_path, "origin")

    # Should have all three branches in sorted order
    assert "develop" in branches
    assert "release/2.5" in branches
    # The initial branch might be "main" or "master" depending on git version
    assert any(b in branches for b in ["main", "master"])
