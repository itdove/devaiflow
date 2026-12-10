"""Tests for ConfigLoader."""

import json
import os
import threading
import time
from pathlib import Path

import pytest

from devflow.config.loader import ConfigLoader
from devflow.config.models import Config, SessionIndex, Session


def _create_split_config(loader: ConfigLoader) -> Config:
    """Create a valid split-format configuration for persistence tests."""
    config = loader.create_default_config()
    loader.save_config(config)
    assert all(path.exists() for path in loader._configuration_file_paths())
    for backup in loader.backup_dir.glob("*.json"):
        backup.unlink()
    return config


def test_config_loader_initialization(temp_daf_home):
    """Test ConfigLoader initialization."""
    loader = ConfigLoader()

    assert loader.config_dir.exists()
    assert loader.sessions_dir.exists()
    assert loader.config_file == loader.config_dir / "config.json"
    assert loader.sessions_file == loader.config_dir / "sessions.json"


def test_load_config_nonexistent(temp_daf_home):
    """Test loading config when file doesn't exist."""
    loader = ConfigLoader()
    config = loader.load_config()

    assert config is None


def test_save_and_load_config(temp_daf_home):
    """Test saving and loading configuration."""
    loader = ConfigLoader()

    # Create default config
    config = loader.create_default_config()

    assert config is not None
    assert config.jira is not None
    assert config.repos is not None
    assert config.time_tracking is not None

    # Load it back
    loaded_config = loader.load_config()

    assert loaded_config is not None
    assert loaded_config.jira.url == "https://jira.example.com"
    assert len(loaded_config.repos.workspaces) == 1
    assert loaded_config.repos.workspaces[0].path == str(Path.home() / "development")


def test_targeted_preference_updates_preserve_full_config(temp_daf_home):
    """Preference updates must not replace unrelated model-provider data."""
    from devflow.config.models import (
        ModelProviderConfig,
        ModelProviderProfile,
        WorkspaceDefinition,
    )

    loader = ConfigLoader()
    config = loader.create_default_config()
    config.model_provider = ModelProviderConfig(
        default_profile="configured-profile",
        profiles={
            "configured-profile": ModelProviderProfile(
                name="configured-profile",
                provider="custom",
                agent_backend="opencode",
                arguments=["--profile-option", "configured-value"],
            )
        },
    )
    config.repos.workspaces = [
        WorkspaceDefinition(name="default", path="/workspace/default"),
        WorkspaceDefinition(name="ai", path="/workspace/ai"),
    ]
    loader.save_config(config)

    loader.update_last_used_workspace("ai")
    loader.update_last_used_repo("ai", "project-a")

    loaded_config = loader.load_config()
    assert loaded_config.model_provider.default_profile == "configured-profile"
    assert loaded_config.model_provider.profiles["configured-profile"].arguments == [
        "--profile-option",
        "configured-value",
    ]
    assert loaded_config.repos.last_used_workspace == "ai"
    assert loaded_config.prompts.last_used_repo_per_workspace["ai"] == "project-a"


def test_load_config_invalid_json(temp_daf_home):
    """Test loading config with invalid JSON."""
    loader = ConfigLoader()

    # Write invalid JSON
    with open(loader.config_file, "w") as f:
        f.write("{ invalid json }")

    with pytest.raises(ValueError, match="Failed to load config"):
        loader.load_config()


def test_load_sessions_nonexistent(temp_daf_home):
    """Test loading sessions when file doesn't exist."""
    loader = ConfigLoader()
    index = loader.load_sessions()

    assert index is not None
    assert len(index.sessions) == 0


def test_save_and_load_sessions(temp_daf_home):
    """Test saving and loading session index."""
    loader = ConfigLoader()

    # Create session index with some sessions
    index = SessionIndex()
    session = Session(
        name="test-session",        goal="Test goal",
        working_directory="test-dir",
        project_path="/path/to/project",
        ai_agent_session_id="test-uuid-123",
    )
    index.sessions["test-session"] = session

    # Save it
    loader.save_sessions(index)

    # Load it back
    loaded_index = loader.load_sessions()

    assert len(loaded_index.sessions) == 1
    assert "test-session" in loaded_index.sessions
    assert loaded_index.sessions["test-session"].name == "test-session"
    assert loaded_index.sessions["test-session"].goal == "Test goal"


