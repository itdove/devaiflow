"""Factory for creating AI agent clients.

This module provides a factory function for creating the appropriate agent client
based on configuration. It follows the same pattern as create_issue_tracker_client
from devflow/issue_tracker/__init__.py.

The ``AGENT_REGISTRY`` dict is the single source of truth for all backend
metadata.  Derived constants (``SUPPORTED_BACKENDS``, ``AGENT_DISPLAY_NAMES``,
``SELF_ID_BACKENDS``) are computed from it for backward compatibility.
"""

import time
import uuid
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from devflow.agent.aider_agent import AiderAgent
from devflow.agent.claude_agent import ClaudeAgent
from devflow.agent.continue_agent import ContinueAgent
from devflow.agent.crush_agent import CrushAgent
from devflow.agent.cursor_agent import CursorAgent
from devflow.agent.diagnostics import AgentLaunchError, failure_from_process
from devflow.agent.github_copilot_agent import GitHubCopilotAgent
from devflow.agent.interface import AgentInterface
from devflow.agent.kilo_agent import KiloAgent, KiloSessionQueryError
from devflow.agent.ollama_claude_agent import OllamaClaudeAgent
from devflow.agent.opencode_agent import OpenCodeAgent, OpenCodeSessionQueryError
from devflow.agent.pi_agent import PiAgent
from devflow.agent.windsurf_agent import WindsurfAgent
from devflow.utils.clone_lifecycle import TemporaryDirectoryInUseError, temporary_directory_lock

# ---------------------------------------------------------------------------
# Unified agent metadata registry
# ---------------------------------------------------------------------------
# Every supported backend has exactly one entry here.  Aliases (e.g.
# "copilot" -> "github-copilot") live in AGENT_ALIASES below.
#
# Fields:
#   display_name  – human-readable name shown in messages/tables
#   description   – one-line agent description
#   cli_binary    – executable used for subprocess AI operations
#   cli_command   – executable checked for install detection
#   project_url   – agent project URL (for "Generated with" attribution)
#   install_url   – installation docs URL
#   status        – "fully-tested" or "experimental"
#   self_id       – True if the agent generates its own session IDs
#   features      – capability flags
#   profile_arguments – "pass-through" or "unsupported" for profile argv tokens
#   notes         – (optional) extra context
# ---------------------------------------------------------------------------

