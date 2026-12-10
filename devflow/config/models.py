"""Configuration models for DevAIFlow."""

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Union, cast

from pydantic import BaseModel, Field, field_validator, model_validator


class JiraTransitionConfig(BaseModel):
    """Configuration for issue tracker ticket transitions."""

    from_status: List[str] = Field(alias="from", default=["New", "To Do"])
    to: str = ""  # Target status for automatic transitions (when prompt=False)
    prompt: bool = False
    on_fail: str = "warn"
    options: Optional[List[str]] = None  # Deprecated - transitions now fetched dynamically from JIRA API


class JiraFiltersConfig(BaseModel):
    """Configuration for issue tracker ticket filters."""

    status: List[str] = ["New", "To Do", "In Progress"]
    required_fields: Union[List[str], Dict[str, List[str]]] = Field(default_factory=dict)
    assignee: str = "currentUser()"

    def get_required_fields_for_type(self, issue_type: str) -> List[str]:
        """Get required fields for a specific issue type.

        Args:
            issue_type: The JIRA issue type (e.g., "Bug", "Story", "Task")

        Returns:
            List of required field names for the given issue type.
            If required_fields is a list (old format), returns that list for all types.
            If required_fields is a dict (new format), returns the list for the specific type.
            Returns empty list if type not specified in dict format.
        """
        if isinstance(self.required_fields, list):
            # Old format: same required fields for all types
            return self.required_fields
        else:
            # New format: type-specific required fields
            return self.required_fields.get(issue_type, [])


class GitHubFiltersConfig(BaseModel):
    """Configuration for GitHub/GitLab issue filters.

    Used for sync and feature orchestration to filter issues.
    """

    status: List[str] = ["open"]
    assignee: str = "@me"  # GitHub username or "@me" for current user
    required_fields: List[str] = Field(default_factory=lambda: ["assignee"])  # Fields that must be present (e.g., ["assignee", "milestone"])

    def get_required_fields_for_type(self, issue_type: str) -> List[str]:
        """Get required fields for a specific issue type.

        GitHub/GitLab don't have type-specific required fields like JIRA,
        so this returns the same list for all types.

        Args:
            issue_type: Issue type (ignored for GitHub/GitLab)

        Returns:
            List of required field names
        """
        return self.required_fields


class JiraBackendConfig(BaseModel):
    """JIRA backend-specific configuration (backends/jira.json).

    Contains JIRA instance settings and API metadata discovered from JIRA
    (URL, field mappings from API, field cache settings).

    Note: Organization workflow policies (transitions, parent_field_mapping)
    are now stored in OrganizationConfig, not here.
    """

    url: str
    field_mappings: Optional[Dict[str, Dict[str, Any]]] = None  # Cached field mappings (creation fields only)
    field_cache_timestamp: Optional[str] = None  # ISO timestamp of last field discovery
    field_cache_auto_refresh: bool = True  # Auto-refresh field mappings when stale
    field_cache_max_age_hours: int = 24  # Maximum age in hours before cache is stale (default: 24h)


class GitHubBackendConfig(BaseModel):
    """GitHub backend-specific configuration (backends/github.json).

    Contains GitHub instance settings and API configuration.
    Unlike JIRA, GitHub uses convention-based labels instead of custom fields.
    """

    api_url: str = "https://api.github.com"  # GitHub API URL (default: public GitHub, can be GitHub Enterprise)
    default_labels: List[str] = Field(default_factory=list)  # Default labels to add to all created issues
    label_conventions: Optional[Dict[str, str]] = None  # Custom label conventions (e.g., {"bug": "type:bug", "priority_high": "priority:high"})


class ModelProviderProfile(BaseModel):
    """Configuration profile for an AI model provider.

    A profile is the complete user-facing selection: it identifies the model
    provider, the agent/IDE adapter that consumes it, credentials, an optional
    local API URL, and command-specific model choices.
    """

    name: str = Field(description="Profile name (e.g., 'vertex', 'llama-cpp', 'openrouter')")
    provider: Optional[str] = Field(
        default=None,
        description="Provider identifier (e.g., anthropic, vertex, openrouter, llama-cpp, ollama, mlx)",
    )
    agent_backend: str = Field(
        default="claude",
        description=(
            "Agent/IDE adapter used with this profile (for example claude, codex, "
            "ollama, opencode, kilo, or pi)"
        ),
    )
    base_url: Optional[str] = Field(
        default=None,
        description="API URL for local providers; retained as the legacy config key",
    )
    auth_token: Optional[str] = Field(default=None, description="ANTHROPIC_AUTH_TOKEN override (e.g., 'llama-cpp' for llama.cpp, API key for cloud)")
    api_key: Optional[str] = Field(default=None, description="ANTHROPIC_API_KEY override (empty string '' to disable)")
    model_name: Optional[str] = Field(default=None, description="Default model for claude --model flag (e.g., 'devstral-small-2', 'kimi-k2.5:cloud')")
    models: Dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Command-specific models. Keys may be new, open, git_new, jira_new, "
            "investigation, commit_message, or pr_template"
        ),
    )
    reasoning_efforts: Dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Optional reasoning strength per command, such as low, medium, high, or max"
        ),
    )
    reasoning_effort: Optional[str] = Field(
        default=None,
        description="Default reasoning strength for session commands when supported",
    )
    utility_reasoning_effort: Optional[str] = Field(
        default=None,
        description="Default reasoning strength for commit-message and PR-template utilities",
    )
    commit_message_model: Optional[str] = Field(
        default=None,
        description="Model used to generate commit messages",
    )
    pr_template_model: Optional[str] = Field(
        default=None,
        description="Model used to generate PR/MR templates",
    )
    use_vertex: bool = Field(default=False, description="Set CLAUDE_CODE_USE_VERTEX=1 for Google Vertex AI")
    vertex_project_id: Optional[str] = Field(default=None, description="ANTHROPIC_VERTEX_PROJECT_ID for Vertex AI")
    vertex_region: Optional[str] = Field(default=None, description="ANTHROPIC_VERTEX_REGION for Vertex AI (e.g., 'us-east5')")
    env_vars: Dict[str, str] = Field(default_factory=dict, description="Additional environment variables")
    arguments: List[str] = Field(
        default_factory=list,
        description=(
            "Additional adapter command-line arguments as argv tokens. Each list entry is "
            "passed as one token without shell parsing."
        ),
    )

    @field_validator("arguments", mode="before")
    @classmethod
    def validate_arguments(cls, value: Any) -> List[str]:
        """Require profile arguments to be a list of string argv tokens."""
        if value is None:
            return []
        if not isinstance(value, list) or any(not isinstance(argument, str) for argument in value):
            raise ValueError("arguments must be a list of string argv tokens")
        return value

    # Cost tracking fields (for enterprise budget management)
    cost_per_million_input_tokens: Optional[float] = Field(default=None, description="Estimated cost per million input tokens in USD (e.g., 3.00 for Claude Sonnet)")
    cost_per_million_output_tokens: Optional[float] = Field(default=None, description="Estimated cost per million output tokens in USD (e.g., 15.00 for Claude Sonnet)")
    monthly_budget_usd: Optional[float] = Field(default=None, description="Monthly budget limit in USD (optional, for budget alerts)")
    cost_center: Optional[str] = Field(default=None, description="Cost center or department code for accounting (e.g., 'ENG-PLATFORM')")

    @model_validator(mode="before")
    @classmethod
    def accept_api_url_alias(cls, values: Any) -> Any:
        """Accept the clearer ``api_url`` spelling in new configuration files."""
        if isinstance(values, dict) and values.get("api_url") and not values.get("base_url"):
            values = dict(values)
            values["base_url"] = values["api_url"]
        if isinstance(values, dict) and not values.get("agent_backend"):
            values = dict(values)
            provider = str(values.get("provider") or values.get("name") or "").strip().lower()
            values["agent_backend"] = {
                "codex": "codex",
                "openai": "codex",
                "ollama": "ollama",
                "pi": "pi",
                "kilo": "kilo",
                "kilocode": "kilo",
            }.get(provider, "claude")
        return values

    @model_validator(mode="after")
    def validate_local_provider_url(self) -> "ModelProviderProfile":
        """Require an API URL when a profile explicitly identifies a local provider."""
        local_providers = {"llama.cpp", "llama-cpp", "llamacpp", "ollama", "mlx", "mlx-lm"}
        provider_name = (self.provider or self.name or "").strip().lower()
        if provider_name in local_providers and not self.base_url:
            raise ValueError(f"api_url/base_url is required for local provider '{self.provider}'")
        return self

    @property
    def api_url(self) -> Optional[str]:
        """Return the API URL using the preferred terminology."""
        return self.base_url


class ModelProviderConfig(BaseModel):
    """Model provider configuration for alternative AI providers.

    Supports multiple named profiles that can be switched via:
    - Environment variable: MODEL_PROVIDER_PROFILE=profile-name
    - Config setting: default_profile
    - CLI flag: --model-profile profile-name
    """

    default_profile: str = Field(default="anthropic", description="Default profile to use")
    profiles: Dict[str, ModelProviderProfile] = Field(default_factory=dict, description="Named provider profiles")

    @model_validator(mode="before")
    @classmethod
    def accept_default_provider_alias(cls, values: Any) -> Any:
        """Accept ``default_provider`` as an alias for ``default_profile``."""
        if isinstance(values, dict) and values.get("default_provider") and not values.get("default_profile"):
            values = dict(values)
            values["default_profile"] = values["default_provider"]
        return values

    @property
    def default_provider(self) -> str:
        """Return the selected default provider profile."""
        return self.default_profile

    @default_provider.setter
    def default_provider(self, value: str) -> None:
        self.default_profile = value