def test_update_sessions_persists_under_shared_index_transaction(temp_daf_home):
    """ConfigLoader exposes a lock-protected session-index update operation."""
    loader = ConfigLoader()

    def add_session(index: SessionIndex) -> None:
        index.add_session(
            Session(
                name="transaction-session",
                goal="Transaction goal",
                working_directory="transaction",
            )
        )

    updated = loader.update_sessions(add_session)

    assert "transaction-session" in updated.sessions
    assert "transaction-session" in loader.load_sessions().sessions


def test_load_sessions_invalid_json(temp_daf_home):
    """Test loading sessions with invalid JSON."""
    loader = ConfigLoader()

    # Write invalid JSON
    with open(loader.sessions_file, "w") as f:
        f.write("{ invalid json }")

    with pytest.raises(ValueError, match="daf maintenance rebuild-index"):
        loader.load_sessions()


def test_get_session_dir(temp_daf_home):
    """Test getting session directory."""
    loader = ConfigLoader()

    session_dir = loader.get_session_dir("my-session")

    assert session_dir.exists()
    assert session_dir == loader.sessions_dir / "my-session"
    assert session_dir.is_dir()


def test_get_session_dir_creates_directory(temp_daf_home):
    """Test that get_session_dir creates directory if it doesn't exist."""
    loader = ConfigLoader()

    session_dir = loader.get_session_dir("new-session")

    assert session_dir.exists()
    assert session_dir.is_dir()


def test_config_loader_custom_dir(tmp_path):
    """Test ConfigLoader with custom directory."""
    custom_dir = tmp_path / "custom-config"

    loader = ConfigLoader(config_dir=custom_dir)

    assert loader.config_dir == custom_dir
    assert custom_dir.exists()
    assert (custom_dir / "sessions").exists()


def test_create_default_config(temp_daf_home):
    """Test creating default configuration."""
    loader = ConfigLoader()

    config = loader.create_default_config()

    assert config is not None
    assert config.jira is not None
    assert config.jira.url == "https://jira.example.com"
    # Default transitions are now included in default config
    assert "on_start" in config.jira.transitions
    assert "on_complete" in config.jira.transitions
    assert config.repos is not None
    assert config.time_tracking is not None

    # Verify it was saved
    assert loader.config_file.exists()

    # When loaded back, patches should be applied
    loaded_config = loader.load_config()
    assert loaded_config.jira.url == "https://jira.example.com"
    assert "on_start" in loaded_config.jira.transitions
    assert "on_complete" in loaded_config.jira.transitions


def test_split_config_preserves_github_start_status_settings(temp_daf_home):
    """GitHub start-status settings survive migration to split configuration."""
    from devflow.config.models import GitHubConfig

    loader = ConfigLoader()
    config = loader.create_default_config()
    config.github = GitHubConfig(
        start_status="Started",
        start_label="status: started",
        add_status_labels=True,
        completion_label="status: review",
    )

    loader.save_config(config)
    loaded_config = loader.load_config()

    assert loaded_config is not None
    assert loaded_config.github is not None
    assert loaded_config.github.start_status == "Started"
    assert loaded_config.github.start_label == "status: started"
    assert loaded_config.github.add_status_labels is True
    assert loaded_config.github.completion_label == "status: review"


def test_default_sync_filters_include_in_progress(temp_daf_home):
    """Test that default sync filters include 'In Progress' status."""
    loader = ConfigLoader()
    config = loader.create_default_config()

    assert config is not None
    assert "sync" in config.jira.filters
    sync_filters = config.jira.filters["sync"]

    # Verify status filter includes all three statuses
    assert "New" in sync_filters.status
    assert "To Do" in sync_filters.status
    assert "In Progress" in sync_filters.status
    assert len(sync_filters.status) == 3


def test_config_persistence(temp_daf_home):
    """Test that config persists across ConfigLoader instances."""
    # Create and save config with first loader
    loader1 = ConfigLoader()
    config1 = loader1.create_default_config()

    # Load with second loader
    loader2 = ConfigLoader()
    config2 = loader2.load_config()

    assert config2 is not None
    assert config2.jira.url == config1.jira.url


def test_sessions_persistence(temp_daf_home):
    """Test that sessions persist across ConfigLoader instances."""
    # Save sessions with first loader
    loader1 = ConfigLoader()
    index1 = SessionIndex()
    session = Session(
        name="persist-test",        goal="Test",
        working_directory="test-dir",
        project_path="/path",
        ai_agent_session_id="uuid-1",
    )
    index1.sessions["persist-test"] = session
    loader1.save_sessions(index1)

    # Load with second loader
    loader2 = ConfigLoader()
    index2 = loader2.load_sessions()

    assert "persist-test" in index2.sessions
    