AGENT_REGISTRY: Dict[str, Dict[str, Any]] = {
    "claude": {
        "display_name": "Claude Code",
        "description": "Anthropic's official Claude Code CLI",
        "cli_binary": "claude",
        "cli_command": "claude",
        "project_url": "https://claude.ai/code",
        "install_url": "https://docs.claude.com/en/docs/claude-code/installation",
        "status": "fully-tested",
        "self_id": False,
        "features": {
            "session_management": True,
            "conversation_export": True,
            "message_counting": True,
            "resume_support": True,
            "skills_support": True,
            "session_title": True,
        },
        "profile_arguments": "pass-through",
    },
    "ollama": {
        "display_name": "Ollama + Claude Code",
        "description": "Local models via Ollama with Claude Code interface",
        "cli_binary": "claude",
        "cli_command": "ollama",
        "project_url": "https://claude.ai/code",
        "install_url": "https://ollama.ai/download",
        "status": "fully-tested",
        "self_id": False,
        "features": {
            "session_management": True,
            "conversation_export": True,
            "message_counting": True,
            "resume_support": True,
            "skills_support": True,
        },
        "profile_arguments": "pass-through",
        "notes": "Requires both 'ollama' and 'claude' CLI tools",
    },
    "github-copilot": {
        "display_name": "GitHub Copilot",
        "description": "GitHub Copilot in VS Code",
        "cli_binary": "claude",
        "cli_command": "code",
        "project_url": "https://github.com/features/copilot",
        "install_url": "https://code.visualstudio.com/",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "unsupported",
        "notes": "Limited integration - experimental support only",
    },
    "cursor": {
        "display_name": "Cursor",
        "description": "Cursor AI editor",
        "cli_binary": "claude",
        "cli_command": "cursor",
        "project_url": "https://cursor.com",
        "install_url": "https://cursor.sh/",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "unsupported",
        "notes": "Limited integration - experimental support only",
    },
    "windsurf": {
        "display_name": "Windsurf",
        "description": "Windsurf (Codeium) editor",
        "cli_binary": "claude",
        "cli_command": "windsurf",
        "project_url": "https://codeium.com/windsurf",
        "install_url": "https://codeium.com/windsurf",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "unsupported",
        "notes": "Limited integration - experimental support only",
    },
    "aider": {
        "display_name": "Aider",
        "description": "AI pair programming in terminal",
        "cli_binary": "aider",
        "cli_command": "aider",
        "project_url": "https://aider.chat",
        "install_url": "https://aider.chat/docs/install.html",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "pass-through",
        "notes": "Git-first approach with chat history files",
    },
    "continue": {
        "display_name": "Continue",
        "description": "VS Code extension for AI assistance",
        "cli_binary": "claude",
        "cli_command": "code",
        "project_url": "https://continue.dev",
        "install_url": "https://continue.dev/docs/quickstart",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "unsupported",
        "notes": "VS Code extension - limited CLI integration",
    },
    "crush": {
        "display_name": "Crush",
        "description": "Crush AI coding assistant",
        "cli_binary": "claude",
        "cli_command": "crush",
        "project_url": "https://crush.ai",
        "install_url": "https://crush.ai",
        "status": "experimental",
        "self_id": False,
        "features": {
            "session_management": False,
            "conversation_export": False,
            "message_counting": False,
            "resume_support": False,
            "skills_support": False,
        },
        "profile_arguments": "pass-through",
        "notes": "Limited integration - experimental support only",
    },
    "opencode": {
        "display_name": "OpenCode",
        "description": "Open source terminal AI coding agent by Anomaly (multi-provider)",
        "cli_binary": "opencode",
        "cli_command": "opencode",
        "project_url": "https://opencode.ai",
        "install_url": "https://opencode.ai",
        "status": "experimental",
        "self_id": True,
        "features": {
            "session_management": True,
            "conversation_export": True,
            "message_counting": True,
            "resume_support": True,
            "skills_support": False,
            "session_title": True,
        },
        "profile_arguments": "pass-through",
    },
    "kilo": {
        "display_name": "Kilo Code",
        "description": "Kilo CLI coding agent with multi-provider support",
        "cli_binary": "kilo",
        "cli_command": "kilo",
        "project_url": "https://kilo.ai",
        "install_url": "https://kilo.ai/docs/code-with-ai/platforms/cli",
        "status": "experimental",
        "self_id": True,
        "features": {
            "session_management": True,
            "conversation_export": False,
            "message_counting": True,
            "resume_support": True,
            "skills_support": True,
            "session_title": True,
        },
        "profile_arguments": "pass-through",
        "notes": (
            "Kilo-specific session and daemon lifecycle; portable DAF transcript backup "
            "and structured token statistics are unavailable"
        ),
    },
    "codex": {
        "display_name": "Codex",
        "description": "OpenAI Codex CLI coding assistant",
        "cli_binary": "codex",
        "cli_command": "codex",
        "project_url": "https://github.com/openai/codex",
        "install_url": "https://github.com/openai/codex",
        "status": "experimental",
        "self_id": True,
        "features": {
            "session_management": True,
            "conversation_export": True,
            "message_counting": True,
            "resume_support": True,
            "skills_support": False,
        },
        "profile_arguments": "pass-through",
        "notes": "Requires 'codex' CLI tool from OpenAI",
    },
    "pi": {
        "display_name": "Pi",
        "description": "Pi.dev terminal coding agent",
        "cli_binary": "pi",
        "cli_command": "pi",
        "project_url": "https://pi.dev",
        "install_url": "https://pi.dev/docs/installation",
        "status": "experimental",
        "self_id": True,
        "features": {
            "session_management": True,
            "conversation_export": True,
            "message_counting": True,
            "resume_support": True,
            "skills_support": True,
            "session_title": True,
        },
        "profile_arguments": "pass-through",
        "notes": "Requires the 'pi' CLI from pi.dev",
    },
}

AGENT_ALIASES: Dict[str, str] = {
    "ollama-claude": "ollama",
    "copilot": "github-copilot",
    "opencode-ai": "opencode",
    "pi-coding-agent": "pi",
}

# ---------------------------------------------------------------------------
# Derived constants (backward-compatible)
# ---------------------------------------------------------------------------

SUPPORTED_BACKENDS: List[str] = list(AGENT_REGISTRY) + list(AGENT_ALIASES)

AGENT_DISPLAY_NAMES: Dict[str, str] = {
    name: entry["display_name"] for name, entry in AGENT_REGISTRY.items()
}
for _alias, _canonical in AGENT_ALIASES.items():
    AGENT_DISPLAY_NAMES[_alias] = AGENT_REGISTRY[_canonical]["display_name"]

SELF_ID_BACKENDS: tuple = tuple(
    name for name, entry in AGENT_REGISTRY.items() if entry.get("self_id")
) + tuple(
    alias for alias, canonical in AGENT_ALIASES.items()
    if AGENT_REGISTRY[canonical].get("self_id")
)

