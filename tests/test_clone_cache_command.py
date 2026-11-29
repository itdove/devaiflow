"""Tests for retained clone review and explicit cleanup."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from devflow.cli.commands import cleanup_clones_command as command
from devflow.utils.clone_cache import CloneCacheEntry


def _entry(path: Path, status: str = "eligible") -> CloneCacheEntry:
    return CloneCacheEntry(
        root=path,
        last_used=1_700_000_000,
        size=1024,
        status=status,
        reason="ready for explicit removal" if status == "eligible" else "active lease",
        repositories=("repo",),
    )


def test_cleanup_clones_json_lists_entries_without_selecting(
    monkeypatch, capsys, tmp_path
):
    entry = _entry(tmp_path / "daf-session-a")
    monkeypatch.setattr(
        command, "ConfigLoader", lambda: SimpleNamespace(load_config=lambda: None)
    )
    monkeypatch.setattr(
        command, "CloneCache", lambda _config: SimpleNamespace(inspect=lambda: [entry])
    )
    monkeypatch.setattr(
        command, "SessionManager", lambda _loader: SimpleNamespace(list_sessions=list)
    )
    monkeypatch.delenv("DEVAIFLOW_IN_SESSION", raising=False)

    command.cleanup_clones(output_json_mode=True)

    result = json.loads(capsys.readouterr().out)
    assert result["success"] is True
    assert result["data"]["entries"][0]["path"] == str(entry.root)
    assert result["data"]["entries"][0]["reason_code"] == "ready"


def test_cleanup_clones_reports_partial_removal(monkeypatch, capsys, tmp_path):
    removable = _entry(tmp_path / "daf-session-a")
    protected = _entry(tmp_path / "daf-session-b", "protected")
    cache = SimpleNamespace(
        inspect=lambda: [removable, protected],
        remove=lambda root: (
            root == removable.root,
            None if root == removable.root else "active lease",
        ),
    )
    monkeypatch.setattr(
        command, "ConfigLoader", lambda: SimpleNamespace(load_config=lambda: None)
    )
    monkeypatch.setattr(command, "CloneCache", lambda _config: cache)
    monkeypatch.setattr(
        command, "SessionManager", lambda _loader: SimpleNamespace(list_sessions=list)
    )
    monkeypatch.delenv("DEVAIFLOW_IN_SESSION", raising=False)

    command.cleanup_clones(
        select=(str(removable.root),), force=True, output_json_mode=True
    )

    result = json.loads(capsys.readouterr().out)
    assert [item["path"] for item in result["data"]["deleted"]] == [str(removable.root)]
    assert result["data"]["refused"] == []


def test_cleanup_clones_does_not_prompt_when_all_entries_are_protected(
    monkeypatch, capsys, tmp_path
):
    protected = _entry(tmp_path / "daf-session-protected", "protected")
    monkeypatch.setattr(
        command, "ConfigLoader", lambda: SimpleNamespace(load_config=lambda: None)
    )
    monkeypatch.setattr(
        command,
        "CloneCache",
        lambda _config: SimpleNamespace(inspect=lambda: [protected]),
    )
    monkeypatch.setattr(
        command, "SessionManager", lambda _loader: SimpleNamespace(list_sessions=list)
    )
    monkeypatch.setattr(
        command.Prompt,
        "ask",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()),
    )
    monkeypatch.delenv("DEVAIFLOW_IN_SESSION", raising=False)

    command.cleanup_clones()

    assert "No removable clone-cache entries found" in capsys.readouterr().out


def test_cleanup_clones_json_reports_no_candidates_message(
    monkeypatch, capsys, tmp_path
):
    protected = _entry(tmp_path / "daf-session-protected", "protected")
    monkeypatch.setattr(
        command, "ConfigLoader", lambda: SimpleNamespace(load_config=lambda: None)
    )
    monkeypatch.setattr(
        command,
        "CloneCache",
        lambda _config: SimpleNamespace(inspect=lambda: [protected]),
    )
    monkeypatch.setattr(
        command, "SessionManager", lambda _loader: SimpleNamespace(list_sessions=list)
    )
    monkeypatch.delenv("DEVAIFLOW_IN_SESSION", raising=False)

    command.cleanup_clones(output_json_mode=True, dry_run=True)

    result = json.loads(capsys.readouterr().out)
    assert result["data"]["eligible"] == []
    assert "No removable clone-cache entries found" in result["data"]["message"]


@pytest.fixture
def ignored_cleanup(monkeypatch, tmp_path):
    entry = replace(
        _entry(tmp_path / "daf-session-ignored"),
        status="review_required",
        reason="ignored files are present",
        reason_code="ignored_files_present",
        ignored_paths=("repo/.venv/package.py", "repo/.env"),
        ignored_fingerprint="reviewed-snapshot",
    )
    cache = SimpleNamespace(
        inspect=Mock(return_value=[entry]), remove=Mock(return_value=(True, None))
    )
    monkeypatch.setattr(
        command, "ConfigLoader", lambda: SimpleNamespace(load_config=lambda: None)
    )
    monkeypatch.setattr(command, "CloneCache", lambda _config: cache)
    monkeypatch.setattr(
        command, "SessionManager", lambda _loader: SimpleNamespace(list_sessions=list)
    )
    monkeypatch.delenv("DEVAIFLOW_IN_SESSION", raising=False)
    monkeypatch.setattr(
        command, "is_non_interactive", lambda json_mode=False: json_mode
    )
    return cache, entry


@pytest.mark.parametrize("approve", [True, False])
def test_force_still_requires_separate_ignored_data_confirmation(
    ignored_cleanup, monkeypatch, capsys, approve
):
    cache, entry = ignored_cleanup
    confirm = Mock(return_value=approve)
    monkeypatch.setattr(command.Confirm, "ask", confirm)

    command.cleanup_clones(all_entries=True, force=True, include_ignored=True)

    cache.inspect.assert_called_once_with(include_ignored=True)
    assert "ignored files" in capsys.readouterr().out
    confirm.assert_called_once()
    assert confirm.call_args.kwargs["default"] is False
    if approve:
        cache.remove.assert_called_once_with(entry.root, approved_ignored=entry)
    else:
        cache.remove.assert_not_called()


def test_json_force_does_not_approve_ignored_data(ignored_cleanup, monkeypatch, capsys):
    cache, _ = ignored_cleanup
    monkeypatch.setattr(
        command.Confirm, "ask", Mock(side_effect=AssertionError("No prompt in JSON"))
    )

    command.cleanup_clones(
        all_entries=True, force=True, include_ignored=True, output_json_mode=True
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["deleted"] == []
    assert (
        payload["data"]["refused"][0]["reason"] == "ignored-data deletion not approved"
    )
    cache.remove.assert_not_called()


def test_ignored_dry_run_lists_paths_without_confirmation(
    ignored_cleanup, monkeypatch, capsys
):
    cache, entry = ignored_cleanup
    confirm = Mock(side_effect=AssertionError("No prompt in dry run"))
    monkeypatch.setattr(command.Confirm, "ask", confirm)

    command.cleanup_clones(
        all_entries=True, dry_run=True, include_ignored=True, output_json_mode=True
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["selected"][0]["ignored_paths"] == list(entry.ignored_paths)
    assert payload["data"]["selected"][0]["status"] == "review_required"
    cache.remove.assert_not_called()


def test_maintenance_cli_passes_include_ignored_flag(monkeypatch):
    from click.testing import CliRunner

    from devflow.cli.main import cli

    cleanup = Mock()
    monkeypatch.setattr(command, "cleanup_clones", cleanup)
    result = CliRunner().invoke(
        cli, ["maintenance", "cleanup-clones", "--include-ignored", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert cleanup.call_args.kwargs["include_ignored"] is True
    assert cleanup.call_args.kwargs["dry_run"] is True