def test_load_sessions_with_mock_services(temp_daf_home, monkeypatch):
    """Test that sessions load from mock storage when DAF_MOCK_MODE=1."""
    from devflow.config.models import Session

    loader = ConfigLoader()

    # Set environment to enable mock mode
    monkeypatch.setenv("DAF_MOCK_MODE", "1")

    # Save mock session data directly
    from devflow.mocks.persistence import MockDataStore
    store = MockDataStore()
    store.clear_all()

    mock_session_data = {
        "sessions": {
            "mock-session": {
                "name": "mock-session",
                "goal": "Mock test",
                "working_directory": "/path/to/mock",
                "project_path": "/path/to/mock",
                "ai_agent_session_id": "mock-uuid-123",
            }
        }
    }
    store.save_session_index(mock_session_data)

    # Load sessions - should come from mock storage
    index = loader.load_sessions()

    assert "mock-session" in index.sessions
    assert index.sessions["mock-session"].name == "mock-session"


def test_save_sessions_with_mock_services(temp_daf_home, monkeypatch):
    """Test that sessions save to mock storage when DAF_MOCK_MODE=1."""
    from devflow.config.models import SessionIndex, Session

    loader = ConfigLoader()

    # Set environment to enable mock mode
    monkeypatch.setenv("DAF_MOCK_MODE", "1")

    # Create session index
    index = SessionIndex()
    session = Session(
        name="test-mock-session",        goal="Test with mocks",
        working_directory="/test/path",
        project_path="/test/path",
        ai_agent_session_id="test-mock-uuid",
    )
    index.sessions["test-mock-session"] = session

    # Save sessions
    loader.save_sessions(index)

    # Verify saved to mock storage
    from devflow.mocks.persistence import MockDataStore
    store = MockDataStore()
    mock_data = store.load_session_index()

    assert mock_data is not None
    assert "sessions" in mock_data
    assert "test-mock-session" in mock_data["sessions"]
    assert mock_data["sessions"]["test-mock-session"]["name"] == "test-mock-session"


def test_save_config_preserves_none_values(temp_daf_home):
    """Test that save_config preserves fields with None values (PROJ-60465).

    This is a regression test for the bug where exclude_none=True caused
    fields with None values to be deleted from config.json.
    """
    loader = ConfigLoader()
    config = loader.create_default_config()

    # Set pr_template_url to None explicitly
    config.pr_template_url = None

    # Save the config
    loader.save_config(config)

    # Load it back (without patches to verify raw persistence)
    with open(loader.config_file, "r") as f:
        config_json = json.load(f)

    # Verify that pr_template_url exists in JSON with null value
    assert "pr_template_url" in config_json
    assert config_json["pr_template_url"] is None

    # Verify that prompts fields exist with null values
    assert "prompts" in config_json
    # All prompts fields should be present (even if None)
    prompts = config_json["prompts"]
    assert "auto_commit_on_complete" in prompts
    assert "auto_accept_ai_commit_message" in prompts
    assert "auto_create_pr_on_complete" in prompts


def test_pr_template_url_persists_across_save_load(temp_daf_home):
    """Test that pr_template_url persists across multiple save/load cycles (PROJ-60465)."""
    loader = ConfigLoader()
    config = loader.create_default_config()

    # Set pr_template_url to None
    config.pr_template_url = None
    loader.save_config(config)

    # Load it back
    loaded_config = loader.load_config()
    assert loaded_config is not None
    assert loaded_config.pr_template_url is None

    # Modify some other field
    loaded_config.jira.project = "NEW-PROJECT"
    loader.save_config(loaded_config)

    # Load again
    loaded_config2 = loader.load_config()
    assert loaded_config2 is not None
    # pr_template_url should still be None (not deleted)
    assert loaded_config2.pr_template_url is None
    assert loaded_config2.jira.project == "NEW-PROJECT"


def test_prompts_fields_persist_across_save_load(temp_daf_home):
    """Test that prompts.* fields persist across save/load cycles (PROJ-60465)."""
    loader = ConfigLoader()
    config = loader.create_default_config()

    # All prompts fields should default to None or their default values
    config.prompts.auto_commit_on_complete = None
    config.prompts.auto_accept_ai_commit_message = None
    config.prompts.auto_create_pr_on_complete = None

    loader.save_config(config)

    # Load it back
    loaded_config = loader.load_config()
    assert loaded_config is not None

    # Verify all prompts fields are preserved (even if None)
    assert hasattr(loaded_config, "prompts")
    assert hasattr(loaded_config.prompts, "auto_commit_on_complete")
    assert hasattr(loaded_config.prompts, "auto_accept_ai_commit_message")
    assert hasattr(loaded_config.prompts, "auto_create_pr_on_complete")