PENDING_CAPTURE_PLACEHOLDER = "pending-capture"
_SESSION_CAPTURE_POLL_ATTEMPTS = 10
_SESSION_CAPTURE_POLL_INTERVAL = 0.1
OPENCODE_CAPTURE_TIMEOUT = 10.0
# Keep separate backend budgets so startup-latency changes for one CLI do not
# silently change the other adapter's bounded session-capture behavior.
KILO_CAPTURE_TIMEOUT = 10.0


class _FailedSessionSnapshot(set[str]):
    """An unavailable baseline must never be mistaken for an empty baseline."""

    def __init__(self, error: str) -> None:
        super().__init__()
        self.error = error


def _resolve_alias(backend: str) -> str:
    """Resolve an alias to its canonical backend name."""
    return AGENT_ALIASES.get(backend.lower(), backend.lower())


def _capture_timeout(agent_backend: str) -> float:
    """Return the bounded native-session capture budget for a backend."""
    if _resolve_alias(agent_backend) == "kilo":
        return KILO_CAPTURE_TIMEOUT
    return OPENCODE_CAPTURE_TIMEOUT


def get_agent_metadata(backend: str) -> Dict[str, Any]:
    """Get the full metadata dict for a backend, resolving aliases.

    Returns an empty dict for unknown backends.
    """
    return AGENT_REGISTRY.get(_resolve_alias(backend), {})


def get_agent_cli_binary(backend: Optional[str] = None) -> str:
    """Get the CLI binary name used for subprocess AI operations.

    Args:
        backend: Agent backend identifier. Defaults to "claude".

    Returns:
        CLI binary name (e.g., "claude", "opencode", "aider")
    """
    meta = get_agent_metadata(backend or "claude")
    return meta.get("cli_binary", "claude")


def get_agent_project_url(backend: Optional[str] = None) -> str:
    """Get the project URL for a backend (used in attribution).

    Args:
        backend: Agent backend identifier. Defaults to "claude".

    Returns:
        Project URL string, or empty string if unknown.
    """
    meta = get_agent_metadata(backend or "claude")
    return meta.get("project_url", "")


def get_generated_with_line(backend: Optional[str] = None) -> str:
    """Build the 'Generated with' attribution line for commits and PRs.

    Args:
        backend: Agent backend identifier. Defaults to "claude".

    Returns:
        Attribution string like '🤖 Generated with [Claude Code](https://claude.ai/code)'
    """
    agent_name = get_agent_display_name(backend)
    url = get_agent_project_url(backend)
    if url:
        return f"🤖 Generated with [{agent_name}]({url})"
    return f"🤖 Generated with {agent_name}"


def resolve_agent_backend(
    cli_override: Optional[str] = None,
    session=None,
    config=None,
    model_profile: Optional[str] = None,
) -> str:
    """Resolve the internal agent adapter from the selected model profile.

    Session commands expose only ``--model-profile``. The selected profile
    supplies the adapter; session metadata and the built-in Claude adapter are
    retained only for internal resume/fallback behavior.

    Args:
        cli_override: Internal override for non-session integrations. It is not
            exposed as a session command option.
        session: Session object with an ``agent_backend`` attribute.
        config: Config object with an ``agent_backend`` attribute.
        model_profile: Explicit profile name from the current command.

    Returns:
        Resolved backend identifier, never ``None``.
    """
    if cli_override:
        return cli_override

    if config:
        from devflow.utils.model_provider import get_profile_agent_backend

        profile_name = model_profile
        if profile_name is None and session:
            profile_name = getattr(session, "model_profile", None)
        profile_backend = get_profile_agent_backend(config, profile_name=profile_name)
        if profile_backend:
            return profile_backend

    if session:
        backend = getattr(session, "agent_backend", None)
        if backend:
            return backend
    if config:
        backend = getattr(config, "agent_backend", None)
        if backend:
            return backend
    return "claude"


def is_self_id_backend(backend: str) -> bool:
    """Check if an agent backend generates its own session IDs.

    Some agents (like OpenCode) generate their own session IDs during launch
    (e.g., ``ses_...`` format). For these backends, we use a placeholder
    instead of a pre-generated UUID and capture the real ID after launch.

    Args:
        backend: Agent backend identifier (e.g., "opencode", "claude")

    Returns:
        True if the backend generates its own session IDs
    """
    return backend.lower() in SELF_ID_BACKENDS