class OllamaConfig(BaseModel):
    """Ollama configuration for local model support.

    Ollama provides the simplest way to use local models with Claude Code
    via the `ollama launch claude` command.

    Model selection priority:
    1. default_model (from this config)
    2. OLLAMA_MODEL environment variable
    3. Ollama's default from ~/.ollama/config.json
    """

    default_model: Optional[str] = Field(
        default=None,
        description="Default Ollama model to use (e.g., 'qwen3-coder', 'llama3.3')"
    )


class AgentModelConfig(BaseModel):
    """Model and reasoning settings for one AI agent backend."""

    session_model: Optional[str] = None
    utility_model: Optional[str] = None
    models: Dict[str, str] = Field(default_factory=dict)
    command_models: Dict[str, str] = Field(default_factory=dict)
    reasoning_effort: Optional[str] = None
    utility_reasoning_effort: Optional[str] = None


class EnterpriseConfig(BaseModel):
    """Enterprise-wide configuration (enterprise.json).

    Contains company/enterprise-level settings that apply across
    all organizations and projects (AI backend enforcement, backend overrides).
    """

    agent_backend: Optional[str] = None  # AI agent backend enforced by enterprise (e.g., "claude", "github-copilot")
    backend_overrides: Optional[Dict[str, Any]] = None  # Override any fields from backend configs (backends/*.json). Example: {"field_mappings": {"components": {"required_for": ["Bug", "Story"]}}}
    jira_issue_templates: Optional[Dict[str, str]] = None  # Default issue templates for different issue types (e.g., {"Bug": "...", "Story": "...", "Task": "...", "Epic": "...", "Spike": "..."})
    github_issue_types: Optional[List[str]] = None  # Allowed GitHub/GitLab issue types (e.g., ["bug", "enhancement", "task", "spike", "epic", "story"])
    model_provider: Optional[ModelProviderConfig] = None  # Model provider configuration enforced by enterprise (can enforce alternative model providers)
    concurrency_mode: Optional[str] = None  # Enforce concurrency mode: "strict" | "analyze" | "permissive"
    agent_models: Optional[Dict[str, "AgentModelConfig"]] = None


class OrganizationConfig(BaseModel):
    """Organization/Project-specific configuration (organization.json).

    Contains organization or project-specific settings that should be
    shared across teams (project key, workflow policies, sync filters).
    Supports both JIRA and GitHub backends.
    """

    # JIRA-specific fields
    jira_project: Optional[str] = None  # JIRA project key (e.g., "PROJ")
    transitions: Dict[str, JiraTransitionConfig] = Field(default_factory=dict)  # Organization workflow transition policies
    parent_field_mapping: Optional[Dict[str, str]] = None  # Organization issue hierarchy policy - maps issue types to parent field names (e.g., {"story": "epic_link", "sub-task": "parent"})
    sync_filters: Dict[str, JiraFiltersConfig] = Field(default_factory=dict)  # Renamed from 'filters'
    status_grouping_field: Optional[str] = None  # Field to group by in status dashboard (e.g., "sprint", "iteration", "release") - None means no grouping
    status_totals_field: Optional[str] = None  # Field to sum for totals in status dashboard (e.g., "points", "story_points", "effort") - None means no totals
    # DEPRECATED: hierarchical_config_source moved to RepoConfig (user config) for better bootstrap workflow
    # This field is kept for backward compatibility and auto-migration
    hierarchical_config_source: Optional[str] = None  # DEPRECATED - use config.repos.hierarchical_config_source instead
    jira_issue_templates: Optional[Dict[str, str]] = None  # Issue templates for different issue types (e.g., {"Bug": "...", "Story": "...", "Task": "...", "Epic": "...", "Spike": "..."})

    # GitHub-specific fields
    github_repository: Optional[str] = None  # GitHub repository in owner/repo format (e.g., "ansible-saas/devaiflow")
    github_auto_close_on_complete: bool = False  # Auto-close GitHub issues when session completes
    github_default_labels: List[str] = Field(default_factory=list)  # Organization-level default labels for GitHub issues
    github_start_status: Optional[str] = "In progress"  # Native start status
    github_start_label: Optional[str] = "status: in-progress"  # Compatibility start label
    github_add_status_labels: Optional[bool] = False  # Enable compatibility labels
    github_completion_label: Optional[str] = "status: in-review"  # Completion label
    github_issue_templates: Optional[Dict[str, str]] = None  # Issue templates for different issue types (e.g., {"Bug": "...", "Story": "..."})
    github_issue_types: Optional[List[str]] = None  # Override enterprise-level GitHub/GitLab issue types (e.g., ["bug", "enhancement", "documentation"])

    # Model provider configuration
    model_provider: Optional[ModelProviderConfig] = None  # Organization-level model provider configuration (project-specific profiles)
    agent_models: Optional[Dict[str, AgentModelConfig]] = None


class TeamConfig(BaseModel):
    """Team-specific configuration (team.json).

    Contains team-specific settings that may vary between teams
    (custom field defaults, comment visibility, time tracking preferences).
    Supports both JIRA and GitHub backends.
    """

    # JIRA-specific fields
    jira_custom_field_defaults: Optional[Dict[str, Any]] = None  # Default values for custom fields (e.g., {"workstream": "Platform"})
    jira_system_field_defaults: Optional[Dict[str, Any]] = None  # Default values for JIRA system fields (e.g., {"components": ["ansible-saas"], "labels": ["backend"]})
    time_tracking_enabled: bool = True  # Team-wide time tracking preference
    jira_comment_visibility_type: Optional[str] = None  # Comment visibility type: 'group' or 'role'
    jira_comment_visibility_value: Optional[str] = None  # Comment visibility value (group/role name)
    agent_backend: Optional[str] = None  # AI agent backend enforced by team (e.g., "claude", "github-copilot")
    jira_issue_templates: Optional[Dict[str, str]] = None  # Team-specific issue template overrides (e.g., {"Bug": "...", "Story": "..."})

    # GitHub-specific fields
    github_default_labels: List[str] = Field(default_factory=list)  # Team-level default labels for GitHub issues
    agent_models: Optional[Dict[str, AgentModelConfig]] = None
    concurrency_mode: Optional[str] = None  # Team-level concurrency mode override: "strict" | "analyze" | "permissive"
    github_issue_templates: Optional[Dict[str, str]] = None  # Team-specific GitHub issue template overrides (e.g., {"Bug": "...", "Story": "..."})

    # Model provider configuration
    model_provider: Optional[ModelProviderConfig] = None  # Team-level model provider configuration (can customize model selection)


class JiraConfig(BaseModel):
    """JIRA integration configuration (merged view from backend/org/team configs).

    This is the unified configuration model that combines data from:
    - JiraBackendConfig (backends/jira.json)
    - OrganizationConfig (organization.json)
    - TeamConfig (team.json)

    Used for backward compatibility with existing code.
    """

    url: str
    transitions: Dict[str, JiraTransitionConfig]
    time_tracking: bool = True
    filters: Dict[str, JiraFiltersConfig] = Field(default_factory=dict)
    project: Optional[str] = None  # JIRA project key (e.g., "PROJ")
    custom_field_defaults: Optional[Dict[str, Any]] = None  # Default values for custom fields (e.g., {"workstream": "Platform", "affected_version": "v1.0"})
    system_field_defaults: Optional[Dict[str, Any]] = None  # Default values for JIRA system fields (e.g., {"components": ["ansible-saas"], "labels": ["backend"]})
    affected_version: Optional[str] = None  # Default affected version for bugs (e.g., "v1.0.0")
    field_mappings: Optional[Dict[str, Dict[str, Any]]] = None  # Cached field mappings (creation fields only)
    field_cache_timestamp: Optional[str] = None  # ISO timestamp of last field discovery
    field_cache_auto_refresh: bool = True  # Auto-refresh field mappings when stale
    field_cache_max_age_hours: int = 24  # Maximum age in hours before cache is stale (default: 24h)
    comment_visibility_type: Optional[str] = None  # Comment visibility type: 'group' or 'role'
    comment_visibility_value: Optional[str] = None  # Comment visibility value (group/role name)
    parent_field_mapping: Optional[Dict[str, str]] = None  # Maps issue types to parent field names (e.g., {"story": "epic_link", "sub-task": "parent"})
    issue_templates: Optional[Dict[str, str]] = None  # Issue templates for different issue types (e.g., {"Bug": "...", "Story": "...", "Task": "...", "Epic": "...", "Spike": "..."})