def test_field_auto_refresh_preserves_optional_fields(temp_daf_home):
    """Test that auto-refresh of JIRA field mappings preserves optional fields (PROJ-60465).

    This simulates the scenario where JIRA field auto-refresh (devflow/cli/main.py:94-101)
    would delete pr_template_url and prompts.* fields.
    """
    loader = ConfigLoader()
    config = loader.create_default_config()

    # Set pr_template_url to a value
    config.pr_template_url = "https://github.com/org/repo/blob/main/PULL_REQUEST_TEMPLATE.md"

    # Set some prompts fields
    config.prompts.auto_commit_on_complete = True
    config.prompts.auto_create_pr_on_complete = False

    loader.save_config(config)

    # Simulate auto-refresh (as in devflow/cli/main.py:87-101)
    # 1. Load config
    config_reloaded = loader.load_config()

    # 2. Modify only field_mappings and timestamp (simulate field discovery)
    config_reloaded.jira.field_mappings = {"test_field": {"id": "customfield_12345"}}
    from datetime import datetime
    config_reloaded.jira.field_cache_timestamp = datetime.now().isoformat()

    # 3. Save config (line 94)
    loader.save_config(config_reloaded)

    # 4. Reload config WITH patches (line 98)
    config_patched = loader.load_config()

    # 5. Save again with patches applied (line 101)
    loader.save_config(config_patched)

    # Verify that pr_template_url and prompts are NOT deleted
    config_final = loader.load_config()
    assert config_final.pr_template_url == "https://github.com/org/repo/blob/main/PULL_REQUEST_TEMPLATE.md"
    assert config_final.prompts.auto_commit_on_complete is True
    assert config_final.prompts.auto_create_pr_on_complete is False


def test_optional_fields_with_none_in_json(temp_daf_home):
    """Test that optional fields with null values in JSON are loaded correctly (PROJ-60465)."""
    loader = ConfigLoader()

    # Create a config JSON with explicit null values
    config_data = {
        "jira": {
            "url": "https://jira.example.com",
            "user": "test-user",
            "project": None,
            "workstream": None,
            "affected_version": None,
            "field_mappings": None,
            "field_cache_timestamp": None,
            "transitions": {
                "on_start": {
                    "from": ["New", "To Do"],
                    "to": "In Progress",
                    "prompt": False
                },
                "on_complete": {
                    "from": ["In Progress"],
                    "to": "",
                    "prompt": True
                }
            },
            "filters": {
                "sync": {
                    "status": ["New", "To Do", "In Progress"],
                    "required_fields": [],
                    "assignee": "currentUser()"
                }
            },
            "comment_visibility_type": "group",
            "comment_visibility_value": "project-team"
        },
        "repos": {
            "workspace": str(Path.home() / "development"),
            "keywords": {}
        },
        "time_tracking": {},
        "pr_template_url": None,
        "mock_services": None,
        "prompts": {
            "auto_commit_on_complete": None,
            "auto_accept_ai_commit_message": None,
            "auto_create_pr_on_complete": None,
            "auto_add_issue_summary": None
        }
    }

    # Write the config
    with open(loader.config_file, "w") as f:
        json.dump(config_data, f, indent=2)

    # Load the config
    config = loader.load_config()

    assert config is not None
    assert config.pr_template_url is None
    assert config.jira.project is None
    assert config.jira.custom_field_defaults is None or config.jira.custom_field_defaults == {}
    assert config.prompts.auto_commit_on_complete is None

    # Save it back
    loader.save_config(config)

    # Load again and verify fields still exist
    config2 = loader.load_config()
    assert config2 is not None
    assert config2.pr_template_url is None