def _is_valid_native_session_id(backend: str, session_id: Any) -> bool:
    """Validate native IDs without conflating independent agent databases."""
    canonical_backend = _resolve_alias(backend)
    if canonical_backend == "kilo":
        return KiloAgent._valid_session_id(session_id)
    if canonical_backend == "opencode":
        # Preserve OpenCode's historical acceptance of its ``ses`` IDs.
        return isinstance(session_id, str) and session_id.startswith("ses")
    return False


def generate_agent_session_id(agent_backend: str) -> str:
    """Generate a session ID appropriate for the agent backend.

    For most agents (Claude, Copilot, etc.), returns a UUID4 string.
    For agents that generate their own session IDs (OpenCode), returns
    a placeholder that will be replaced after launch via capture logic.

    Args:
        agent_backend: Agent backend identifier

    Returns:
        UUID string or placeholder depending on backend

    Examples:
        >>> generate_agent_session_id("claude")  # Returns UUID like "4b0eea04-..."
        >>> generate_agent_session_id("opencode")  # Returns "pending-capture"
    """
    if is_self_id_backend(agent_backend):
        return PENDING_CAPTURE_PLACEHOLDER
    return str(uuid.uuid4())


def is_pending_capture(session_id: str) -> bool:
    """Check if a session ID is the pending-capture placeholder.

    Args:
        session_id: Session ID to check

    Returns:
        True if the session ID is a pending-capture placeholder
    """
    return session_id == PENDING_CAPTURE_PLACEHOLDER


def snapshot_agent_sessions(
    agent: AgentInterface,
    agent_backend: str,
    launch_dir: str,
    isolated_workspace: bool = False,
) -> Set[str]:
    """Take a snapshot of existing agent sessions before launch.

    For agents that generate their own session IDs (like OpenCode), this
    captures the set of existing sessions so we can detect newly created
    sessions after launch by computing the set difference.

    Args:
        agent: Agent client instance
        agent_backend: Agent backend identifier
        launch_dir: Directory where the agent will be launched

    Returns:
        Set of existing session IDs (empty for non-self-ID backends)
    """
    if not is_self_id_backend(agent_backend) or not launch_dir:
        return set()
    try:
        if isinstance(agent, OpenCodeAgent):
            return agent.get_existing_sessions(
                launch_dir, timeout=OPENCODE_CAPTURE_TIMEOUT, strict=True
            )
        if isinstance(agent, KiloAgent):
            return agent.get_existing_sessions(
                launch_dir,
                timeout=KILO_CAPTURE_TIMEOUT,
                strict=True,
                isolated_workspace=isolated_workspace,
            )
        return agent.get_existing_sessions(launch_dir)
    except (OpenCodeSessionQueryError, KiloSessionQueryError) as exc:
        return _FailedSessionSnapshot(str(exc))
    except Exception:
        canonical_backend = _resolve_alias(agent_backend)
        if canonical_backend in {"opencode", "kilo"}:
            return _FailedSessionSnapshot(
                f"{get_agent_display_name(canonical_backend)} pre-launch session query failed"
            )
        return set()