class GitHubConfig(BaseModel):
    """GitHub integration configuration (merged view from backend/org/team configs).

    This is the unified configuration model that combines data from:
    - GitHubBackendConfig (backends/github.json)
    - OrganizationConfig (organization.json)
    - TeamConfig (team.json)

    Unlike JIRA, GitHub uses convention-based labels instead of custom fields.
    """

    api_url: str = "https://api.github.com"  # GitHub API URL
    repository: Optional[str] = None  # GitHub repository in owner/repo format (e.g., "ansible-saas/devaiflow")
    default_labels: List[str] = Field(default_factory=list)  # Merged default labels from all config levels
    auto_close_on_complete: bool = False  # Auto-close issues when session completes
    add_status_labels: bool = False  # Add status labels (status: in-progress, status: in-review) when starting/completing sessions
    start_status: Optional[str] = "In progress"  # Native start status
    start_label: Optional[str] = "status: in-progress"  # Compatibility start label
    completion_label: str = "status: in-review"  # Label to add when completing a session (only if add_status_labels=true)
    label_conventions: Optional[Dict[str, str]] = None  # Custom label conventions (e.g., {"bug": "type:bug", "priority_high": "priority:high"})
    issue_templates: Optional[Dict[str, str]] = None  # Issue templates for different issue types (e.g., {"Bug": "...", "Story": "..."})
    issue_types: List[str] = Field(default_factory=lambda: ["bug", "enhancement", "task", "spike", "epic"])  # Allowed issue types from configuration hierarchy
    filters: Dict[str, GitHubFiltersConfig] = Field(default_factory=dict)  # Issue filters (e.g., {"sync": GitHubFiltersConfig(...)})


class GitLabConfig(BaseModel):
    """GitLab integration configuration (merged view from backend/org/team configs).

    This is the unified configuration model that combines data from:
    - GitLabBackendConfig (backends/gitlab.json)
    - OrganizationConfig (organization.json)
    - TeamConfig (team.json)

    Like GitHub, GitLab uses convention-based labels instead of custom fields.
    """

    api_url: str = "https://gitlab.com/api/v4"  # GitLab API URL
    repository: Optional[str] = None  # GitLab repository in group/project format (e.g., "my-group/my-project")
    default_labels: List[str] = Field(default_factory=list)  # Merged default labels from all config levels
    auto_close_on_complete: bool = False  # Auto-close issues when session completes
    add_status_labels: bool = False  # Add status labels (status: in-progress, status: in-review) when starting/completing sessions
    completion_label: str = "status: in-review"  # Label to add when completing a session (only if add_status_labels=true)
    label_conventions: Optional[Dict[str, str]] = None  # Custom label conventions (e.g., {"bug": "type:bug", "priority_high": "priority:high"})
    issue_templates: Optional[Dict[str, str]] = None  # Issue templates for different issue types (e.g., {"Bug": "...", "Story": "..."})
    issue_types: List[str] = Field(default_factory=lambda: ["bug", "enhancement", "task", "spike", "epic"])  # Allowed issue types from configuration hierarchy
    filters: Dict[str, GitHubFiltersConfig] = Field(default_factory=dict)  # Issue filters (e.g., {"sync": GitHubFiltersConfig(...)})


class RepoDetectionConfig(BaseModel):
    """Repository detection configuration."""

    method: str = "keyword_match"
    fallback: str = "prompt"


class WorkspaceDefinition(BaseModel):
    """Definition for a named workspace directory.

    Workspaces allow managing multiple repository locations for concurrent
    multi-branch development or product/feature grouping (like VSCode workspaces).
    """

    name: str = Field(description="Unique workspace name (e.g., 'primary', 'product-a', 'feat-caching')")
    path: str = Field(description="Absolute or home-relative path to workspace directory")

    @field_validator('path')
    @classmethod
    def expand_path(cls, v: str) -> str:
        """Expand ~ and environment variables in path."""
        from pathlib import Path
        return str(Path(v).expanduser())


class RepoConfig(BaseModel):
    """Repository configuration."""

    workspaces: List[WorkspaceDefinition] = Field(default_factory=list)
    last_used_workspace: Optional[str] = None  # Name of last used workspace
    detection: RepoDetectionConfig = Field(default_factory=RepoDetectionConfig)
    keywords: Dict[str, List[str]] = Field(default_factory=dict)
    hierarchical_config_source: Optional[str] = None  # URL or path to hierarchical config files repository root (ENTERPRISE.md, ORGANIZATION.md, TEAM.md, USER.md). Supports file://, http://, https://. Example: "https://github.com/ansible-saas/devflow-for-red-hatters" or "file:///path/to/configs" or "/path/to/configs" (plain path)

    def get_workspace_by_name(self, name: str) -> Optional[WorkspaceDefinition]:
        """Get a workspace by name.

        Args:
            name: Workspace name to find

        Returns:
            WorkspaceDefinition or None if not found
        """
        for workspace in self.workspaces:
            if workspace.name == name:
                return workspace
        return None

    def get_default_workspace_path(self) -> Optional[str]:
        """Get the last used workspace path.

        Returns:
            Workspace path string or None if no last used workspace is set
        """
        if self.last_used_workspace:
            workspace = self.get_workspace_by_name(self.last_used_workspace)
            if workspace:
                return workspace.path
        return None


class TimeTrackingConfig(BaseModel):
    """Time tracking configuration."""

    auto_start: bool = True
    auto_pause_after: Optional[str] = "30m"
    reminder_interval: Optional[str] = "2h"


class CloneRetentionConfig(BaseModel):
    """Limits for reproducible managed clones; zero disables each limit independently."""

    max_idle_days: int = Field(default=30, ge=0, strict=True)
    max_size_mb: int = Field(default=10240, ge=0, strict=True)


class ConcurrencyConfig(BaseModel):
    """Concurrent session conflict detection configuration."""

    mode: str = "strict"  # "strict" | "analyze" | "permissive"
    auto_clone_path: Optional[str] = None  # Override clone base dir (default: XDG cache)
    cleanup_on_complete: bool = False  # Explicit opt-in; existing saved values are respected

    @field_validator('mode')
    @classmethod
    def validate_mode(cls, v: str) -> str:
        valid_modes = ['strict', 'analyze', 'permissive']
        if v not in valid_modes:
            raise ValueError(f"concurrency.mode must be one of {valid_modes}, got '{v}'")
        return v


class SessionSummaryConfig(BaseModel):
    """Session summary configuration."""

    mode: str = "local"  # "local" | "ai" | "both"
    api_key_env: str = "ANTHROPIC_API_KEY"  # Environment variable name for Claude API


class TemplateConfig(BaseModel):
    """Template auto-creation and auto-use configuration."""

    auto_create: bool = True
    auto_use: bool = True


class ContextFile(BaseModel):
    """Configuration for a single context file to include in initial prompts."""

    path: str = Field(description="File path (local) or URL (GitHub/GitLab)")
    description: str = Field(description="Human-readable description of the context file")
    hidden: bool = Field(default=False, description="Hide from TUI (used for auto-managed files like skills)")


class ContextFilesConfig(BaseModel):
    """Configuration for context files in initial prompts."""

    files: List[ContextFile] = Field(
        default_factory=list, description="Additional context files to include (beyond AGENTS.md and CLAUDE.md)"
    )


class HttpClientConfig(BaseModel):
    """HTTP client configuration for all requests.

    Controls SSL verification and timeout behavior for all HTTP requests
    made by DevAIFlow (hierarchical config downloads, JIRA API, update checks, etc.).
    """

    ssl_verify: Union[bool, str] = True  # True (verify with system certs), False (disable - INSECURE), or path to CA bundle file
    timeout: int = 10  # Default timeout for requests in seconds

    @field_validator('ssl_verify')
    @classmethod
    def validate_ssl_verify(cls, v):
        """Validate ssl_verify is bool or valid file path."""
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            # If it's a string, it should be a path to a CA bundle file
            # Don't check if file exists here - might be configured before file is created
            return v
        raise ValueError("ssl_verify must be True, False, or a path to CA bundle file")


class PromptsConfig(BaseModel):
    """User prompt preferences configuration.

    Allows users to configure automatic answers for common prompts
    to skip repetitive questions in daf new/open/complete commands.
    """

    auto_commit_on_complete: Optional[bool] = None
    auto_accept_ai_commit_message: Optional[bool] = None  # Accept AI-generated commit message without asking
    auto_create_pr_on_complete: Optional[bool] = None
    auto_create_pr_status: str = "prompt"  # "draft", "ready", or "prompt" - controls PR/MR creation status
    auto_add_issue_summary: Optional[bool] = None
    auto_update_jira_pr_url: Optional[bool] = None
    auto_push_to_remote: Optional[bool] = None  # Auto-push branches to remote: True (always), False (never), None (prompt)
    auto_launch_claude: Optional[bool] = None  # Deprecated - use auto_launch_agent instead
    auto_launch_agent: Optional[bool] = None  # Auto-launch AI agent: True (always), False (never), None (prompt)
    auto_checkout_branch: Optional[bool] = None
    auto_sync_with_base: Optional[str] = None  # "always", "never", or None (prompt)
    auto_complete_on_exit: Optional[bool] = None  # Automatically run 'daf complete' when AI agent exits
    auto_select_target_branch: Optional[bool] = None  # Auto-select target branch for PR/MR: True (use default branch), False (skip selection), None (prompt user)
    default_branch_strategy: Optional[str] = None  # "from_default" or "from_current"
    remember_last_repo_per_project: Dict[str, str] = Field(default_factory=dict)  # Map: {"PROJ": "backend-api"}
    remember_last_repo_per_git_repo: Dict[str, str] = Field(default_factory=dict)  # Map: {"owner/repo": "local-repo"}
    last_used_repo_per_workspace: Dict[str, str] = Field(default_factory=dict)  # Map: {"workspace-name": "repo-name"}
    show_prompt_unit_tests: bool = True  # Show testing instructions in initial prompt for development sessions
    auto_load_related_conversations: bool = False  # Auto-prompt AI agent to read other conversations in multi-project sessions
    use_issue_key_as_branch: bool = True  # Use issue key as branch name (default: true)

    @field_validator('auto_create_pr_status', mode='before')
    @classmethod
    def validate_pr_status(cls, v: Any) -> str:
        """Validate auto_create_pr_status field.

        Ensures only valid values ("draft", "ready", "prompt") are accepted.
        Falls back to "prompt" for invalid or None values.
        """
        if v is None or v not in ["draft", "ready", "prompt"]:
            return "prompt"
        return v