def test_transitions_sourced_from_organization_config(temp_daf_home):
    """Test that transitions are sourced from organization.json in new format.

    This verifies the migration from backends/jira.json to organization.json.
    """
    loader = ConfigLoader()

    # Create new format config files
    backends_dir = loader.config_dir / "backends"
    backends_dir.mkdir(exist_ok=True)

    # Backend config (NO transitions)
    backend_data = {
        "url": "https://test-jira.example.com",
        "field_mappings": None,
        "field_cache_timestamp": None,
        "field_cache_auto_refresh": True,
        "field_cache_max_age_hours": 24,
    }
    with open(backends_dir / "jira.json", "w") as f:
        json.dump(backend_data, f, indent=2)

    # Organization config (WITH transitions)
    org_data = {
        "jira_project": "TEST",
        "transitions": {
            "on_start": {
                "from": ["To Do", "New"],
                "to": "In Progress",
                "prompt": False,
                "on_fail": "warn"
            },
            "on_complete": {
                "from": ["In Progress"],
                "to": "Done",
                "prompt": False,
                "on_fail": "warn"
            }
        },
        "sync_filters": {
            "sync": {
                "status": ["To Do", "In Progress"],
                "required_fields": [],
                "assignee": "currentUser()"
            }
        }
    }
    with open(loader.config_dir / "organization.json", "w") as f:
        json.dump(org_data, f, indent=2)

    # User config (minimal)
    user_data = {
        "backend_config_source": "local",
        "repos": {
            "workspaces": [
                {
                    "name": "primary",
                    "path": str(Path.home() / "development")
                }
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f, indent=2)

    # Load config
    config = loader.load_config()

    # Verify transitions come from organization.json
    assert config is not None
    assert config.jira.transitions is not None
    assert "on_start" in config.jira.transitions
    assert "on_complete" in config.jira.transitions
    assert config.jira.transitions["on_start"].to == "In Progress"
    assert config.jira.transitions["on_complete"].to == "Done"


def test_parent_field_mapping_sourced_from_organization_config(temp_daf_home):
    """Test that parent_field_mapping is sourced from organization.json in new format.

    This verifies the migration from backends/jira.json to organization.json.
    """
    loader = ConfigLoader()

    # Create new format config files
    backends_dir = loader.config_dir / "backends"
    backends_dir.mkdir(exist_ok=True)

    # Backend config (NO parent_field_mapping)
    backend_data = {
        "url": "https://test-jira.example.com",
        "field_mappings": None,
        "field_cache_timestamp": None,
        "field_cache_auto_refresh": True,
        "field_cache_max_age_hours": 24,
    }
    with open(backends_dir / "jira.json", "w") as f:
        json.dump(backend_data, f, indent=2)

    # Organization config (WITH parent_field_mapping)
    org_data = {
        "jira_project": "TEST",
        "parent_field_mapping": {
            "story": "epic_link",
            "task": "epic_link",
            "sub-task": "parent"
        },
        "sync_filters": {
            "sync": {
                "status": ["To Do", "In Progress"],
                "required_fields": [],
                "assignee": "currentUser()"
            }
        }
    }
    with open(loader.config_dir / "organization.json", "w") as f:
        json.dump(org_data, f, indent=2)

    # User config (minimal)
    user_data = {
        "backend_config_source": "local",
        "repos": {
            "workspaces": [
                {
                    "name": "primary",
                    "path": str(Path.home() / "development")
                }
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f, indent=2)

    # Load config
    config = loader.load_config()

    # Verify parent_field_mapping comes from organization.json
    assert config is not None
    assert config.jira.parent_field_mapping is not None
    assert config.jira.parent_field_mapping["story"] == "epic_link"
    assert config.jira.parent_field_mapping["sub-task"] == "parent"


def test_save_new_format_preserves_transitions_in_organization_config(temp_daf_home):
    """Test that saving config preserves transitions in organization.json.

    Verifies that transitions are saved to organization.json, not backends/jira.json.
    """
    loader = ConfigLoader()

    # Create default config
    config = loader.create_default_config()

    # Modify transitions
    config.jira.transitions["on_start"].to = "Working"
    config.jira.transitions["on_complete"].to = "Review"

    # Save config
    loader.save_config(config)

    # Verify backend config does NOT have transitions
    backend_file = loader.config_dir / "backends" / "jira.json"
    with open(backend_file, "r") as f:
        backend_data = json.load(f)
    assert "transitions" not in backend_data

    # Verify organization config HAS transitions
    org_file = loader.config_dir / "organization.json"
    with open(org_file, "r") as f:
        org_data = json.load(f)
    assert "transitions" in org_data
    assert org_data["transitions"]["on_start"]["to"] == "Working"
    assert org_data["transitions"]["on_complete"]["to"] == "Review"


def test_hierarchical_config_source_auto_migration(temp_daf_home):
    """Test auto-migration of hierarchical_config_source from organization.json to config.json.

    This verifies the migration added in v3.0 (#314) which moved hierarchical_config_source
    from organization.json to config.json (repos.hierarchical_config_source) to enable
    better bootstrap workflow.
    """
    loader = ConfigLoader()

    # Create organization config with OLD location (hierarchical_config_source)
    org_data = {
        "jira_project": "TEST",
        "hierarchical_config_source": "file:///Users/test/configs",
        "transitions": {
            "on_start": {
                "from": ["To Do"],
                "to": "In Progress",
                "prompt": False
            }
        }
    }
    org_file = loader.config_dir / "organization.json"
    with open(org_file, "w") as f:
        json.dump(org_data, f, indent=2)

    # Create user config WITHOUT hierarchical_config_source
    user_data = {
        "repos": {
            "workspaces": [
                {"name": "default", "path": str(Path.home() / "development")}
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f, indent=2)

    # Load config - should trigger auto-migration
    config = loader.load_config()

    # Verify hierarchical_config_source was migrated to config.repos.hierarchical_config_source
    assert config is not None
    assert config.repos.hierarchical_config_source == "file:///Users/test/configs"

    # Verify it was saved to config.json
    with open(loader.config_file, "r") as f:
        user_config_data = json.load(f)
    assert "repos" in user_config_data
    assert "hierarchical_config_source" in user_config_data["repos"]
    assert user_config_data["repos"]["hierarchical_config_source"] == "file:///Users/test/configs"

    # Verify it was removed from organization.json
    with open(org_file, "r") as f:
        org_config_data = json.load(f)
    assert "hierarchical_config_source" not in org_config_data

    # Verify other organization.json fields are preserved
    assert org_config_data["jira_project"] == "TEST"
    assert "transitions" in org_config_data


def test_hierarchical_config_source_no_migration_if_already_in_new_location(temp_daf_home):
    """Test that migration is skipped if hierarchical_config_source is already in config.json."""
    loader = ConfigLoader()

    # Create organization config with OLD location
    org_data = {
        "jira_project": "TEST",
        "hierarchical_config_source": "file:///Users/test/old-configs"
    }
    org_file = loader.config_dir / "organization.json"
    with open(org_file, "w") as f:
        json.dump(org_data, f, indent=2)

    # Create user config WITH hierarchical_config_source (new location)
    user_data = {
        "repos": {
            "workspaces": [
                {"name": "default", "path": str(Path.home() / "development")}
            ],
            "hierarchical_config_source": "file:///Users/test/new-configs"
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f, indent=2)

    # Load config
    config = loader.load_config()

    # Verify the NEW location is used (not migrated from old location)
    assert config is not None
    assert config.repos.hierarchical_config_source == "file:///Users/test/new-configs"

    # Verify organization.json is NOT modified (old value still there)
    with open(org_file, "r") as f:
        org_config_data = json.load(f)
    assert "hierarchical_config_source" in org_config_data
    assert org_config_data["hierarchical_config_source"] == "file:///Users/test/old-configs"


def test_save_agent_backend_to_user_config_not_enterprise(temp_daf_home):
    """Test that TUI saves agent_backend to config.json, not enterprise.json.

    Regression test for issue #412: agent_backend was incorrectly written to
    enterprise.json instead of config.json when changed via TUI.
    """
    loader = ConfigLoader()
    config = loader.create_default_config()

    config.agent_backend = "opencode"
    loader.save_config(config)

    # agent_backend should be in config.json (user config)
    with open(loader.config_file, "r") as f:
        user_data = json.load(f)
    assert user_data.get("agent_backend") == "opencode"

    # enterprise.json should NOT have agent_backend set
    enterprise_file = loader.config_dir / "enterprise.json"
    with open(enterprise_file, "r") as f:
        enterprise_data = json.load(f)
    assert enterprise_data.get("agent_backend") is None


def test_new_format_preserves_agent_skill_configuration(temp_daf_home):
    """Persist multi-agent skill settings across split-format saves and loads."""
    from devflow.config.models import AgentConfig

    loader = ConfigLoader()
    config = loader.create_default_config()
    config.agent = AgentConfig(enabled_agents=["claude", "codex"], install_level="both")
    loader.save_config(config)

    loaded_config = loader.load_config()

    assert loaded_config.agent.enabled_agents == ["claude", "codex"]
    assert loaded_config.agent.install_level == "both"

    with open(loader.config_file, "r") as f:
        user_data = json.load(f)
    assert user_data["agent"]["enabled_agents"] == ["claude", "codex"]
    assert user_data["agent"]["install_level"] == "both"


def test_save_preserves_enterprise_agent_backend(temp_daf_home):
    """Test that saving config preserves existing enterprise agent_backend.

    When enterprise.json already has agent_backend set by an admin,
    a user saving via TUI should not overwrite it.
    """
    loader = ConfigLoader()

    # Simulate enterprise admin setting agent_backend
    enterprise_file = loader.config_dir / "enterprise.json"
    with open(enterprise_file, "w") as f:
        json.dump({"agent_backend": "claude"}, f)

    config = loader.create_default_config()
    config.agent_backend = "opencode"
    loader.save_config(config)

    # enterprise.json should still have admin's value
    with open(enterprise_file, "r") as f:
        enterprise_data = json.load(f)
    assert enterprise_data.get("agent_backend") == "claude"

    # When enterprise enforces, user config should NOT store agent_backend
    with open(loader.config_file, "r") as f:
        user_data = json.load(f)
    assert user_data.get("agent_backend") is None


def test_save_preserves_enterprise_backend_overrides(temp_daf_home):
    """Test that saving config preserves existing enterprise backend_overrides."""
    loader = ConfigLoader()

    enterprise_file = loader.config_dir / "enterprise.json"
    overrides = {"field_mappings": {"components": {"required_for": ["Bug", "Story"]}}}
    with open(enterprise_file, "w") as f:
        json.dump({"agent_backend": "claude", "backend_overrides": overrides}, f)

    config = loader.create_default_config()
    loader.save_config(config)

    with open(enterprise_file, "r") as f:
        enterprise_data = json.load(f)
    assert enterprise_data.get("backend_overrides") == overrides


def test_agent_backend_merge_hierarchy(temp_daf_home):
    """Test agent_backend merge: Enterprise > Team > User > default.

    Verifies config hierarchy for agent_backend follows the correct priority.
    """
    loader = ConfigLoader()

    # Set user config with agent_backend = "opencode"
    user_data = {
        "agent_backend": "opencode",
        "repos": {
            "workspaces": [
                {"name": "default", "path": str(Path.home() / "development")}
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f)

    config = loader.load_config()
    assert config is not None
    assert config.agent_backend == "opencode"


def test_agent_backend_enterprise_overrides_user(temp_daf_home):
    """Test that enterprise agent_backend overrides user's choice."""
    loader = ConfigLoader()

    # User wants opencode
    user_data = {
        "agent_backend": "opencode",
        "repos": {
            "workspaces": [
                {"name": "default", "path": str(Path.home() / "development")}
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f)

    # Enterprise enforces claude
    enterprise_file = loader.config_dir / "enterprise.json"
    with open(enterprise_file, "w") as f:
        json.dump({"agent_backend": "claude"}, f)

    config = loader.load_config()
    assert config is not None
    assert config.agent_backend == "claude"


def test_split_save_backs_up_every_existing_configuration_file(temp_daf_home):
    """A split save snapshots each file before replacing any file."""
    loader = ConfigLoader()
    config = _create_split_config(loader)

    original_contents = {}
    for path in loader._configuration_file_paths():
        content = {"sentinel": path.relative_to(loader.config_dir).as_posix()}
        path.write_text(json.dumps(content), encoding="utf-8")
        original_contents[path] = content

    backup_path = loader.save_config(config)

    assert backup_path is not None
    assert backup_path.name.startswith("config-")
    backups = list(loader.backup_dir.glob("*.json"))
    assert len(backups) == len(loader._configuration_file_paths())

    for path, content in original_contents.items():
        relative = path.relative_to(loader.config_dir)
        stem = "-".join(relative.with_suffix("").parts)
        matching = list(loader.backup_dir.glob(f"{stem}-*.json"))
        assert len(matching) == 1
        assert json.loads(matching[0].read_text(encoding="utf-8")) == content


def test_config_backup_names_are_unique_for_same_second_saves(temp_daf_home):
    """Multiple saves in one second must not overwrite their backups."""
    loader = ConfigLoader()
    config = _create_split_config(loader)

    loader.save_config(config)
    loader.save_config(config)

    config_backups = list(loader.backup_dir.glob("config-*.json"))
    assert len(config_backups) == 2
    assert len({path.name for path in config_backups}) == 2


def test_failed_split_save_restores_the_complete_previous_configuration(
    temp_daf_home, monkeypatch
):
    """A failure midway through a split save rolls every file back."""
    loader = ConfigLoader()
    config = _create_split_config(loader)
    before = {
        path: path.read_bytes() for path in loader._configuration_file_paths()
    }

    original_write = loader._atomic_write_json
    write_count = 0

    def fail_on_second_file_write(path, data):
        nonlocal write_count
        write_count += 1
        if write_count == 3:
            raise OSError("injected configuration write failure")
        original_write(path, data)

    monkeypatch.setattr(loader, "_atomic_write_json", fail_on_second_file_write)
    config.repos.last_used_workspace = "secondary"

    with pytest.raises(OSError, match="injected configuration write failure"):
        loader.save_config(config)

    assert write_count == 3
    for path, content in before.items():
        assert path.read_bytes() == content
    assert list(loader.config_dir.glob(".*.tmp")) == []
    assert len(list(loader.backup_dir.glob("*.json"))) == 5
    assert not loader._config_transaction_file.exists()


def test_next_loader_recovers_after_transaction_completion_is_interrupted(
    temp_daf_home, monkeypatch
):
    """A durable journal restores the prior snapshot after a process interruption."""
    loader = ConfigLoader()
    config = _create_split_config(loader)
    before = {
        path: path.read_bytes() for path in loader._configuration_file_paths()
    }

    def leave_journal_in_place():
        raise OSError("injected interruption after replacement")

    monkeypatch.setattr(loader, "_remove_transaction_journal", leave_journal_in_place)
    config.repos.last_used_workspace = "secondary"
    with pytest.raises(OSError, match="injected interruption"):
        loader.save_config(config)

    recovered_loader = ConfigLoader(config_dir=loader.config_dir)
    for path, content in before.items():
        assert path.read_bytes() == content
    assert not recovered_loader._config_transaction_file.exists()


def test_targeted_preference_update_uses_central_backup_and_atomic_write(temp_daf_home):
    """Targeted user-config updates use the same safe persistence path."""
    loader = ConfigLoader()
    _create_split_config(loader)
    original = loader.config_file.read_bytes()

    loader.update_last_used_workspace("secondary")

    config_backups = list(loader.backup_dir.glob("config-*.json"))
    assert len(config_backups) == 1
    assert config_backups[0].read_bytes() == original
    updated = json.loads(loader.config_file.read_text(encoding="utf-8"))
    assert updated["repos"]["last_used_workspace"] == "secondary"


def test_split_migration_uses_central_backup_directory(temp_daf_home):
    """Legacy-to-split migration keeps its recoverable copy with other backups."""
    loader = ConfigLoader()
    config = loader.create_default_config()
    legacy_contents = loader.config_file.read_bytes()

    loader.save_config(config)

    config_backups = list(loader.backup_dir.glob("config-*.json"))
    assert len(config_backups) == 1
    assert config_backups[0].read_bytes() == legacy_contents
    assert not (loader.config_dir / ".deprecated").exists()


def test_configuration_lock_serializes_concurrent_writers(temp_daf_home):
    """The config lock prevents a second writer entering a save transaction."""
    loader = ConfigLoader()
    entered = threading.Event()
    waiter_started = threading.Event()
    release = threading.Event()
    acquired = threading.Event()

    def hold_lock():
        with loader._configuration_lock():
            entered.set()
            release.wait(timeout=5)

    def wait_for_lock():
        waiter_started.set()
        with loader._configuration_lock():
            acquired.set()

    holder = threading.Thread(target=hold_lock)
    waiter = threading.Thread(target=wait_for_lock)
    holder.start()
    assert entered.wait(timeout=5)
    waiter.start()
    assert waiter_started.wait(timeout=5)
    time.sleep(0.05)
    assert not acquired.is_set()
    release.set()
    assert acquired.wait(timeout=5)
    holder.join(timeout=5)
    waiter.join(timeout=5)


def test_backup_retention_uses_backup_creation_time(temp_daf_home):
    """An old source file still receives a fresh retained backup."""
    loader = ConfigLoader()
    config = _create_split_config(loader)
    old_timestamp = time.time() - (loader.CONFIG_BACKUP_RETENTION_DAYS + 1) * 86400
    os.utime(loader.config_file, (old_timestamp, old_timestamp))

    loader.save_config(config)

    assert len(list(loader.backup_dir.glob("config-*.json"))) == 1


def test_config_backup_cleanup_has_explicit_retention_behavior(temp_daf_home):
    """Managed backups can be cleaned using the documented retention window."""
    loader = ConfigLoader()
    config = _create_split_config(loader)
    loader.save_config(config)

    assert list(loader.backup_dir.glob("*.json"))
    loader._cleanup_old_backups(days=0)
    assert list(loader.backup_dir.glob("*.json")) == []


def test_agent_backend_defaults_to_claude(temp_daf_home):
    """Test that agent_backend defaults to 'claude' when not set anywhere."""
    loader = ConfigLoader()

    user_data = {
        "repos": {
            "workspaces": [
                {"name": "default", "path": str(Path.home() / "development")}
            ]
        }
    }
    with open(loader.config_file, "w") as f:
        json.dump(user_data, f)

    config = loader.load_config()
    assert config is not None
    assert config.agent_backend == "claude"