def capture_agent_session_id(
    agent: AgentInterface,
    agent_backend: str,
    launch_dir: str,
    active_conv,
    sessions_before: Set[str],
    quiet: bool = False,
    timeout: Optional[float] = None,
    isolated_workspace: bool = False,
) -> bool:
    """Capture the real session ID after agent launch.

    For agents that generate their own session IDs (like OpenCode), this
    compares session lists before and after launch to find the new session.
    Updates ``active_conv.ai_agent_session_id`` only when exactly one new
    session can be identified; ambiguous results leave the capture placeholder
    intact for a later verified retry.

    Args:
        agent: Agent client instance
        agent_backend: Agent backend identifier
        launch_dir: Directory where the agent was launched
        active_conv: Active conversation object to update
        sessions_before: Session snapshot taken before launch
        quiet: Suppress capture messages when the agent launch already failed
        timeout: Optional total native-session discovery budget, including query
            execution. Defaults to the backend-specific bounded budget.

    Returns:
        True if a new session ID was captured and stored
    """
    if not is_self_id_backend(agent_backend) or not launch_dir or not active_conv:
        return False
    canonical_backend = _resolve_alias(agent_backend)
    opencode_backend = canonical_backend == "opencode"
    kilo_backend = canonical_backend == "kilo"
    database_backend = opencode_backend or kilo_backend
    if timeout is None:
        timeout = _capture_timeout(agent_backend)
    existing_id = active_conv.ai_agent_session_id
    if database_backend and _is_valid_native_session_id(agent_backend, existing_id):
        # Explicit/pre-created native identity is stronger evidence than a list
        # difference. Never rediscover it, overwrite it, or warn about capture.
        return True
    from rich.console import Console

    console = Console()

    # File-backed agents can flush after exit, and OpenCode's database-backed
    # session list can show the same delay.  Keep the grace period scoped to
    # those backends so other self-ID adapters retain their existing lifecycle.
    file_backed = agent.uses_file_based_sessions() is True
    attempts = _SESSION_CAPTURE_POLL_ATTEMPTS if file_backed or database_backend else 1
    new_sessions: Set[str] = set()
    observations = 0
    started = time.monotonic()
    deadline = started + timeout
    observation_window = (_SESSION_CAPTURE_POLL_ATTEMPTS - 1) * _SESSION_CAPTURE_POLL_INTERVAL
    observation_deadline = started + observation_window
    try:
        if isinstance(sessions_before, _FailedSessionSnapshot):
            query_error = (
                KiloSessionQueryError if kilo_backend else OpenCodeSessionQueryError
            )
            raise query_error(
                f"Pre-launch snapshot unavailable: {sessions_before.error}"
            )
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if database_backend and remaining <= 0:
                break
            if isinstance(agent, OpenCodeAgent):
                sessions_after = agent.get_existing_sessions(
                    launch_dir, timeout=remaining, strict=True
                )
            elif isinstance(agent, KiloAgent):
                sessions_after = agent.get_existing_sessions(
                    launch_dir,
                    timeout=remaining,
                    strict=True,
                    isolated_workspace=isolated_workspace,
                )
            else:
                sessions_after = agent.get_existing_sessions(launch_dir)
            if database_backend and time.monotonic() > deadline:
                raise RuntimeError(
                    f"{get_agent_display_name(canonical_backend)} session query exceeded the capture budget"
                )
            observations += 1
            current_new_sessions = sessions_after - sessions_before
            if database_backend:
                # Keep scanning the short grace period so a second concurrent
                # session cannot arrive after the first candidate is seen.
                new_sessions.update(current_new_sessions)
            else:
                new_sessions = current_new_sessions

            if (database_backend and len(new_sessions) > 1) or (
                not database_backend and new_sessions
            ):
                break

            if database_backend and attempt >= 1 and time.monotonic() >= observation_deadline:
                # Query execution counts toward the ambiguity grace period too.
                # Two slow successful observations can cover it without starting
                # another expensive CLI just to reach a fixed query count.
                break

            if attempt < attempts - 1:
                # Agents may flush their session after the process exits.
                interval = _SESSION_CAPTURE_POLL_INTERVAL
                if database_backend:
                    interval = min(interval, max(0, deadline - time.monotonic()))
                if interval:
                    time.sleep(interval)

        if new_sessions:
            if len(new_sessions) > 1:
                if not quiet:
                    console.print(
                        f"[yellow]Warning: Multiple new {agent.get_agent_name()} sessions detected "
                        f"({len(new_sessions)}). Unable to identify the current session safely. "
                        f"Leaving the session ID as {PENDING_CAPTURE_PLACEHOLDER}; "
                        "verify the native ID before reopening. No replacement was selected.[/yellow]"
                    )
                return False

            if database_backend and observations < 2:
                raise RuntimeError(
                    f"{get_agent_display_name(canonical_backend)} capture budget expired "
                    "before a second observation could verify identity"
                )
            real_session_id = next(iter(new_sessions))
            active_conv.ai_agent_session_id = real_session_id
            if not quiet:
                console.print(
                    f"[dim]Captured {agent.get_agent_name()} session ID: {real_session_id}[/dim]"
                )
            return True
        else:
            if not quiet:
                console.print(
                    f"[yellow]Warning: No new {agent.get_agent_name()} sessions detected "
                    "within the capture budget. The native ID remains unverified; "
                    "verify it before reopening. No automatic recovery is promised.[/yellow]"
                )
            return False
    except Exception as e:
        if not quiet:
            detail = str(e)
            if database_backend and not isinstance(
                e, (OpenCodeSessionQueryError, KiloSessionQueryError)
            ):
                detail = (
                    f"{get_agent_display_name(canonical_backend)} session query failed; "
                    "verify the session-list command"
                )
            console.print(
                f"[yellow]Warning: Failed to capture {agent.get_agent_name()} session ID: "
                f"{detail}. Native identity was not changed.[/yellow]"
            )
        return False