class MockServicesConfig(BaseModel):
    """Mock services configuration model (reserved for future use).

    Note: Mock mode is currently activated via the DAF_MOCK_MODE=1 environment variable
    and does not require configuration. This class is reserved for potential future
    configuration options.
    """

    enabled: bool = False
    data_file: str = Field(description="Path to persistent mock data file")
    services: Dict[str, bool] = Field(
        default_factory=dict,
        description="Map of service name to enabled status (jira, github, gitlab, claude)"
    )


class AgentConfig(BaseModel):
    """AI agent skill installation configuration.

    Controls which AI agents should receive skill installations and at what level.
    Supports multi-agent skill deployment (Claude, Copilot, Cursor, Windsurf,
    Aider, Continue, OpenCode, Codex, Pi, and Crush).
    """

    enabled_agents: List[str] = Field(
        default=['claude'],
        description="List of AI agents to install skills to (e.g., ['claude', 'cursor', 'pi'])"
    )
    install_level: str = Field(
        default='global',
        description="Installation level: 'global' (~/.agent/skills/), 'project' (<project>/.agent/skills/), or 'both'"
    )

    @field_validator('install_level')
    @classmethod
    def validate_install_level(cls, v: str) -> str:
        """Validate install_level is one of the supported values."""
        valid_levels = ['global', 'project', 'both']
        if v not in valid_levels:
            raise ValueError(f"install_level must be one of {valid_levels}, got '{v}'")
        return v

    @field_validator('enabled_agents')
    @classmethod
    def validate_enabled_agents(cls, v: List[str]) -> List[str]:
        """Validate and normalize agent names."""
        from devflow.agent.skill_directories import validate_agent_names
        return validate_agent_names(v)


class StorageConfig(BaseModel):
    """Storage backend configuration.

    Controls which storage backend to use for session persistence.
    """

    backend: str = "file"  # "file" | "django" (future)


class UserConfig(BaseModel):
    """User personal preferences configuration (config.json).

    Contains user-specific settings that should never be shared
    (workspace path, personal prompts, context files).
    """

    backend_config_source: str = "local"  # "local" or "central_db" (future)
    repos: RepoConfig
    time_tracking: TimeTrackingConfig = Field(default_factory=TimeTrackingConfig)
    session_summary: SessionSummaryConfig = Field(default_factory=SessionSummaryConfig)
    templates: TemplateConfig = Field(
        default_factory=lambda: TemplateConfig(auto_create=True, auto_use=True)
    )
    context_files: ContextFilesConfig = Field(default_factory=ContextFilesConfig)
    prompts: PromptsConfig = Field(default_factory=PromptsConfig)
    pr_template_url: Optional[str] = None  # URL to PR/MR template
    storage: StorageConfig = Field(default_factory=StorageConfig)  # Storage backend config
    agent_backend: Optional[str] = None  # AI agent backend preference (e.g., "claude", "opencode") — only saved when not enforced by enterprise/team
    mock_services: Optional[MockServicesConfig] = None  # Reserved for future use
    gcp_vertex_region: Optional[str] = None  # GCP Vertex AI region (deprecated - use model_provider.profiles.vertex.vertex_region instead)
    update_checker_timeout: int = 10  # Timeout in seconds for update check requests
    jira_affected_version: Optional[str] = None  # User's current affected version for bug creation (e.g., "v1.0.0")
    model_provider: Optional[ModelProviderConfig] = None  # Model provider configuration (user-level profiles)
    agent: AgentConfig = Field(default_factory=AgentConfig)  # Multi-agent skill installation configuration
    clone_dir: Optional[str] = None  # Override base directory for session clones (default: $XDG_CACHE_HOME/devaiflow/clones)
    clone_retention: CloneRetentionConfig = Field(default_factory=CloneRetentionConfig)
    concurrency: ConcurrencyConfig = Field(default_factory=ConcurrencyConfig)  # Concurrent session conflict detection
    agent_models: Dict[str, AgentModelConfig] = Field(default_factory=dict)


class Config(BaseModel):
    """Main configuration for DevAIFlow (merged view from all config files).

    This is the unified configuration model used throughout the application.
    In the new format, it combines data from:
    - config.json (user preferences)
    - backends/jira.json (backend settings)
    - backends/github.json (backend settings)
    - organization.json (org settings)
    - team.json (team settings)

    For backward compatibility, it can also load from the old single config.json format.
    """

    jira: JiraConfig
    github: Optional[GitHubConfig] = None  # GitHub configuration (optional, only if using GitHub backend)
    gitlab: Optional[GitLabConfig] = None  # GitLab configuration (optional, only if using GitLab backend)
    repos: RepoConfig
    time_tracking: TimeTrackingConfig = Field(default_factory=TimeTrackingConfig)
    session_summary: SessionSummaryConfig = Field(default_factory=SessionSummaryConfig)
    templates: TemplateConfig = Field(
        default_factory=lambda: TemplateConfig(auto_create=True, auto_use=True)
    )
    context_files: ContextFilesConfig = Field(default_factory=ContextFilesConfig)
    http_client: HttpClientConfig = Field(default_factory=HttpClientConfig)
    prompts: PromptsConfig = Field(default_factory=PromptsConfig)
    pr_template_url: Optional[str] = None  # URL to PR/MR template
    storage: StorageConfig = Field(default_factory=StorageConfig)  # Storage backend config
    backend_config_source: str = "local"  # "local" or "central_db" (future) - NEW in PROJ-62719
    issue_tracker_backend: str = "jira"  # Issue tracker backend: "jira", "github", "gitlab", etc. - NEW in PROJ-63197
    agent_backend: str = "claude"  # AI agent backend: "claude", "ollama", "copilot", "opencode", "kilo", "pi", etc. - NEW in PROJ-63294
    ollama: Optional[OllamaConfig] = None  # Ollama configuration for local models - NEW in itdove/devaiflow#241
    mock_services: Optional[MockServicesConfig] = None  # Reserved for future use (mock mode uses DAF_MOCK_MODE env var)
    gcp_vertex_region: Optional[str] = None  # GCP Vertex AI region (e.g., "us-central1", "europe-west4") - DEPRECATED: use model_provider instead
    update_checker_timeout: int = 10  # Timeout in seconds for update check requests (default: 10)
    model_provider: ModelProviderConfig = Field(default_factory=ModelProviderConfig)  # Model provider configuration (merged from enterprise/org/team/user)
    agent: AgentConfig = Field(default_factory=AgentConfig)  # Multi-agent skill installation configuration (user-level)
    clone_dir: Optional[str] = None  # Override base directory for session clones (default: $XDG_CACHE_HOME/devaiflow/clones)
    clone_retention: CloneRetentionConfig = Field(default_factory=CloneRetentionConfig)
    concurrency: ConcurrencyConfig = Field(default_factory=ConcurrencyConfig)  # Concurrent session conflict detection (merged from enterprise/team/user)
    agent_models: Dict[str, AgentModelConfig] = Field(default_factory=dict)


    class Config:
        populate_by_name = True