def sync_kilo_session_title(
    agent: KiloAgent,
    session_id: str,
    display_name: str,
    project_path: str,
    env: Optional[Dict[str, str]] = None,
    managed_path: str | None = None,
) -> bool:
    """Apply a DAF title to a captured Kilo full-TUI session.

    Full-TUI launches cannot receive a title flag.  Once a project-scoped native
    ID is verified, retry the title API once for transient startup failures.
    Failure leaves the verified native session available and never changes its
    identity.
    """
    title_env = dict(env or {})
    if managed_path:
        title_env["KILO_NO_DAEMON"] = "1"
    title_updated = False
    for attempt in range(2):
        try:
            title_updated = agent.update_session_title(
                session_id,
                display_name,
                project_path,
                title_env,
            )
        except (OSError, RuntimeError, ValueError):
            logging.getLogger(__name__).debug(
                "Unable to synchronize the captured Kilo session title",
                exc_info=True,
            )
        if title_updated:
            return True
        if attempt == 0:
            time.sleep(0.1)
    logging.getLogger(__name__).warning(
        "Unable to synchronize the captured Kilo session title; "
        "the native session remains available"
    )
    return False


def launch_and_capture(
    agent: AgentInterface,
    agent_backend: str,
    project_path: str,
    active_conversation,
    *,
    initial_prompt: str,
    session_id: str,
    model_provider_profile: Optional[Dict[str, Any]] = None,
    workspace_path: Optional[str] = None,
    config: Any = None,
    env: Optional[Dict[str, str]] = None,
    headless: bool = False,
    auto_approve: bool = False,
    reasoning_effort: Optional[str] = None,
    model_override: Optional[str] = None,
    display_name: Optional[str] = None,
    session: Any = None,
    phase: str = "launch",
    on_session_id: Callable[[str], None] | None = None,
    on_launch: Callable[[], None] | None = None,
) -> None:
    """Snapshot sessions, launch agent, wait for exit, capture session ID.

    Wraps the standard agent launch lifecycle used by all daf commands:
    snapshot existing sessions, launch via ``launch_with_prompt``, wait
    for exit, then capture any newly created session ID.

    Callers should wrap this in their own try/finally for command-specific
    post-exit cleanup (updating session status, ending work sessions, etc.).
    OpenCode forwards its launch-proven ID before starting the child;
    ``on_session_id`` can persist it before an interruption is possible.
    ``on_launch`` persists launch intent after preflight, before native creation
    or child startup. OpenCode defers it past read-only adapter validation. A
    callback failure aborts launch.
    """
    managed_path: str | None = getattr(active_conversation, "worktree_path", None) or getattr(
        active_conversation, "temp_directory", None
    )
    if not isinstance(managed_path, str):
        managed_path = None
    known_native_id = _is_valid_native_session_id(agent_backend, session_id)
    sessions_before = (
        set()
        if known_native_id
        else snapshot_agent_sessions(
            agent,
            agent_backend,
            project_path,
            isolated_workspace=bool(managed_path),
        )
    )
    launch_failed = False
    launch_attempted = False
    temp_directory = None

    def begin_launch() -> None:
        """Persist intent before the first potentially stateful adapter operation."""
        nonlocal launch_attempted
        if on_launch:
            on_launch()
        launch_attempted = True

    try:
        launch_display_name = None
        supports_session_title = get_agent_metadata(agent_backend).get(
            "features", {}
        ).get("session_title", False)
        if display_name and supports_session_title:
            launch_display_name = display_name
        launch_kwargs: Dict[str, Any] = dict(
            project_path=project_path,
            initial_prompt=initial_prompt,
            session_id=session_id,
            model_provider_profile=model_provider_profile,
            skills_dirs=None,
            workspace_path=workspace_path,
            config=config,
            env=env,
            headless=headless,
            auto_approve=auto_approve,
            display_name=launch_display_name,
        )
        if _resolve_alias(agent_backend) in {"opencode", "kilo"}:

            def remember_session_id(native_id: str) -> None:
                """Associate only the ID explicitly used by this launch."""
                if not _is_valid_native_session_id(agent_backend, native_id):
                    raise ValueError(
                        f"Refusing an invalid {get_agent_display_name(agent_backend)} launch session ID"
                    )
                if active_conversation:
                    current_id = active_conversation.ai_agent_session_id
                    if (
                        isinstance(current_id, str)
                        and _is_valid_native_session_id(agent_backend, current_id)
                        and current_id != native_id
                    ):
                        raise ValueError(
                            f"Refusing to replace an already-known {get_agent_display_name(agent_backend)} session ID"
                        )
                    active_conversation.ai_agent_session_id = native_id
                if on_session_id:
                    on_session_id(native_id)

            launch_kwargs["on_session_id"] = remember_session_id
            if isinstance(agent, (OpenCodeAgent, KiloAgent)):
                launch_kwargs["on_launch"] = begin_launch
        if not reasoning_effort and model_provider_profile:
            reasoning_effort = model_provider_profile.get("reasoning_effort")
        if reasoning_effort:
            launch_kwargs["reasoning_effort"] = reasoning_effort
        if model_override:
            launch_kwargs["model_override"] = model_override
        if managed_path and _resolve_alias(agent_backend) in {"opencode", "kilo"}:
            # These CLIs can attach to persistent shared services. Their adapters
            # must keep managed workspaces on a private process lifecycle.
            launch_kwargs["isolated_workspace"] = True
        if managed_path:
            from devflow.utils.clone_cache import CloneCache

            CloneCache(config).use(Path(managed_path))
        with temporary_directory_lock(managed_path):
            if managed_path and not Path(managed_path).is_dir():
                workspace_kind = (
                    "Managed worktree"
                    if getattr(active_conversation, "worktree_path", None)
                    else "Cached clone"
                )
                raise FileNotFoundError(
                    f"{workspace_kind} disappeared; retry daf open to restore it"
                )
            if "on_launch" not in launch_kwargs:
                begin_launch()
            process = agent.launch_with_prompt(**launch_kwargs)
            if isinstance(agent, KiloAgent) and not headless and launch_display_name:
                # Kilo creates the full-TUI session while the UI is still open.
                # Capture it now so the native title is corrected immediately;
                # the post-exit capture below remains a safe fallback.
                early_previous_id = getattr(
                    active_conversation, "ai_agent_session_id", None
                )
                early_captured = capture_agent_session_id(
                    agent,
                    agent_backend,
                    project_path,
                    active_conversation,
                    sessions_before,
                    quiet=True,
                    isolated_workspace=bool(managed_path),
                )
                early_native_id = getattr(
                    active_conversation, "ai_agent_session_id", None
                )
                if (
                    early_captured
                    and isinstance(early_native_id, str)
                    and early_native_id != early_previous_id
                ):
                    if on_session_id:
                        on_session_id(early_native_id)
                    sync_kilo_session_title(
                        agent,
                        early_native_id,
                        launch_display_name,
                        project_path,
                        env,
                        managed_path,
                    )
            agent.wait_for_exit(process, headless)
        return_code = getattr(process, "returncode", None)
        if isinstance(return_code, int) and return_code != 0:
            launch_failed = True
            executable = get_agent_metadata(agent_backend).get(
                "cli_command", agent.get_agent_name()
            )
            raise AgentLaunchError(
                failure_from_process(
                    process,
                    backend=agent_backend,
                    display_name=get_agent_display_name(agent_backend),
                    phase=phase,
                    executable=executable,
                    env=env,
                    profile=model_provider_profile,
                )
            )
    except Exception:
        launch_failed = True
        raise
    finally:
        if launch_attempted and managed_path:
            try:
                from devflow.utils.clone_cache import CloneCache

                CloneCache(config).use(Path(managed_path))
            except (OSError, TemporaryDirectoryInUseError):
                logging.getLogger(__name__).warning("Could not refresh clone cache activity")
        if launch_attempted:
            previous_native_id = getattr(
                active_conversation, "ai_agent_session_id", None
            )
            captured = capture_agent_session_id(
                agent,
                agent_backend,
                project_path,
                active_conversation,
                sessions_before,
                quiet=launch_failed,
                isolated_workspace=bool(managed_path),
            )
            captured_native_id = getattr(
                active_conversation, "ai_agent_session_id", None
            )
            if (
                captured
                and isinstance(agent, KiloAgent)
                and captured_native_id
                and captured_native_id != previous_native_id
            ):
                if on_session_id:
                    on_session_id(captured_native_id)
                if not headless and display_name:
                    # Kilo's full TUI auto-submits --prompt only from its home
                    # route. Starting with a pre-created --session bypasses
                    # that route, so title prompted sessions after capture.
                    sync_kilo_session_title(
                        agent,
                        captured_native_id,
                        display_name,
                        project_path,
                        env,
                        managed_path,
                    )
        if (
            not launch_failed
            and session
            and active_conversation
            and is_self_id_backend(agent_backend)
        ):
            sid = active_conversation.ai_agent_session_id
            if sid and sid != "pending-capture" and not session.model_id:
                detected_model = agent.get_session_model_id(sid, project_path)
                if detected_model:
                    from rich.console import Console as _Console
                    _Console().print(f"[dim]Detected model: {detected_model}[/dim]")
                    session.model_id = detected_model