class WorkSession(BaseModel):
    """A single work session with start/end times."""

    start: datetime
    end: Optional[datetime] = None
    duration: Optional[str] = None
    user: Optional[str] = None  # Username of person who worked on this session

    def close(self, end: Optional[datetime] = None) -> None:
        """Close the interval and persist its human-readable duration.

        Keeping this calculation on the model ensures every exit path (agent
        shutdown, signal handling, and manual pause) records the same data.

        Args:
            end: End timestamp to use. Defaults to the current local time.
        """
        if self.end is not None:
            return

        self.end = end or datetime.now()
        duration_seconds = max(0.0, (self.end - self.start).total_seconds())
        hours = int(duration_seconds // 3600)
        minutes = int((duration_seconds % 3600) // 60)
        self.duration = f"{hours}h {minutes}m"

    def duration_seconds(self) -> float:
        """Calculate duration in seconds."""
        if self.end is None:
            return (datetime.now() - self.start).total_seconds()
        return (self.end - self.start).total_seconds()


class ProjectInfo(BaseModel):
    """Information about a single project in a multi-project conversation."""

    project_path: str  # Full absolute path to project
    relative_path: Optional[str] = None  # Path relative to workspace
    branch: str  # Git branch for this project
    base_branch: str = "main"  # Base branch this was created from
    repo_name: str  # Repository directory name

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}
        extra = "ignore"


class ConversationContext(BaseModel):
    """Context for a single AI agent conversation within a session.

    Each conversation represents work in one repository/directory for a session.
    A session can have multiple conversations (one per repository) when working
    on cross-repository features.

    Multi-Agent-Session Support:
    - Each repository can have multiple AI agent sessions over time
    - archived field marks whether this is the active conversation or historical
    - conversation_history tracks all AI agent session IDs created for this conversation

    Portable Path Storage:
    - New sessions store repo_name + relative_path for portability
    - Sessions can use project_path as fallback

    Fork Support:
    - remote_url stores the git remote URL where the branch was pushed
    - Enables collaboration across forks (different users have different origins)
    - If not set, defaults to 'origin' remote
    """

    ai_agent_session_id: str  # UUID for AI agent conversation (current/active)
    agent_launch_started: bool | None = Field(
        default=None,
        description=(
            "False only for newly initialized conversations before native creation/launch; "
            "True once launch is attempted; None for legacy/unknown launch provenance"
        ),
    )
    project_path: Optional[str] = None  # Full path to repo (legacy, still used as fallback)
    branch: Optional[str] = None  # Git branch for this repo (None for ticket_creation sessions)
    base_branch: Optional[str] = "main"  # Base branch (None for old sessions)
    remote_url: Optional[str] = None  # Git remote URL where branch was pushed (for fork support)
    created: datetime = Field(default_factory=datetime.now)
    last_active: datetime = Field(default_factory=datetime.now)
    message_count: int = 0
    prs: List[str] = Field(default_factory=list)

    # Multi-Agent-Session Support
    archived: bool = False  # True if this conversation is archived (not active)
    conversation_history: List[str] = Field(default_factory=list)  # All AI agent session IDs (chronological)
    summary: Optional[str] = Field(
        default=None,
        description="Summary of work done in this conversation (auto-generated or user-provided)"
    )

    # Portable path fields
    repo_name: Optional[str] = Field(default=None)  # Repository directory name
    relative_path: Optional[str] = Field(default=None)  # Path relative to workspace root

    # Temporary directory support for ticket_creation sessions
    temp_directory: Optional[str] = Field(default=None)  # Path to temporary directory (if using temp clone)
    original_project_path: Optional[str] = Field(default=None)  # Source project path before a managed clone/worktree
    worktree_path: Optional[str] = Field(default=None)  # Managed Git worktree used by this conversation
    worktree_source_fingerprint: Optional[str] = Field(
        default=None,
        description="Fingerprint used to verify the source Git repository before worktree recovery",
    )

    # Multi-project support (Issue #149)
    # When is_multi_project=True, use projects dict instead of single project fields
    is_multi_project: bool = False  # Flag indicating this conversation spans multiple projects
    projects: Optional[Dict[str, ProjectInfo]] = Field(default=None)  # Maps repo_name -> ProjectInfo
    workspace_path: Optional[str] = Field(default=None)  # Workspace root path for multi-project sessions

    def get_project_path(self, workspace: Optional[str] = None) -> str:
        """Get the full project path, reconstructing from relative path if available.

        Args:
            workspace: Workspace root directory. If None, falls back to project_path.

        Returns:
            Full absolute path to the project

        Raises:
            ValueError: If no path information is available
        """
        # Worktree paths are session-local; relative_path still identifies the
        # source checkout for portability and export/import.
        if self.worktree_path:
            return self.worktree_path

        if self.relative_path and workspace:
            from pathlib import Path
            return str(Path(workspace).expanduser().resolve() / self.relative_path)

        # Fallback to stored absolute path
        if self.project_path:
            return self.project_path

        # Should not happen, but provide clear error
        raise ValueError("No project path information available")

    def get_repo_name(self) -> str:
        """Get the repository name.

        Returns:
            Repository directory name
        """
        if self.repo_name:
            return self.repo_name

        # Fallback: extract from original_project_path (prioritize over temp directories)
        from pathlib import Path
        if self.original_project_path:
            return Path(self.original_project_path).name

        # Fallback: extract from project_path
        if self.project_path:
            return Path(self.project_path).name

        # Last resort: extract from relative_path
        if self.relative_path:
            return Path(self.relative_path).name

        raise ValueError("No repository name available")

    def get_all_project_paths(self) -> List[str]:
        """Get all project paths for multi-project conversations.

        Returns:
            List of absolute project paths
        """
        if self.is_multi_project and self.projects:
            return [proj.project_path for proj in self.projects.values()]
        elif self.project_path:
            # Single project mode
            return [self.project_path]
        return []

    def get_all_repo_names(self) -> List[str]:
        """Get all repository names for multi-project conversations.

        Returns:
            List of repository directory names
        """
        if self.is_multi_project and self.projects:
            return list(self.projects.keys())
        elif self.repo_name:
            # Single project mode
            return [self.repo_name]
        return []

    def get_project_info(self, repo_name: str) -> Optional['ProjectInfo']:
        """Get project information for a specific repository.

        Args:
            repo_name: Repository directory name

        Returns:
            ProjectInfo if found, None otherwise
        """
        if self.is_multi_project and self.projects:
            return self.projects.get(repo_name)
        return None

    @model_validator(mode='after')
    def populate_conversation_history(self) -> 'ConversationContext':
        """Auto-populate conversation_history if empty (for backward compatibility).

        For existing conversations loaded from disk that don't have conversation_history,
        we initialize it with the current ai_agent_session_id.
        """
        if not self.conversation_history and self.ai_agent_session_id:
            self.conversation_history = [self.ai_agent_session_id]
        return self

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}
        # Allow extra fields in JSON to be ignored (for forward compatibility)
        extra = "ignore"


class Conversation(BaseModel):
    """Container for active and archived Claude Code conversations in a repository.

    This class manages multiple Claude Code sessions over time for a single repository.
    When the context gets too long, users can create a new session which archives the
    current one.

    Architecture:
    - active_session: The current Claude Code conversation (NOT archived)
    - archived_sessions: List of previous conversations in chronological order

    This design provides:
    - Direct access to active session (no looping needed)
    - Clear separation between active and archived
    - Simple swapping between sessions
    """

    active_session: ConversationContext
    archived_sessions: List[ConversationContext] = Field(default_factory=list)

    def get_all_sessions(self) -> List[ConversationContext]:
        """Get all sessions (active + archived) in chronological order.

        Returns:
            List with archived sessions first, then active session
        """
        return self.archived_sessions + [self.active_session]

    def archive_active_and_set_new(self, new_session: ConversationContext) -> None:
        """Archive the current active session and set a new one.

        Args:
            new_session: The new conversation context to make active
        """
        # Mark current active as archived and add to list
        self.active_session.archived = True
        self.archived_sessions.append(self.active_session)

        # Set new session as active
        new_session.archived = False
        self.active_session = new_session

    def swap_active_session(self, session_id: str) -> bool:
        """Swap the active session with an archived one by UUID.

        Args:
            session_id: Claude session UUID to make active

        Returns:
            True if swap succeeded, False if session not found
        """
        # Check if the requested session is already active
        if self.active_session.ai_agent_session_id == session_id:
            return True

        # Find the session in archived list
        for i, archived_session in enumerate(self.archived_sessions):
            if archived_session.ai_agent_session_id == session_id:
                # Swap: current active becomes archived, archived becomes active
                old_active = self.active_session
                old_active.archived = True

                new_active = self.archived_sessions.pop(i)
                new_active.archived = False

                self.archived_sessions.append(old_active)
                self.active_session = new_active
                return True

        return False

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}
        # Allow extra fields in JSON to be ignored (for forward compatibility)
        extra = "ignore"