def get_agent_display_name(backend: Optional[str] = None) -> str:
    """Get the human-readable display name for an agent backend.

    Args:
        backend: Agent backend identifier (e.g., "claude", "opencode").
                 If None, defaults to "claude".

    Returns:
        Human-readable name (e.g., "Claude Code", "OpenCode")

    Examples:
        >>> get_agent_display_name("claude")
        'Claude Code'
        >>> get_agent_display_name("opencode")
        'OpenCode'
        >>> get_agent_display_name("github-copilot")
        'GitHub Copilot'
        >>> get_agent_display_name(None)
        'Claude Code'
    """
    if backend is None:
        backend = "claude"
    return AGENT_DISPLAY_NAMES.get(backend.lower(), backend)


def validate_agent_backend(backend: str) -> str:
    """Validate and normalize an agent backend name.

    Args:
        backend: Agent backend name to validate

    Returns:
        Lowercased backend name

    Raises:
        click.BadParameter: If backend is not supported
    """
    import click

    normalized = backend.lower()
    if normalized not in SUPPORTED_BACKENDS:
        raise click.BadParameter(
            f"Unsupported agent backend: '{backend}'. "
            f"Supported: {', '.join(sorted(set(SUPPORTED_BACKENDS) - set(AGENT_ALIASES)))}"
        )
    return normalized