class Session(BaseModel):
    """A Claude Code session, optionally mapped to a issue tracker ticket.

    Each session has a unique name (identifier).
    ``last_active`` is the canonical activity timestamp used for session listing
    order and the terminal ``Last Activity`` column.

    Multi-Conversation Architecture :
    - A session can have multiple conversations (one per repository)
    - Each repository can have multiple Claude Code sessions over time
    - conversations: Dict[str, Conversation] - maps repo to Conversation object
    - Each Conversation has active_session + archived_sessions list
    - Direct access to active session (no looping), simple swapping
    - Old single-conversation sessions are auto-migrated on load

    Workspace Support (AAP-63377):
    - workspace_name: Optional[str] - Selected workspace for this session
    - Enables concurrent sessions on same project in different workspaces
    - Session remembers workspace selection for automatic use on reopen
    """

    name: str  # Session name (primary identifier, must be unique)
    goal: Optional[str] = None  # Optional session goal (uses issue tracker title if not provided)
    session_type: str = "development"  # Session type: "development" (default), "ticket_creation", "investigation", etc.
    status: str = "created"
    created: datetime = Field(default_factory=datetime.now)
    started: Optional[datetime] = None
    last_active: datetime = Field(default_factory=datetime.now)
    work_sessions: List[WorkSession] = Field(default_factory=list)
    time_tracking_state: str = "paused"
    tags: List[str] = Field(default_factory=list)
    related_sessions: List[str] = Field(default_factory=list)

    # Multi-conversation support
    # Dict maps working_dir to Conversation (contains active + archived sessions)
    # Legacy ConversationContext values are wrapped in Conversation objects by
    # migrate_legacy_conversations before Pydantic validates this field.
    conversations: Dict[str, Conversation] = Field(default_factory=dict)
    working_directory: Optional[str] = None  # Tracks active conversation

    # Workspace support (AAP-63377)
    workspace_name: Optional[str] = None  # Selected workspace name for this session

    # Model provider override (session-specific)
    model_profile: Optional[str] = None  # Override default model profile for this session (e.g., "vertex", "llama-cpp")

    # Agent backend used to create this session (persisted for correct resume behavior)
    # When None, falls back to config.agent_backend (backward compatible with existing sessions)
    agent_backend: Optional[str] = None  # "claude" | "opencode" | "kilo" | "ollama" | "github-copilot" | etc.

    # Actual model ID used for this session (e.g., "claude-opus-4-6", "claude-sonnet-5", "Qwen3-Coder-25B")
    # Distinct from model_profile (the profile name) — this is the specific model identifier
    model_id: Optional[str] = None

    # Issue tracker abstraction
    # Replaces JIRA-specific fields with tracker-agnostic structure
    issue_tracker: Optional[str] = None  # "jira" | "github" | "gitlab" | etc. | None (use pattern detection)
    issue_key: Optional[str] = None  # Tracker issue identifier (e.g., "PROJ-12345", "org/repo#123")
    issue_updated: Optional[str] = None  # ISO timestamp of last issue update (for sync)
    issue_metadata: Dict[str, Any] = Field(default_factory=dict)  # Tracker-specific metadata
    # For JIRA, issue_metadata contains: {summary, type, status, sprint, points, assignee, epic}
    # For GitHub, issue_metadata might contain: {title, state, labels, milestone, assignees}

    def time_by_user(self) -> Dict[str, float]:
        """Calculate total seconds worked by each user.

        Returns:
            Dictionary mapping username to total seconds worked
        """
        user_time: Dict[str, float] = {}
        for ws in self.work_sessions:
            if ws.end:  # Only count completed sessions
                user = ws.user or "unknown"
                user_time[user] = user_time.get(user, 0.0) + ws.duration_seconds()
        return user_time

    def total_time_seconds(self) -> float:
        """Calculate total time across all users."""
        return sum(self.time_by_user().values())


    @property
    def active_conversation(self) -> Optional[ConversationContext]:
        """Get the active conversation based on working_directory.

        Returns:
            Active ConversationContext or None if no active conversation

        Note: Direct access to active_session in Conversation object.
        """
        if self.working_directory and self.working_directory in self.conversations:
            conversation = cast(Conversation, self.conversations[self.working_directory])
            return conversation.active_session
        # Fallback: if only one repository exists, return its active session
        if len(self.conversations) == 1:
            conversation = cast(Conversation, list(self.conversations.values())[0])
            return conversation.active_session
        return None

    def get_conversation(self, working_dir: str) -> Optional[ConversationContext]:
        """Get the active conversation for a working directory.

        Args:
            working_dir: Working directory name (e.g., "backend-api")

        Returns:
            Active ConversationContext or None if not found

        Note: Direct access to active_session.
        """
        conversation = self.conversations.get(working_dir)
        if conversation is None:
            return None
        return cast(Conversation, conversation).active_session

    def add_conversation(
        self,
        working_dir: str,
        ai_agent_session_id: str,
        project_path: str,
        branch: Optional[str],
        base_branch: str = "main",
        remote_url: Optional[str] = None,
        temp_directory: Optional[str] = None,
        original_project_path: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> ConversationContext:
        """Add a new conversation to this session.

        Args:
            working_dir: Working directory name (e.g., "backend-api")
            ai_agent_session_id: UUID for Claude Code conversation
            project_path: Full path to repository
            branch: Git branch for this conversation
            base_branch: Base branch (default: "main")
            remote_url: Optional git remote URL where branch is pushed (for fork support)
            temp_directory: Optional temporary directory path (for ticket_creation sessions)
            original_project_path: Optional original project path (before temp clone)
            workspace: Optional workspace root for computing relative path

        Returns:
            The created ConversationContext

        Note: Creates a Conversation object with this as the active_session.
        If a conversation already exists for this working_dir, raises error.
        """
        from pathlib import Path

        # Check if conversation already exists for this directory (should use create_new_conversation instead)
        if working_dir in self.conversations:
            raise ValueError(
                f"Conversation already exists for directory '{working_dir}'. "
                f"Use create_new_conversation() to add additional Claude sessions."
            )

        # Compute relative_path and repo_name if workspace is provided
        relative_path = None
        repo_name = None

        if workspace:
            workspace_path = Path(workspace).expanduser().resolve()
            abs_project_path = Path(project_path).expanduser().resolve()

            # Try to compute relative path
            try:
                rel_path = abs_project_path.relative_to(workspace_path)
                relative_path = str(rel_path)
                repo_name = abs_project_path.name
            except ValueError:
                # Project not in workspace, keep absolute path only
                repo_name = abs_project_path.name
        else:
            # No workspace provided, just extract repo name
            repo_name = Path(project_path).name

        # Override repo_name with original_project_path if using temp directory
        if original_project_path:
            repo_name = Path(original_project_path).name

        conversation_context = ConversationContext(
            ai_agent_session_id=ai_agent_session_id,
            project_path=project_path,
            branch=branch,
            base_branch=base_branch,
            remote_url=remote_url,
            temp_directory=temp_directory,
            original_project_path=original_project_path,
            repo_name=repo_name,
            relative_path=relative_path,
        )

        # Create a new Conversation object with this as the active session
        conversation = Conversation(
            active_session=conversation_context,
            archived_sessions=[]
        )
        self.conversations[working_dir] = conversation
        return conversation_context

    def add_multi_project_conversation(
        self,
        ai_agent_session_id: str,
        projects_info: Dict[str, Dict[str, str]],
        workspace_path: str,
    ) -> ConversationContext:
        """Add a new multi-project conversation to this session.

        Args:
            ai_agent_session_id: UUID for Claude Code conversation (shared across all projects)
            projects_info: Dict mapping repo_name -> {project_path, branch, base_branch}
            workspace_path: Workspace root path

        Returns:
            The created ConversationContext

        Note: Creates a single conversation that spans multiple projects.
        Uses a synthetic working_dir key for storage.
        """
        from pathlib import Path

        # Build ProjectInfo objects for each project
        projects_dict = {}
        for repo_name, info in projects_info.items():
            abs_project_path = Path(info['project_path']).expanduser().resolve()
            workspace_path_obj = Path(workspace_path).expanduser().resolve()

            # Compute relative path
            try:
                rel_path = abs_project_path.relative_to(workspace_path_obj)
                relative_path = str(rel_path)
            except ValueError:
                # Project not in workspace
                relative_path = None

            projects_dict[repo_name] = ProjectInfo(
                project_path=str(abs_project_path),
                relative_path=relative_path,
                branch=info['branch'],
                base_branch=info.get('base_branch', 'main'),
                repo_name=repo_name,
            )

        # Create multi-project conversation context
        conversation_context = ConversationContext(
            ai_agent_session_id=ai_agent_session_id,
            is_multi_project=True,
            projects=projects_dict,
            workspace_path=workspace_path,
        )

        # Use a synthetic key for multi-project conversations
        # Format: "multiproject-<session_id_prefix>"
        working_dir_key = f"multiproject-{ai_agent_session_id[:8]}"

        # Create a new Conversation object with this as the active session
        conversation = Conversation(
            active_session=conversation_context,
            archived_sessions=[]
        )
        self.conversations[working_dir_key] = conversation

        # Set this as the active working directory
        self.working_directory = working_dir_key

        return conversation_context

    def get_all_conversations(self) -> List[ConversationContext]:
        """Get all conversations across all repositories (both active and archived).

        Returns:
            List of all ConversationContext objects

        Note: Returns conversations from all repositories in chronological order.
        """
        all_convs: List[ConversationContext] = []
        for value in self.conversations.values():
            conversation = cast(Conversation, value)
            all_convs.extend(conversation.get_all_sessions())
        # Sort by created date (oldest first)
        all_convs.sort(key=lambda c: c.created)
        return all_convs

    def get_conversation_by_uuid(self, ai_agent_session_id: str) -> Optional[ConversationContext]:
        """Find a conversation by its Claude session UUID.

        Args:
            ai_agent_session_id: Claude session UUID to find

        Returns:
            ConversationContext if found, None otherwise

        Note: Searches across all repositories and all conversations.
        """
        for value in self.conversations.values():
            conversation = cast(Conversation, value)
            for conv in conversation.get_all_sessions():
                if conv.ai_agent_session_id == ai_agent_session_id:
                    return conv
        return None

    def create_new_conversation(
        self,
        working_dir: str,
        project_path: str,
        branch: str,
        base_branch: str = "main",
        remote_url: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> ConversationContext:
        """Create a new conversation and archive the current active one.

        This is the main method for implementing --new-conversation functionality.

        Args:
            working_dir: Working directory name (e.g., "backend-api")
            project_path: Full path to repository
            branch: Git branch for this conversation
            base_branch: Base branch (default: "main")
            remote_url: Optional git remote URL where branch is pushed
            workspace: Optional workspace root for computing relative path

        Returns:
            The newly created ConversationContext

        Note: Archives the current active conversation and creates a new one
        with a fresh Claude session UUID.
        """
        import uuid
        from pathlib import Path

        # Check if conversation exists for this directory
        if working_dir not in self.conversations:
            raise ValueError(
                f"No conversation exists for directory '{working_dir}'. "
                f"Use add_conversation() to create the first conversation."
            )

        # Generate new Claude session UUID
        new_ai_agent_session_id = str(uuid.uuid4())

        # Compute relative_path and repo_name if workspace is provided
        relative_path = None
        repo_name = None

        if workspace:
            workspace_path = Path(workspace).expanduser().resolve()
            abs_project_path = Path(project_path).expanduser().resolve()

            # Try to compute relative path
            try:
                rel_path = abs_project_path.relative_to(workspace_path)
                relative_path = str(rel_path)
                repo_name = abs_project_path.name
            except ValueError:
                # Project not in workspace, keep absolute path only
                repo_name = abs_project_path.name
        else:
            # No workspace provided, just extract repo name
            repo_name = Path(project_path).name

        # Create new conversation context
        new_conversation_context = ConversationContext(
            ai_agent_session_id=new_ai_agent_session_id,
            project_path=project_path,
            branch=branch,
            base_branch=base_branch,
            remote_url=remote_url,
            repo_name=repo_name,
            relative_path=relative_path,
        )

        # Update conversation_history
        if not new_conversation_context.conversation_history:
            new_conversation_context.conversation_history = []
        new_conversation_context.conversation_history.append(new_ai_agent_session_id)

        # Auto-generate summary for the conversation being archived
        # This helps users understand what work was done in archived sessions
        current_active = cast(Conversation, self.conversations[working_dir]).active_session
        if current_active and not current_active.summary:
            # Attempt to auto-generate summary using helper method
            summary = self._generate_conversation_summary(current_active)
            if summary:
                current_active.summary = summary

        # Archive current active and set new one
        cast(Conversation, self.conversations[working_dir]).archive_active_and_set_new(
            new_conversation_context
        )

        return new_conversation_context

    def reactivate_conversation(self, ai_agent_session_id: str) -> bool:
        """Reactivate an archived conversation by its UUID.

        This is the main method for implementing --conversation-id functionality.

        Args:
            ai_agent_session_id: Claude session UUID to reactivate

        Returns:
            True if conversation was reactivated, False if not found

        Note: Archives the current active conversation and reactivates
        the specified one.
        """
        # Find which working directory contains this conversation
        target_working_dir = None

        for working_dir, value in self.conversations.items():
            conversation = cast(Conversation, value)
            # Check if this conversation (active or archived) contains the UUID
            for conv in conversation.get_all_sessions():
                if conv.ai_agent_session_id == ai_agent_session_id:
                    target_working_dir = working_dir
                    break
            if target_working_dir:
                break

        if not target_working_dir:
            return False

        # Swap the active session using Conversation's method
        success = cast(Conversation, self.conversations[target_working_dir]).swap_active_session(
            ai_agent_session_id
        )

        if success:
            # Update working_directory to point to this conversation
            self.working_directory = target_working_dir

        return success

    def _generate_conversation_summary(self, conversation: ConversationContext) -> Optional[str]:
        """Generate summary for a conversation using existing summary generation code.

        This is a helper method for auto-generating summaries when archiving conversations.

        Args:
            conversation: ConversationContext to generate summary for

        Returns:
            Generated summary text or None if generation fails
        """
        try:
            # Import here to avoid circular dependency
            from devflow.session.summary import generate_session_summary, generate_prose_summary

            # Create temporary Session-like structure for summary generation
            # We need to create a minimal Session with just this conversation
            temp_session = type('obj', (object,), {
                'name': self.name,
                'goal': self.goal,
                'working_directory': self.working_directory,
                'conversations': {self.working_directory: type('obj', (object,), {
                    'active_session': conversation,
                    'get_all_sessions': lambda: [conversation]
                })()},
                'active_conversation': conversation
            })()

            # Generate summary using "local" mode (no AI calls for archived summaries)
            summary_data = generate_session_summary(temp_session)
            prose_summary = generate_prose_summary(summary_data, mode="local")

            if prose_summary and prose_summary.strip():
                return prose_summary.strip()

            return None
        except Exception:
            # If summary generation fails, return None
            # User can manually add summary later
            return None

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_conversations(cls, data: Any) -> Any:
        """Wrap legacy conversation values before Pydantic validates the model.

        Older session files stored a ``ConversationContext`` directly under
        each repository key. The current schema stores a ``Conversation``
        container so archived sessions can be retained.
        """
        if not isinstance(data, dict):
            return data

        conversations = data.get("conversations")
        if not isinstance(conversations, dict):
            return data

        normalized: Dict[str, Any] = {}
        for working_dir, value in conversations.items():
            if isinstance(value, ConversationContext):
                normalized[working_dir] = Conversation(
                    active_session=value,
                    archived_sessions=[],
                )
            elif isinstance(value, dict) and "active_session" not in value:
                normalized[working_dir] = {
                    "active_session": value,
                    "archived_sessions": [],
                }
            else:
                normalized[working_dir] = value

        normalized_data = dict(data)
        normalized_data["conversations"] = normalized
        return normalized_data

    @model_validator(mode="after")
    def migrate_conversations(self) -> "Session":
        """Normalize legacy conversation values assigned after model creation.

        Pydantic does not validate assignment by default, and older callers may
        still attach a ``ConversationContext`` directly to ``conversations``.
        Keep the explicit migration method useful for those callers as well as
        for sessions loaded through the ``before`` validator.
        """
        normalized: Dict[str, Conversation] = {}
        migrated = False
        for working_dir, value in self.conversations.items():
            raw_value: Any = value
            if isinstance(raw_value, ConversationContext):
                normalized[working_dir] = Conversation(
                    active_session=raw_value,
                    archived_sessions=[],
                )
                migrated = True
            else:
                normalized[working_dir] = cast(Conversation, raw_value)

        if migrated:
            self.conversations = normalized
        return self

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}


class SessionIndex(BaseModel):
    """Index of all sessions.

    Each session has a unique name (identifier). Sessions are stored as a dictionary
    mapping session name to Session object.
    """

    sessions: Dict[str, Session] = Field(default_factory=dict)

    def add_session(self, session: Session) -> None:
        """Add a session to the index.

        Args:
            session: Session object to add

        Raises:
            ValueError: If a session with this name already exists
        """
        if session.name in self.sessions:
            raise ValueError(f"Session '{session.name}' already exists")
        self.sessions[session.name] = session

    def get_session(self, identifier: str) -> Optional[Session]:
        """Get a session by name or issue key.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key

        Returns:
            Session object or None if not found
        """
        # Try as session name first
        if identifier in self.sessions:
            return self.sessions[identifier]

        # Try as issue key - find first session with matching issue key
        for session in self.sessions.values():
            if session.issue_key == identifier:
                return session

        return None

    def get_sessions(self, identifier: str) -> List[Session]:
        """Get all sessions for a session name or issue key.

        Note: This method now returns a list with at most one session for backward compatibility.
        Use get_session() for more efficient single-session retrieval.

        Args:
            identifier: Session name or issue tracker key

        Returns:
            List containing the Session object if found, empty list otherwise
        """
        session = self.get_session(identifier)
        return [session] if session else []

    def remove_session(self, identifier: str) -> None:
        """Remove a session from the index.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key
        """
        # Try as session name first
        if identifier in self.sessions:
            del self.sessions[identifier]
            return

        # Try as issue key - find and remove first session with matching issue key
        for name, session in self.sessions.items():
            if session.issue_key == identifier:
                del self.sessions[name]
                return

    def list_sessions(
        self,
        status: Optional[str] = None,
        working_directory: Optional[str] = None,
        issue_metadata_filters: Optional[Dict[str, str]] = None,
        issue_status: Optional[str] = None,
        since: Optional[datetime] = None,
        before: Optional[datetime] = None,
    ) -> List[Session]:
        """List sessions with optional filters.

        Args:
            status: Filter by session status (comma-separated for multiple)
            working_directory: Filter by working directory
            issue_metadata_filters: Filter by custom fields (e.g., {"sprint": "Sprint 1", "severity": "Critical"})
            issue_status: Filter by issue tracker status (comma-separated for multiple)
            since: Filter by sessions active since this datetime
            before: Filter by sessions active before this datetime

        Returns:
            List of Session objects matching all filters
        """
        # Get all sessions
        all_sessions = list(self.sessions.values())

        # Multiple status filtering (comma-separated)
        if status:
            status_list = [s.strip() for s in status.split(",")]
            all_sessions = [s for s in all_sessions if s.status in status_list]

        # Multiple JIRA status filtering (comma-separated)
        if issue_status:
            issue_status_list = [js.strip() for js in issue_status.split(",")]
            all_sessions = [
                s for s in all_sessions
                if s.issue_metadata.get("status") in issue_status_list
            ]

        if working_directory:
            all_sessions = [s for s in all_sessions if s.working_directory == working_directory]

        # Custom field filtering
        if issue_metadata_filters:
            for field_name, field_value in issue_metadata_filters.items():
                all_sessions = [
                    s for s in all_sessions
                    if s.issue_metadata.get(field_name) == field_value
                ]

        # Time-based filtering
        if since:
            all_sessions = [s for s in all_sessions if s.last_active >= since]

        if before:
            all_sessions = [s for s in all_sessions if s.last_active < before]

        # Sort by the canonical activity timestamp, then by name for deterministic
        # ordering when multiple sessions have the same timestamp.
        all_sessions.sort(key=lambda s: s.name)
        all_sessions.sort(key=lambda s: s.last_active, reverse=True)
        return all_sessions


# ============================================================================
# Feature Orchestration Models
# ============================================================================


class VerificationResult(BaseModel):
    """Result of verification for a single session in a feature.

    Contains acceptance criteria status, test results, and artifact validation.
    """

    session_name: str  # Session that was verified
    status: str  # "passed", "gaps_found", "failed", "skipped"
    timestamp: datetime = Field(default_factory=datetime.now)
    duration_seconds: float = 0.0  # Time taken for verification

    # Acceptance criteria results
    total_criteria: int = 0
    verified_criteria: int = 0
    unverified_criteria: List[str] = Field(default_factory=list)  # Criteria that couldn't be verified
    criteria_notes: List[str] = Field(default_factory=list)  # Notes about criteria verification

    # Test suite results
    test_command: Optional[str] = None
    tests_passed: bool = False
    test_output: Optional[str] = None

    # Artifact validation
    required_artifacts: List[str] = Field(default_factory=list)
    missing_artifacts: List[str] = Field(default_factory=list)

    # Overall result
    report_path: Optional[str] = None  # Path to VERIFICATION.md report
    suggestions: List[str] = Field(default_factory=list)  # Actionable suggestions for fixing gaps

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}