def create_agent_client(backend: str = "claude", agent_home: Optional[Path] = None) -> AgentInterface:
    """Create an agent client for the specified backend.

    Args:
        backend: Agent backend to use ("claude", "ollama", "github-copilot", "cursor", "windsurf", "aider", "continue", "crush", "opencode", "kilo", "codex")
        agent_home: Optional custom home directory for the agent

    Returns:
        AgentInterface implementation for the specified backend

    Raises:
        ValueError: If backend is not supported

    Examples:
        >>> # Create Claude Code agent
        >>> agent = create_agent_client("claude")
        >>> agent.get_agent_name()
        'claude'

        >>> # Create Ollama + Claude Code agent (local models)
        >>> agent = create_agent_client("ollama")
        >>> agent.get_agent_name()
        'ollama'

        >>> # Create GitHub Copilot agent
        >>> agent = create_agent_client("github-copilot")
        >>> agent.get_agent_name()
        'github-copilot'

        >>> # Create Cursor agent
        >>> agent = create_agent_client("cursor")
        >>> agent.get_agent_name()
        'cursor'

        >>> # Create Windsurf agent
        >>> agent = create_agent_client("windsurf")
        >>> agent.get_agent_name()
        'windsurf'

        >>> # Create Aider agent
        >>> agent = create_agent_client("aider")
        >>> agent.get_agent_name()
        'aider'

        >>> # Create Continue agent
        >>> agent = create_agent_client("continue")
        >>> agent.get_agent_name()
        'continue'

        >>> # Create Crush agent
        >>> agent = create_agent_client("crush")
        >>> agent.get_agent_name()
        'crush'

        >>> # Create OpenCode agent
        >>> agent = create_agent_client("opencode")
        >>> agent.get_agent_name()
        'opencode'

        >>> # Create a Pi agent
        >>> agent = create_agent_client("pi")
        >>> agent.get_agent_name()
        'pi'

        >>> # Create with custom home directory
        >>> agent = create_agent_client("claude", Path("/custom/path"))

    Note:
        Only Claude Code and Ollama have been fully tested. Other agents (GitHub Copilot,
        Cursor, Windsurf, Aider, Continue, Crush, OpenCode, Kilo, Codex, and Pi) are experimental and may have
        limitations in session management, conversation export, and message counting capabilities.
    """
    backend = backend.lower()

    if backend == "claude":
        return ClaudeAgent(claude_dir=agent_home)
    elif backend in ("ollama", "ollama-claude"):
        return OllamaClaudeAgent(ollama_dir=agent_home)
    elif backend in ("github-copilot", "copilot"):
        return GitHubCopilotAgent(copilot_dir=agent_home)
    elif backend == "cursor":
        return CursorAgent(cursor_dir=agent_home)
    elif backend == "windsurf":
        return WindsurfAgent(windsurf_dir=agent_home)
    elif backend == "aider":
        return AiderAgent(aider_dir=agent_home)
    elif backend == "continue":
        return ContinueAgent(continue_dir=agent_home)
    elif backend == "crush":
        return CrushAgent(crush_dir=agent_home)
    elif backend in ("opencode", "opencode-ai"):
        return OpenCodeAgent(opencode_dir=agent_home)
    elif backend == "kilo":
        return KiloAgent(kilo_dir=agent_home)
    elif backend == "codex":
        from devflow.agent.codex_agent import CodexAgent
        return CodexAgent(codex_dir=agent_home)
    elif backend in ("pi", "pi-coding-agent"):
        return PiAgent(pi_dir=agent_home)
    else:
        raise ValueError(
            f"Unsupported agent backend: {backend}. "
            f"Supported backends: {', '.join(AGENT_REGISTRY)}"
        )