class FeatureOrchestration(BaseModel):
    """Multi-session feature orchestration.

    Orchestrates multiple sessions into a cohesive feature implementation.
    Tracks session execution, verification between sessions, and feature completion.
    """

    name: str  # Feature name (unique identifier)
    branch: str  # Shared git branch for all sessions
    base_branch: str = "main"  # Base branch
    sessions: List[str] = Field(default_factory=list)  # Session names in execution order
    current_session_index: int = 0  # Index of currently executing session
    status: str = "created"  # "created", "running", "paused", "complete", "failed"
    verification_mode: str = "auto"  # "auto", "manual", "skip"
    workspace_name: Optional[str] = None  # Workspace for all sessions

    # Timestamps
    created: datetime = Field(default_factory=datetime.now)
    last_active: datetime = Field(default_factory=datetime.now)
    completed: Optional[datetime] = None

    # Session status tracking
    session_statuses: Dict[str, str] = Field(default_factory=dict)  # session_name → "pending", "running", "complete", "failed"
    verification_results: Dict[str, VerificationResult] = Field(default_factory=dict)  # session_name → VerificationResult

    # Issue tracker integration
    issue_tracker: Optional[str] = None  # "jira", "github", "gitlab"
    linked_issues: List[str] = Field(default_factory=list)  # All issue keys included in this feature
    parent_issue_key: Optional[str] = None  # Parent issue key for sync operations

    # Team collaboration: External sessions (not assigned to current user)
    # Format: [{"key": "PROJ-103", "assignee": "bob", "status": "In Progress", "blocks": [...], "blocked_by": [...]}]
    external_sessions: List[Dict[str, Any]] = Field(default_factory=list)

    # PR/MR tracking
    pr_url: Optional[str] = None  # PR/MR created for completed feature
    pr_number: Optional[str] = None  # PR/MR number

    # Execution metadata
    total_commits: int = 0  # Total commits across all sessions
    total_tests_added: int = 0  # Total tests added across all sessions
    pause_reason: Optional[str] = None  # Reason for paused status
    metadata: Dict[str, Any] = Field(default_factory=dict)  # Additional metadata (auto_advance, etc.)

    def get_current_session(self) -> Optional[str]:
        """Get the name of the currently executing session.

        Returns:
            Session name or None if all sessions complete
        """
        if 0 <= self.current_session_index < len(self.sessions):
            return self.sessions[self.current_session_index]
        return None

    def get_complete_sessions(self) -> List[str]:
        """Get list of complete session names.

        Returns:
            List of session names with "complete" status
        """
        return [
            session_name
            for session_name, status in self.session_statuses.items()
            if status == "complete"
        ]

    def get_pending_sessions(self) -> List[str]:
        """Get list of pending session names.

        Returns:
            List of session names that haven't started yet
        """
        return [
            session_name
            for session_name in self.sessions
            if self.session_statuses.get(session_name, "pending") == "pending"
        ]

    def advance_to_next_session(self) -> bool:
        """Move to the next session in the feature.

        Returns:
            True if advanced successfully, False if no more sessions
        """
        if self.current_session_index < len(self.sessions) - 1:
            self.current_session_index += 1
            return True
        return False

    def get_blocking_issues(self, session_key: str) -> List[str]:
        """Get list of issues that block this session.

        Checks both sessions and external_sessions for blocking relationships.

        Args:
            session_key: Issue key of the session

        Returns:
            List of issue keys that block this session
        """
        # Check in external sessions first
        for ext_session in self.external_sessions:
            if ext_session.get("key") == session_key:
                return ext_session.get("blocked_by", [])

        # If not found, session might have been created with blocking metadata
        # Check in metadata
        if hasattr(self, 'metadata') and self.metadata:
            blocking_data = self.metadata.get('blocking_relationships', {})
            return blocking_data.get(session_key, {}).get('blocked_by', [])

        return []

    def is_session_blocked(self, session_key: str) -> bool:
        """Check if a session is blocked by incomplete stories.

        Args:
            session_key: Issue key of the session

        Returns:
            True if session is blocked by incomplete stories
        """
        blocking_issues = self.get_blocking_issues(session_key)

        for blocker in blocking_issues:
            # Check if blocker is in our sessions
            if blocker in self.sessions:
                status = self.session_statuses.get(blocker, "pending")
                if status != "complete":
                    return True

            # Check if blocker is in external sessions
            for ext_session in self.external_sessions:
                if ext_session.get("key") == blocker:
                    ext_status = ext_session.get("status", "")
                    # Consider done/closed as complete
                    if ext_status.lower() not in ["done", "closed", "resolved"]:
                        return True

        return False

    def get_first_unblocked_session(self, current_user_assignee: Optional[str] = None) -> Optional[str]:
        """Get the first unblocked session assigned to current user.

        All sessions in feature.sessions are already assigned to current user
        (external sessions are stored separately in external_sessions).

        Args:
            current_user_assignee: Current user's assignee identifier (unused, kept for compatibility)

        Returns:
            Session key or None if no unblocked sessions
        """
        for session_key in self.sessions:
            # Skip if already complete
            if self.session_statuses.get(session_key) == "complete":
                continue

            # Check if blocked by incomplete stories (own or external)
            if not self.is_session_blocked(session_key):
                return session_key

        return None

    def is_complete(self) -> bool:
        """Check if all sessions in the feature are complete.

        Returns:
            True if all sessions have "complete" status
        """
        return all(
            self.session_statuses.get(session_name) == "complete"
            for session_name in self.sessions
        )

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}


class FeatureIndex(BaseModel):
    """Index of all feature orchestrations.

    Similar to SessionIndex, maintains a registry of all features
    and their current state.
    """

    features: Dict[str, FeatureOrchestration] = Field(default_factory=dict)  # name → FeatureOrchestration

    def add_feature(self, feature: FeatureOrchestration) -> None:
        """Add a feature to the index.

        Args:
            feature: FeatureOrchestration object to add

        Raises:
            ValueError: If feature with same name already exists
        """
        if feature.name in self.features:
            raise ValueError(f"Feature '{feature.name}' already exists")
        self.features[feature.name] = feature

    def get_feature(self, name: str) -> Optional[FeatureOrchestration]:
        """Get a feature by name.

        Args:
            name: Feature name

        Returns:
            FeatureOrchestration or None if not found
        """
        return self.features.get(name)

    def remove_feature(self, name: str) -> None:
        """Remove a feature from the index.

        Args:
            name: Feature name

        Raises:
            KeyError: If feature not found
        """
        if name not in self.features:
            raise KeyError(f"Feature '{name}' not found")
        del self.features[name]

    def list_features(
        self,
        status: Optional[str] = None,
        workspace_name: Optional[str] = None,
    ) -> List[FeatureOrchestration]:
        """List features with optional filters.

        Args:
            status: Filter by feature status
            workspace_name: Filter by workspace

        Returns:
            List of FeatureOrchestration objects matching filters
        """
        features = list(self.features.values())

        if status:
            features = [f for f in features if f.status == status]

        if workspace_name:
            features = [f for f in features if f.workspace_name == workspace_name]

        # Sort by last_active (most recent first)
        features.sort(key=lambda f: f.last_active, reverse=True)
        return features

    class Config:
        json_encoders = {datetime: lambda v: v.isoformat()}
