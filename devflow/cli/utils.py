"""Common utility functions for CLI commands."""

import functools
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

import click
import requests
from rich.console import Console
from rich.prompt import Confirm, IntPrompt

from devflow.agent.factory import resolve_agent_backend
from devflow.config.models import Config, ConversationContext, Session
from devflow.jira import JiraClient
from devflow.session.manager import SessionManager
from devflow.utils.backend_detection import detect_backend_from_key

console = Console()


def reset_terminal_after_tui() -> None:
    """Reset terminal state after a TUI-based agent (e.g. OpenCode) exits.

    TUI agents use the alternate screen buffer and may not fully restore
    terminal state on exit. This resets the terminal to a known-good state
    so subsequent CLI output renders correctly.

    Safe to call after any agent — these operations are no-ops when the
    terminal is already in normal state. Silently skipped in non-TTY
    environments (CI, tests, pipes).
    """
    import subprocess

    try:
        if not sys.stdout.isatty():
            return
        sys.stdout.write("\033[?1049l")  # exit alternate screen buffer
        sys.stdout.write("\033[0m")  # reset text attributes
        sys.stdout.write("\033[?25h")  # ensure cursor is visible
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    try:
        subprocess.run(
            ["stty", "sane"],
            stdin=sys.stdin,
            stdout=sys.stdout,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, FileNotFoundError):
        pass

    # A TUI may leave its final key sequence (for example, Ctrl+C or an
    # escape sequence) queued in the terminal input buffer.  If that byte is
    # still present when Rich asks the post-session question, it is treated
    # as an invalid answer and the prompt is shown again.  Flush only queued
    # input; output and terminal settings have already been restored above.
    try:
        import termios

        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (ImportError, AttributeError, OSError, ValueError):
        # Non-POSIX platforms, redirected input, and closed file descriptors
        # should not prevent session cleanup from completing.
        pass


def clear_screen_after_tui() -> None:
    """Move cursor below the TUI exit splash so daf output prints cleanly.

    TUI agents (e.g. OpenCode, Crush) print exit splash art (logo,
    session info). The cursor may end up in the middle of that splash.
    If daf prints from there, the output overlaps and looks garbled.

    Instead of clearing the screen (which destroys the nice-looking
    splash), this moves the cursor to the bottom of the terminal and
    starts a new line so daf's messages appear cleanly below.

    Only call this for agents where ``agent.uses_tui()`` returns True.

    Silently skipped in non-TTY environments (CI, tests, pipes).
    """
    try:
        if not sys.stdout.isatty():
            return
        sys.stdout.write("\033[999B")  # move cursor to bottom of screen
        sys.stdout.write("\n")         # start a fresh line
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def check_outside_ai_session() -> None:
    """Check if running inside an AI agent session and exit with error if so.

    This function checks for the DEVAIFLOW_IN_SESSION or AI_AGENT_SESSION_ID environment
    variables and exits with a clear error message if the command is run inside an AI
    agent session.

    This prevents data integrity issues from:
    - Nested session creation
    - Concurrent metadata modifications
    - Session state corruption

    Use this function for commands that modify session state but may have
    read-only modes (like daf release --dry-run).

    Raises:
        SystemExit: If running inside an AI agent session (exits with code 1)
    """
    if os.environ.get("DEVAIFLOW_IN_SESSION") or os.environ.get("AI_AGENT_SESSION_ID"):
        console.print("[red]Error: Cannot run this command while inside an AI agent session[/red]")
        console.print()
        console.print("[yellow]Why this fails:[/yellow]")
        console.print("  Running this command inside an AI session would cause data integrity issues,")
        console.print("  including nested sessions, concurrent modifications, and lost work.")
        console.print()
        console.print("[cyan]Solution:[/cyan]")
        console.print("  1. Exit your AI agent (Claude Code, Cursor, etc.) first")
        console.print("  2. Run this command from a regular terminal")
        console.print()
        console.print("[dim]Commands safe to run inside AI sessions:[/dim]")
        console.print("  [dim]daf active, daf status, daf list, daf info, daf notes,[/dim]")
        console.print("  [dim]daf jira view, daf config show[/dim]")
        sys.exit(1)


def require_outside_claude(f):
    """Decorator to prevent command from running inside an AI agent session.

    This decorator checks for the DEVAIFLOW_IN_SESSION environment variable and
    exits with a clear error message if the command is run inside an AI agent session
    (Claude Code, Cursor, GitHub Copilot, Windsurf, etc.).

    This prevents data integrity issues from:
    - Nested session creation
    - Concurrent metadata modifications
    - Session state corruption

    Use this decorator on all commands that modify session state (daf new, daf open,
    daf complete, daf sync, etc.). Commands that are read-only or specifically designed
    to run inside AI sessions (daf active, daf status, daf list, daf info, daf notes,
    daf jira view, daf config show) should NOT use this decorator.

    For commands with read-only modes (like daf release --dry-run), use check_outside_ai_session()
    directly in the function body with conditional logic instead of this decorator.

    Args:
        f: The function to wrap

    Returns:
        Wrapped function that checks for DEVAIFLOW_IN_SESSION before executing

    Examples:
        >>> @require_outside_claude
        ... def create_new_session(name, goal):
        ...     # This will error if run inside an AI agent session
        ...     pass
    """
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        check_outside_ai_session()
        return f(*args, **kwargs)
    return wrapper


def sync_captured_agent_session(
    session_manager: SessionManager,
    session: Session,
    original_name: str,
    agent_backend: str,
) -> Optional[Session]:
    """Persist a captured self-identifying agent session ID.

    The agent runs in a child process and may update or rename the session before
    the parent captures the newly-created session ID.  Merge only the captured
    fields into the latest record loaded from disk so child-process metadata is
    preserved.

    Args:
        session_manager: Session manager whose index contains the latest session data.
        session: Parent-process session object updated by the capture lifecycle.
        original_name: Session name used before the agent was launched.
        agent_backend: Agent backend used for the launch.

    Returns:
        The latest session object, including a renamed session when found.
    """
    current_session = session_manager.index.sessions.get(original_name)
    if current_session is None:
        # The child process can rename ticket-creation sessions after creating
        # the issue.  ``created`` is stable across that rename and avoids
        # overwriting metadata that the child process saved to the new record.
        for candidate in session_manager.list_sessions():
            if (
                candidate.session_type == session.session_type
                and candidate.created == session.created
            ):
                current_session = candidate
                break

    if current_session is None:
        return None

    from devflow.agent.factory import is_pending_capture, is_self_id_backend

    captured_conversation = session.active_conversation
    current_conversation = current_session.active_conversation
    captured_session_id = (
        captured_conversation.ai_agent_session_id
        if captured_conversation
        else None
    )

    # A failed capture must retain the placeholder so the next open can retry.
    if not (
        is_self_id_backend(agent_backend)
        and current_conversation
        and captured_session_id
        and not is_pending_capture(captured_session_id)
    ):
        return current_session

    current_conversation.ai_agent_session_id = captured_session_id

    # Capture can also discover the model for a self-identifying backend.  Do
    # not replace a model recorded by the child process, but preserve a model
    # found by the parent when the latest record does not have one.
    if getattr(session, "model_id", None) and not current_session.model_id:
        current_session.model_id = session.model_id

    session_manager.update_session(current_session)
    return current_session


def resolve_goal_input(goal_text: str) -> str:
    """Resolve goal input from plain text, file path, or URL.

    Supports four input modes:
    1. Plain text: "Some goal description"
    2. File path with prefix: "file:///path/to/file.md" or "file://~/docs/spec.txt"
    3. Bare file path: "/path/to/file.md" or "~/docs/spec.txt" or "requirements.md"
    4. URL: "https://example.com/requirements.md"

    Args:
        goal_text: The raw goal string which may be plain text, file path, or URL

    Returns:
        Resolved goal content as a string

    Raises:
        click.ClickException: If file path is provided but file is not found or URL fetch fails

    Examples:
        >>> resolve_goal_input("Simple goal text")
        'Simple goal text'
        >>> resolve_goal_input("file:///tmp/requirements.md")
        '# Requirements\\n\\nFeature XYZ...'
        >>> resolve_goal_input("/tmp/requirements.md")
        '# Requirements\\n\\nFeature XYZ...'
        >>> resolve_goal_input("https://docs.example.com/spec.txt")
        'Specification: ...'
    """
    if not goal_text:
        return goal_text

    # Check if it's a URL (http:// or https://)
    parsed = urlparse(goal_text)
    if parsed.scheme in ("http", "https"):
        return _fetch_goal_from_url(goal_text)

    # Check if it's a file path (file:// prefix)
    if goal_text.startswith("file://"):
        file_path = goal_text[7:]  # Remove "file://" prefix
        return _read_goal_from_file(file_path)

    # A path must be a single token (no whitespace) to be considered a file path
    # Multi-word text is always treated as plain text, regardless of special characters
    if " " in goal_text or "\t" in goal_text or "\n" in goal_text:
        # Contains whitespace, treat as plain text
        return goal_text

    # Try to detect if it's a bare file path (single token only)
    # Expand ~ to home directory for checking
    potential_path = Path(goal_text).expanduser()

    # Check if this looks like a file path and the file exists
    if potential_path.exists():
        if potential_path.is_file():
            # It's a valid file, read it
            return _read_goal_from_file(goal_text)
        else:
            # It's a directory, not a file - treat as error since user likely meant a file
            raise click.ClickException(f"Path is a directory, not a file: {goal_text}")

    # Check if it looks like a file path but doesn't exist
    # Heuristic: contains path separators or common file extensions
    looks_like_path = (
        "/" in goal_text or
        "\\" in goal_text or
        goal_text.startswith("~") or
        goal_text.startswith(".") or
        any(goal_text.endswith(ext) for ext in [".md", ".txt", ".doc", ".docx", ".pdf", ".json", ".yaml", ".yml"])
    )

    if looks_like_path:
        # Looks like a file path but file doesn't exist - raise error
        raise click.ClickException(f"File not found: {goal_text}")

    # Plain text - return as-is
    return goal_text


def process_goal_options(goal: Optional[str], goal_file: Optional[str]) -> Optional[str]:
    """Process --goal and --goal-file options with mutual exclusion and validation.

    This function handles the mutual exclusion between --goal and --goal-file,
    validates that --goal-file input is actually a file path or URL (not plain text),
    and resolves the goal content from the appropriate source.

    Args:
        goal: Plain text goal or auto-detected file/URL from --goal option
        goal_file: Explicit file path or URL from --goal-file option

    Returns:
        Resolved goal content as a string, or None if neither option provided

    Raises:
        click.ClickException: If both options are provided or if --goal-file is invalid

    Examples:
        >>> process_goal_options("plain text goal", None)
        'plain text goal'
        >>> process_goal_options(None, "/path/to/file.md")
        '<file content>'
        >>> process_goal_options("text", "/path/to/file.md")
        ClickException: Cannot specify both --goal and --goal-file
        >>> process_goal_options(None, "plain text without path")
        ClickException: --goal-file must be a file path or URL
    """
    # Check for mutual exclusion
    if goal and goal_file:
        raise click.ClickException(
            "Cannot specify both --goal and --goal-file. "
            "Use --goal for plain text (with auto-detection) or --goal-file for explicit file/URL input."
        )

    # If --goal-file is provided, validate it's a file path or URL
    if goal_file:
        # Validate that it's actually a file path or URL, not plain text
        if not _is_valid_file_or_url(goal_file):
            raise click.ClickException(
                f"--goal-file must be a file path or URL, not plain text.\n"
                f"Invalid input: {goal_file}\n\n"
                f"Valid examples:\n"
                f"  --goal-file requirements.md\n"
                f"  --goal-file ~/docs/spec.txt\n"
                f"  --goal-file /absolute/path/to/file.md\n"
                f"  --goal-file https://example.com/requirements.md\n\n"
                f"For plain text goals, use --goal instead."
            )

        # Resolve the file/URL to get content
        return _resolve_file_or_url(goal_file)

    # If --goal is provided, use auto-detection (existing behavior)
    if goal:
        return resolve_goal_input(goal)

    # Neither option provided
    return None


def _is_valid_file_or_url(input_str: str) -> bool:
    """Check if input string is a valid file path or URL.

    Args:
        input_str: String to validate

    Returns:
        True if input is a file path or URL, False if it's plain text
    """
    if not input_str:
        return False

    # Check if it's a URL (http:// or https://)
    parsed = urlparse(input_str)
    if parsed.scheme in ("http", "https"):
        return True

    # Check if it's a file:// URL
    if input_str.startswith("file://"):
        return True

    # A path must be a single token (no whitespace) to be considered a file path
    # Multi-word text is always treated as plain text
    if " " in input_str or "\t" in input_str or "\n" in input_str:
        return False

    # Expand ~ to home directory for checking
    potential_path = Path(input_str).expanduser()

    # Check if file exists (valid file path)
    if potential_path.exists():
        return True

    # Check if it looks like a file path (even if file doesn't exist)
    # Heuristic: contains path separators or common file extensions
    looks_like_path = (
        "/" in input_str or
        "\\" in input_str or
        input_str.startswith("~") or
        input_str.startswith(".") or
        any(input_str.endswith(ext) for ext in [".md", ".txt", ".doc", ".docx", ".pdf", ".json", ".yaml", ".yml"])
    )

    return looks_like_path


def _resolve_file_or_url(input_str: str) -> str:
    """Resolve file path or URL to get content.

    This is similar to resolve_goal_input but assumes the input is already
    validated as a file path or URL.

    Args:
        input_str: File path or URL

    Returns:
        Resolved content as string

    Raises:
        click.ClickException: If file is not found or URL fetch fails
    """
    # Check if it's a URL (http:// or https://)
    parsed = urlparse(input_str)
    if parsed.scheme in ("http", "https"):
        return _fetch_goal_from_url(input_str)

    # Check if it's a file path (file:// prefix)
    if input_str.startswith("file://"):
        file_path = input_str[7:]  # Remove "file://" prefix
        return _read_goal_from_file(file_path)

    # Otherwise, treat as a bare file path
    return _read_goal_from_file(input_str)


def _read_goal_from_file(file_path: str) -> str:
    """Read goal content from a local file.

    Args:
        file_path: Path to the file (may include ~ for home directory)

    Returns:
        File content as string

    Raises:
        click.ClickException: If file is not found or cannot be read
    """
    # Expand ~ to home directory
    expanded_path = Path(file_path).expanduser()

    # Check if file exists
    if not expanded_path.exists():
        raise click.ClickException(f"File not found: {file_path}")

    if not expanded_path.is_file():
        raise click.ClickException(f"Path is not a file: {file_path}")

    # Read file content with UTF-8 encoding
    try:
        content = expanded_path.read_text(encoding="utf-8")
        return content
    except UnicodeDecodeError:
        # Try with error handling for non-UTF-8 files
        try:
            content = expanded_path.read_text(encoding="utf-8", errors="replace")
            console_print(
                f"[yellow]⚠[/yellow] Warning: File contains non-UTF-8 characters (replaced with \ufffd)"
            )
            return content
        except Exception as e:
            raise click.ClickException(f"Failed to read file {file_path}: {e}")
    except Exception as e:
        raise click.ClickException(f"Failed to read file {file_path}: {e}")


def _fetch_goal_from_url(url: str) -> str:
    """Fetch goal content from a URL.

    Args:
        url: HTTP or HTTPS URL to fetch

    Returns:
        Response content as string

    Raises:
        click.ClickException: If URL fetch fails or times out
    """
    try:
        from devflow.utils.ssl_helper import get_ssl_verify_setting, get_request_timeout
        ssl_verify = get_ssl_verify_setting()
        timeout = get_request_timeout()

        # Fetch URL with configurable timeout and SSL verification
        response = requests.get(url, timeout=timeout, verify=ssl_verify)

        # Check for HTTP errors
        if response.status_code != 200:
            raise click.ClickException(
                f"Failed to fetch URL (HTTP {response.status_code}): {url}\n"
                f"Error: {response.reason}"
            )

        # Return text content with UTF-8 encoding
        return response.text

    except requests.exceptions.Timeout:
        raise click.ClickException(f"Timeout fetching URL (10 second limit): {url}")
    except requests.exceptions.RequestException as e:
        raise click.ClickException(f"Failed to fetch URL: {url}\nError: {e}")
    except Exception as e:
        raise click.ClickException(f"Unexpected error fetching URL: {url}\nError: {e}")


def console_print(*args, **kwargs) -> None:
    """Print to console only if not in JSON mode.

    This is a wrapper around rich.console.Console.print() that respects
    the --json flag. When --json is active, this function does nothing.

    Args:
        *args: Positional arguments passed to console.print()
        **kwargs: Keyword arguments passed to console.print()

    Examples:
        console_print("[green]Success![/green]")
        console_print("Error:", error_msg, style="red")
    """
    if not is_json_mode():
        console.print(*args, **kwargs)


def is_json_mode() -> bool:
    """Check if --json flag is active by looking at Click context.

    This can be called from anywhere in the call stack to determine
    if output should be JSON instead of Rich formatted text.

    Returns:
        True if --json flag is present, False otherwise
    """
    try:
        ctx = click.get_current_context()
        return ctx.obj.get('output_json', False) if ctx.obj else False
    except RuntimeError:
        # No context available (e.g., called outside of Click command)
        # Fall back to checking sys.argv
        return "--json" in sys.argv


def is_non_interactive(output_json: bool = False) -> bool:
    """Check if running in non-interactive mode.

    Non-interactive mode is enabled when:
    - --json flag is set (or output_json param is True)
    - --non-interactive global flag is set (sets DAF_NON_INTERACTIVE=1)
    - Running in CI environment (CI, GITHUB_ACTIONS, GITLAB_CI, etc.)
    - DAF_NON_INTERACTIVE=1 environment variable is explicitly set

    Args:
        output_json: Whether JSON output mode is enabled

    Returns:
        True if in non-interactive mode (no user prompts allowed)
    """
    if output_json or is_json_mode():
        return True

    ci_vars = ['CI', 'GITHUB_ACTIONS', 'GITLAB_CI', 'JENKINS_HOME', 'TRAVIS', 'CIRCLECI']
    if any(os.getenv(var) for var in ci_vars):
        return True

    if os.getenv('DAF_NON_INTERACTIVE') == '1':
        return True

    return False


def get_status_display(status: str) -> tuple[str, str]:
    """Get status display text and color.

    Returns the status value as-is with appropriate color.

    Args:
        status: Session status ("created", "in_progress", "paused", or "complete")

    Returns:
        Tuple of (display_text, color) for use in rich console output

    Examples:
        >>> text, color = get_status_display("in_progress")
        >>> console.print(f"[{color}]{text}[/{color}]")
    """
    color_map = {
        "created": "cyan",
        "in_progress": "yellow",
        "paused": "blue",
        "complete": "green"
    }
    return status, color_map.get(status, "white")


def get_session_with_prompt(
    session_manager: SessionManager,
    identifier: str,
    session_id: Optional[int] = None,
    error_if_not_found: bool = True,
) -> Optional[Session]:
    """Get a session by identifier.

    Smart lookup strategy:
    1. Try as session name
    2. Try as issue tracker key

    Args:
        session_manager: SessionManager instance
        identifier: Session name or issue key
        session_id: Deprecated parameter (ignored, kept for backward compatibility)
        error_if_not_found: If True, print error message when no session found

    Returns:
        Session object, or None if not found
    """
    session = session_manager.get_session(identifier)

    if not session:
        if error_if_not_found:
            console.print(f"[red]No session found for '{identifier}'[/red]")
            console.print(
                f"[dim]Use 'daf new --name {identifier} --goal \"...\"' to create a session[/dim]"
            )
        return None

    return session


def display_session_header(session: Session) -> None:
    """Display standard session metadata header.

    This is the common pattern used when opening/resuming sessions.

    Args:
        session: Session object to display
    """
    issue_display = f" ({session.issue_key})" if session.issue_key else ""
    console.print(
        f"\n[bold]📋 Session: {session.name}{issue_display}[/bold]"
    )
    console.print(f"📁 Working Directory: {session.working_directory}")
    # Use conversation-based API for project_path and branch
    active_conv = session.active_conversation
    if active_conv and active_conv.project_path:
        console.print(f"📂 Path: {active_conv.project_path}")
    if active_conv and active_conv.branch:
        console.print(f"🌿 Branch: {active_conv.branch}")
    status_text, status_color = get_status_display(session.status)
    console.print(f"📊 Status: [{status_color}]{status_text}[/{status_color}]")

    # Display time information
    total_seconds = session.total_time_seconds()
    if total_seconds > 0:
        hours = int(total_seconds // 3600)
        minutes = int((total_seconds % 3600) // 60)
        time_by_user = session.time_by_user()

        if len(time_by_user) > 1:
            # Multiple users - show breakdown
            console.print(f"⏱️  Time: {hours}h {minutes}m total")
            for user, user_seconds in sorted(time_by_user.items(), key=lambda x: x[1], reverse=True):
                u_hours = int(user_seconds // 3600)
                u_minutes = int((user_seconds % 3600) // 60)
                console.print(f"   └─ {user}: {u_hours}h {u_minutes}m")
        else:
            # Single user - simple display
            console.print(f"⏱️  Time: {hours}h {minutes}m")

    # Use conversation-based API for message_count and ai_agent_session_id
    message_count = session.active_conversation.message_count if session.active_conversation else 0
    console.print(f"💬 Messages: {message_count}")
    console.print(f"📅 Last active: {session.last_active.strftime('%Y-%m-%d %H:%M')}")
    active_conv = session.active_conversation
    if active_conv and active_conv.ai_agent_session_id:
        console.print(f"🆔 Claude Session ID: {active_conv.ai_agent_session_id}")


def get_session_with_delete_all_option(
    session_manager: SessionManager,
    identifier: str,
) -> tuple[Optional[Session], bool]:
    """Get a session by identifier.

    Special variant used by delete command (kept for backward compatibility).

    Args:
        session_manager: SessionManager instance
        identifier: Session name or issue key

    Returns:
        Tuple of (Session or None, delete_all_flag)
        - delete_all_flag is always False (no longer used since session groups removed)
    """
    session = session_manager.get_session(identifier)

    if not session:
        console.print(f"[red]No session found for '{identifier}'[/red]")
        return None, False

    return session, False


def add_jira_comment(issue_key: str, comment: str, timeout: int = 10, silent_success: bool = False) -> bool:
    """Add a comment to a issue tracker ticket.

    Common pattern for adding comments to issue tracker tickets with proper error handling.
    Automatically detects backend (JIRA vs GitHub/GitLab) from issue key format.

    Args:
        issue_key: issue tracker key (e.g., "PROJ-12345" for JIRA, "#123" or "owner/repo#123" for GitHub)
        comment: Comment text to add
        timeout: Command timeout in seconds
        silent_success: If True, don't print success message (caller will print custom message)

    Returns:
        True if comment was added successfully, False otherwise
    """
    from devflow.jira.exceptions import JiraError
    from devflow.github.issues_client import GitHubClient
    from devflow.issue_tracker.exceptions import IssueTrackerError

    try:
        # Detect backend from issue key format
        from devflow.config.loader import ConfigLoader
        config_loader = ConfigLoader()
        config = config_loader.load_config()
        backend = detect_backend_from_key(issue_key, config)

        if backend == "github":
            # Use GitHub client for GitHub/GitLab issues
            github_client = GitHubClient(timeout=timeout)
            github_client.add_comment(issue_key, comment)
        else:
            # Use JIRA client for JIRA issues
            jira_client = JiraClient(timeout=timeout)
            jira_client.add_comment(issue_key, comment)

        if not silent_success:
            console.print(f"[green]✓[/green] Comment added to issue tracker ticket {issue_key}")
        return True

    except (JiraError, IssueTrackerError) as e:
        console.print(f"[yellow]⚠[/yellow] Failed to add comment: {e}")
        return False
    except Exception as e:
        console.print(f"[yellow]⚠[/yellow] Failed to add comment: {e}")
        return False


def get_active_conversation(session_manager: SessionManager) -> Optional[Tuple[Session, ConversationContext, str]]:
    """Detect currently active AI agent conversation.

    Checks the AI_AGENT_SESSION_ID environment variable to find the active
    conversation.  When a valid managed session name is available, searches
    only that session.  Otherwise, only non-archived conversations belonging
    to non-paused sessions are considered.

    Args:
        session_manager: SessionManager instance

    Returns:
        Tuple of (Session, ConversationContext, working_directory) if active conversation found,
        None otherwise
    """
    # Get AI agent session ID from environment variable
    agent_session_id = os.environ.get("AI_AGENT_SESSION_ID")
    if not agent_session_id:
        return None

    # Prefer an explicitly supplied managed session name when it resolves in
    # this session index.  Do not use get_active_session_name() here: its
    # AI_AGENT_SESSION_ID fallback can resolve to a paused or archived session
    # before the active-session filters below get a chance to run.
    managed_session_name = (
        os.environ.get("DAF_SESSION_NAME") or os.environ.get("CS_SESSION_NAME")
    )
    if managed_session_name:
        managed_session = session_manager.index.sessions.get(managed_session_name)
        sessions = [managed_session] if managed_session else []
    else:
        sessions = list(session_manager.index.sessions.values())

    matches: List[Tuple[Session, ConversationContext, str]] = []
    for session in sessions:
        if not session or session.status not in {"created", "in_progress"}:
            continue

        for working_dir, conversation in session.conversations.items():
            # Only the active conversation can be the current destination.
            # ``get_all_sessions()`` also includes archived conversations,
            # which may retain an old or placeholder agent session ID.
            conv_ctx = conversation.active_session
            if (
                not conv_ctx.archived
                and conv_ctx.ai_agent_session_id == agent_session_id
            ):
                matches.append((session, conv_ctx, working_dir))

    if len(matches) == 1:
        return matches[0]

    if len(matches) > 1:
        # A duplicated/stale agent ID is ambiguous.  Use the current project
        # path only when it identifies exactly one matching conversation;
        # otherwise fail closed instead of selecting an arbitrary session.
        current_path = Path.cwd().resolve()
        project_matches = []
        for match in matches:
            conversation = match[1]
            project_paths = conversation.get_all_project_paths()
            if conversation.original_project_path:
                project_paths.append(conversation.original_project_path)

            for project_path in project_paths:
                if not project_path:
                    continue
                resolved_project = Path(project_path).expanduser().resolve()
                if (
                    current_path == resolved_project
                    or resolved_project in current_path.parents
                ):
                    project_matches.append(match)
                    break

        if len(project_matches) == 1:
            return project_matches[0]

    return None


def json_serializer(obj: Any) -> Any:
    """Custom JSON serializer for objects not serializable by default json module.

    Args:
        obj: Object to serialize

    Returns:
        JSON-serializable representation of the object

    Raises:
        TypeError: If object type cannot be serialized
    """
    if isinstance(obj, datetime):
        return obj.isoformat()
    # Try to use Pydantic's model_dump if available
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    # Fallback to str for other types
    return str(obj)


def output_json(
    success: bool,
    data: Optional[Any] = None,
    metadata: Optional[Dict[str, Any]] = None,
    error: Optional[Dict[str, Any]] = None,
    message: Optional[str] = None,
) -> None:
    """Output standardized JSON format to stdout.

    This function outputs ONLY valid JSON to stdout, with no Rich formatting.
    All error details are sent to stderr, while the JSON error object goes to stdout.

    Args:
        success: Whether the operation was successful
        data: Data payload to include in the response
        metadata: Optional metadata (pagination, timestamps, etc.)
        error: Optional error information (message, code)

    Examples:
        # Success with data
        output_json(success=True, data={"session": session.model_dump(mode="json")})

        # Success with data and metadata
        output_json(
            success=True,
            data={"sessions": sessions_list},
            metadata={"total_count": 42, "page": 1}
        )

        # Error
        output_json(
            success=False,
            error={"message": "Session not found", "code": "SESSION_NOT_FOUND"}
        )
    """
    output: Dict[str, Any] = {"success": success}

    if data is not None:
        output["data"] = data

    if metadata is not None:
        output["metadata"] = metadata

    if error is not None:
        output["error"] = error

    if message is not None:
        output["message"] = message

    # Output to stdout only
    print(json.dumps(output, indent=2, default=json_serializer))


def serialize_session(session: Session) -> Dict[str, Any]:
    """Serialize a Session object to JSON-compatible dict.

    Uses Pydantic's model_dump with mode='json' for proper serialization.

    Args:
        session: Session object to serialize

    Returns:
        JSON-compatible dictionary representation of the session
    """
    return session.model_dump(mode="json")


def serialize_sessions(sessions: list[Session]) -> list[Dict[str, Any]]:
    """Serialize a list of Session objects to JSON-compatible dicts.

    Args:
        sessions: List of Session objects to serialize

    Returns:
        List of JSON-compatible dictionary representations
    """
    return [serialize_session(s) for s in sessions]


def get_active_session_name() -> Optional[str]:
    """Get the active session name from the current AI agent session.

    This function first checks DAF_SESSION_NAME environment variable, then falls back
    to CS_SESSION_NAME (backward compat), then searches for AI_AGENT_SESSION_ID. This allows daf jira create to
    detect when it's being called from a ticket_creation session.

    Returns:
        Active session name if found, None otherwise

    Examples:
        >>> # When called from within a Claude Code session
        >>> get_active_session_name()
        'my-session'
        >>> # When called outside Claude Code
        >>> get_active_session_name()
        None
    """
    from devflow.config.loader import ConfigLoader
    import logging

    logger = logging.getLogger(__name__)

    # First check for DAF_SESSION_NAME (new unified name), then CS_SESSION_NAME (backward compat)
    cs_session_name = os.environ.get("DAF_SESSION_NAME") or os.environ.get("CS_SESSION_NAME")
    if cs_session_name:
        logger.debug(f"CS_SESSION_NAME from environment: {cs_session_name}")

        # Check if this session still exists or was renamed
        config_loader = ConfigLoader()
        session_manager = SessionManager(config_loader=config_loader)

        # Try to get the session by the name from environment
        session = session_manager.get_session(cs_session_name)

        if session:
            # Session found with original name - it hasn't been renamed yet
            logger.info(f"Found session with name from CS_SESSION_NAME: {cs_session_name}")
            return cs_session_name

        # Session not found with original name - it was likely renamed
        # This happens after daf jira create renames the session from temp name to creation-PROJ-*
        logger.debug(f"Session '{cs_session_name}' not found in index - it may have been renamed")

        # Since rename deletes the old group and creates a new one, we need to find the new name
        # We can't reliably determine which creation-* session is ours without more context
        # So we return None and let the command fail gracefully
        logger.warning(f"Session '{cs_session_name}' not found - it may have been renamed but we cannot determine the new name")
        return None

    # Fallback to AI_AGENT_SESSION_ID lookup (may not be exported by Claude Code)
    ai_agent_session_id = os.environ.get("AI_AGENT_SESSION_ID")
    logger.debug(f"AI_AGENT_SESSION_ID from environment: {ai_agent_session_id}")

    if not ai_agent_session_id:
        logger.debug("No AI_AGENT_SESSION_ID or CS_SESSION_NAME found in environment")
        return None

    # Load session index and search for matching conversation
    config_loader = ConfigLoader()
    session_index = config_loader.load_sessions()
    logger.debug(f"Loaded {len(session_index.sessions)} sessions")

    for session in session_index.sessions.values():
        for conversation in session.conversations.values():
            # Check all sessions (active + archived) in this Conversation
            for conv_ctx in conversation.get_all_sessions():
                if conv_ctx.ai_agent_session_id == ai_agent_session_id:
                    logger.info(f"Found matching session: {session.name} (session_type={session.session_type})")
                    return session.name

    logger.debug(f"No session found with ai_agent_session_id={ai_agent_session_id}")
    return None


@dataclass
class ConcurrencyCheckResult:
    """Result of concurrent session conflict check."""

    safe_to_proceed: bool
    clone_path: Optional[str] = None
    original_path: Optional[str] = None
    active_session: Optional[Session] = None


@dataclass
class FileOverlapAnalysis:
    """Result of comparing an active session's committed branch changes.

    The analysis lists branch differences only. It does not compare those
    files with the files the new session may change, so a non-empty result is
    a precautionary risk indicator rather than a confirmed overlap or merge
    conflict.
    """

    changed_files: List[str] = field(default_factory=list)
    branch: Optional[str] = None
    base_branch: Optional[str] = None
    analysis_succeeded: bool = False


def _analyze_file_overlap(
    project_path: str,
    active_session: Session,
) -> FileOverlapAnalysis:
    """Analyze committed files changed by the active session's branch.

    A failed Git comparison is kept distinct from a successful comparison with
    no changed files so callers do not report a false clean/no-conflict result.
    """
    from devflow.git.utils import GitUtils

    active_conv = active_session.active_conversation
    if not active_conv or not active_conv.branch:
        return FileOverlapAnalysis()

    branch = active_conv.branch
    base_branch = active_conv.base_branch

    try:
        if not base_branch:
            base_branch = GitUtils.get_default_branch(Path(project_path))
        if not base_branch:
            return FileOverlapAnalysis(branch=branch)

        success, changed_files = GitUtils.get_changed_files_with_status(
            Path(project_path),
            base_branch=base_branch,
            current_branch=branch,
        )
        return FileOverlapAnalysis(
            changed_files=changed_files,
            branch=branch,
            base_branch=base_branch,
            analysis_succeeded=success,
        )
    except Exception:
        return FileOverlapAnalysis(branch=branch, base_branch=base_branch)


def _offer_and_create_auto_clone(
    project_path: str,
    config: Optional[Config] = None,
    default_accept: bool = True,
) -> Optional[Tuple[str, str]]:
    """Offer to create an auto-clone for concurrent work.

    Args:
        project_path: Path to the original project
        config: Config for reading auto_clone_path override
        default_accept: Default for the Y/n prompt (True=Y/n, False=y/N)

    Returns:
        Tuple of (clone_path, original_path) if clone created, None if declined.
    """
    from devflow.utils.temp_directory import clone_to_temp_directory, get_clone_base_dir

    clone_base = get_clone_base_dir(config)

    console.print(f"\n[cyan]Clone project to[/cyan] {clone_base / '...'} [cyan]and start session?[/cyan]", end=" ")

    prompt_default = "Y/n" if default_accept else "y/N"
    console.print(f"[dim][{prompt_default}][/dim]", end=" ")

    accepted = Confirm.ask("", default=default_accept)
    if not accepted:
        return None

    result = clone_to_temp_directory(Path(project_path), config=config)
    if result:
        clone_path, original_path = result
        console.print(f"[green]✓[/green] Cloned to: {clone_path}")
        return (clone_path, original_path)

    console.print("[red]Failed to create auto-clone[/red]")
    return None


def check_concurrent_session(
    session_manager: SessionManager,
    project_path: str,
    current_session_name: str,
    workspace_name: Optional[str] = None,
    action: str = "create",
    config: Optional[Config] = None,
) -> ConcurrencyCheckResult:
    """Check for concurrent active sessions in the same project and workspace.

    AAP-63377: Updated to use (project_path, workspace_name) tuple for checking.
    This allows concurrent sessions on the same project in different workspaces
    while preventing branch switching conflicts within the same workspace.

    Supports three concurrency modes (configurable via concurrency.mode):
    - strict: Hard block (default, backward compatible)
    - analyze: Compare committed branch differences, suggest auto-clone
    - permissive: Skip analysis, always offer auto-clone

    Args:
        session_manager: SessionManager instance
        project_path: Absolute path to the project directory
        current_session_name: Name of the session being created/opened
        workspace_name: Optional workspace name for the session (AAP-63377)
        action: Action being performed ("create" or "open") - used in error message
        config: Optional Config for reading concurrency settings

    Returns:
        ConcurrencyCheckResult with safe_to_proceed, optional clone_path, and active_session
    """
    active_session = session_manager.get_active_session_for_project(
        project_path,
        workspace_name=workspace_name
    )

    if not active_session or active_session.name == current_session_name:
        return ConcurrencyCheckResult(safe_to_proceed=True)

    mode = "strict"
    if config and hasattr(config, 'concurrency'):
        mode = config.concurrency.mode

    workspace_info = f" in workspace '{workspace_name}'" if workspace_name else ""

    if mode == "strict":
        console.print(f"\n[red]Error: Cannot {action} session - another session is already active in this project{workspace_info}[/red]")
        console.print(f"\n[yellow]Active session:[/yellow] {active_session.name}")
        if active_session.workspace_name:
            console.print(f"[yellow]Workspace:[/yellow] {active_session.workspace_name}")
        active_conv = active_session.active_conversation
        if active_conv and active_conv.branch:
            console.print(f"[yellow]Branch:[/yellow] {active_conv.branch}")

        console.print(f"\n[cyan]Why this restriction exists:[/cyan]")
        console.print(f"  • Prevents branch switching conflicts")
        console.print(f"  • Avoids losing uncommitted work")
        console.print(f"  • Prevents git state corruption")
        console.print(f"  • Reduces confusion about which session is active")
        console.print(f"  • Avoids time tracking conflicts")

        console.print(f"\n[cyan]To work on this project with a different approach:[/cyan]")
        console.print(f"  1. Use a different workspace (recommended):")
        console.print(f"     [bold]daf {action} --workspace <other-workspace> --path /path/to/repo[/bold]")
        console.print(f"\n  2. Or complete the active session first:")
        console.print(f"     [bold]daf complete {active_session.name}[/bold]")
        console.print(f"\n  3. Or resume the existing session:")
        console.print(f"     [bold]daf open {active_session.name}[/bold]")

        console.print(f"\n[dim]Learn more: docs/guides/session-management.md#concurrent-sessions-faq[/dim]")
        return ConcurrencyCheckResult(safe_to_proceed=False, active_session=active_session)

    if mode == "analyze":
        console.print(f"\n[yellow]⚠ Active session detected:[/yellow] {active_session.name}", end="")
        active_conv = active_session.active_conversation
        if active_conv and active_conv.branch:
            console.print(f" (branch: {active_conv.branch})")
        else:
            console.print()

        console.print(f"\n[cyan]🔍 Analyzing potential conflicts...[/cyan] (concurrency.mode: analyze)")

        analysis = _analyze_file_overlap(project_path, active_session)
        if analysis.branch and analysis.base_branch:
            console.print(
                f"   Comparing committed changes on branch '{analysis.branch}' "
                f"with base branch '{analysis.base_branch}'."
            )

        if not analysis.analysis_succeeded:
            console.print("   Git could not complete the committed-branch comparison.")
            console.print(
                "\n[yellow]⚠️  Unable to assess concurrent-work risk; "
                "no clean/no-conflict result was reached.[/yellow]"
            )
            console.print(
                "[dim]Workspace isolation safeguards remain in place unless "
                "the clone is accepted.[/dim]"
            )
            clone_result = _offer_and_create_auto_clone(project_path, config, default_accept=False)
        elif analysis.changed_files:
            changed_files = analysis.changed_files
            console.print(
                f"   Committed branch differences: [bold]{', '.join(changed_files[:10])}[/bold]"
            )
            if len(changed_files) > 10:
                console.print(f"   [dim]... and {len(changed_files) - 10} more files[/dim]")
            console.print(
                f"\n[yellow]⚠️  Precautionary warning — active branch differs "
                f"from its base in {len(changed_files)} committed file(s).[/yellow]"
            )
            console.print(
                "[dim]This is not a confirmed file overlap or merge conflict; "
                "analyze mode does not compare the new session's files.[/dim]"
            )
            clone_result = _offer_and_create_auto_clone(project_path, config, default_accept=False)
        else:
            console.print(
                f"   No committed branch differences found between "
                f"'{analysis.base_branch}' and '{analysis.branch}'."
            )
            console.print(
                "\n[cyan]ℹ️  No branch differences found; this is not a "
                "confirmed no-conflict result.[/cyan]"
            )
            console.print(
                "[dim]DAF will still offer workspace isolation for the "
                "concurrent session.[/dim]"
            )
            clone_result = _offer_and_create_auto_clone(project_path, config, default_accept=True)

        if clone_result:
            return ConcurrencyCheckResult(
                safe_to_proceed=True,
                clone_path=clone_result[0],
                original_path=clone_result[1],
                active_session=active_session,
            )
        return ConcurrencyCheckResult(safe_to_proceed=False, active_session=active_session)

    if mode == "permissive":
        console.print(f"\n[yellow]⚠ Active session detected:[/yellow] {active_session.name}", end="")
        active_conv = active_session.active_conversation
        if active_conv and active_conv.branch:
            console.print(f" (branch: {active_conv.branch})")
        else:
            console.print()

        clone_result = _offer_and_create_auto_clone(project_path, config, default_accept=True)
        if clone_result:
            return ConcurrencyCheckResult(
                safe_to_proceed=True,
                clone_path=clone_result[0],
                original_path=clone_result[1],
                active_session=active_session,
            )
        return ConcurrencyCheckResult(safe_to_proceed=False, active_session=active_session)

    return ConcurrencyCheckResult(safe_to_proceed=False, active_session=active_session)


def should_launch_claude_code(
    config: Optional[Config] = None,
    mock_mode: bool = False,
    agent_backend: Optional[str] = None,
) -> bool:
    """Check if the selected AI agent should be launched.

    This shared utility consolidates the logic for determining whether to launch
    the AI agent across all commands (daf open, daf new, daf jira new).

    Supports backward compatibility with auto_launch_claude config field.

    Args:
        config: Optional Config object to check auto_launch_agent setting
        mock_mode: If True, check DAF_MOCK_MODE environment variable and return False if set
        agent_backend: Backend selected by the active model profile. When omitted,
            the configured default backend is used.

    Returns:
        True if AI agent should be launched, False otherwise

    Examples:
        >>> # In mock mode, always skip launch
        >>> should_launch_claude_code(mock_mode=True)  # with DAF_MOCK_MODE=1
        False

        >>> # With auto_launch_agent configured
        >>> should_launch_claude_code(config)  # config.prompts.auto_launch_agent = True
        True

        >>> # Backward compatibility with auto_launch_claude
        >>> should_launch_claude_code(config)  # config.prompts.auto_launch_claude = True
        True

        >>> # Without config, prompts user
        >>> should_launch_claude_code()  # Prompts with the selected agent name
    """
    # Check mock mode first
    from devflow.utils import is_mock_mode
    if mock_mode and is_mock_mode():
        console_print()
        console_print("[yellow]📝 Mock mode: Skipping AI agent launch[/yellow]")
        console_print("[dim]Session metadata updated. Use 'daf complete' or 'daf note' to continue.[/dim]")
        console_print()
        return False

    if agent_backend is None:
        agent_backend = resolve_agent_backend(config=config)
    from devflow.agent.factory import get_agent_display_name
    agent_name = get_agent_display_name(agent_backend)

    # Check config setting (with backward compatibility for auto_launch_claude)
    if config and config.prompts:
        # Check auto_launch_agent first (new field)
        if config.prompts.auto_launch_agent is not None:
            should_launch = config.prompts.auto_launch_agent
            if should_launch:
                console_print(f"[dim]Automatically launching {agent_name} (configured in prompts)[/dim]")
            else:
                console_print(f"[dim]Skipping {agent_name} launch (configured in prompts)[/dim]")
            return should_launch
        # Fallback to auto_launch_claude for backward compatibility
        elif config.prompts.auto_launch_claude is not None:
            should_launch = config.prompts.auto_launch_claude
            if should_launch:
                console_print(f"[dim]Automatically launching {agent_name} (configured in prompts)[/dim]")
            else:
                console_print(f"[dim]Skipping {agent_name} launch (configured in prompts)[/dim]")
            return should_launch

    # Prompt user (only if not in JSON mode)
    if is_json_mode():
        # In JSON mode, default to True (launch) without prompting
        return True

    return Confirm.ask(f"\nLaunch {agent_name}?", default=True)


def select_workspace(
    config: Config,
    workspace_flag: Optional[str] = None,
    session: Optional[Session] = None,
    skip_prompt: bool = False,
    save_last_used: bool = True
) -> Optional[str]:
    """Select a workspace using priority resolution logic.

    Priority order (AAP-63945):
    1. workspace_flag (--workspace parameter)
    2. session.workspace_name (previously selected workspace for this session)
    3. last-used workspace (repos.last_used_workspace - global preference)
    4. prompt user (if not skip_prompt)

    Args:
        config: Config object with workspace definitions
        workspace_flag: Optional workspace name from --workspace flag
        session: Optional Session object with stored workspace_name
        skip_prompt: If True, don't prompt user (return None instead)
        save_last_used: If True, update last_used_workspace when selection is made

    Returns:
        Selected workspace name or None if no selection made

    Examples:
        >>> # Use --workspace flag
        >>> select_workspace(config, workspace_flag="product-a")
        'product-a'

        >>> # Use session's remembered workspace
        >>> session.workspace_name = "feat-caching"
        >>> select_workspace(config, session=session)
        'feat-caching'

        >>> # Use last-used workspace
        >>> config.repos.last_used_workspace = "primary"
        >>> select_workspace(config)
        'primary'

        >>> # Prompt user (interactive)
        >>> select_workspace(config)  # Shows menu with ⭐ for last-used
        'product-a'
    """
    from devflow.config.models import WorkspaceDefinition
    from rich.prompt import Prompt

    # Handle None config or missing repos config
    if not config or not config.repos:
        # Gracefully handle missing config - return None to use legacy behavior
        return None

    # Check if workspaces are configured
    if not config.repos.workspaces or len(config.repos.workspaces) == 0:
        # No workspaces configured - return None
        return None

    # Priority 1: --workspace flag
    if workspace_flag:
        workspace = config.repos.get_workspace_by_name(workspace_flag)
        if workspace:
            console_print(f"[dim]Using workspace from flag: {workspace_flag}[/dim]")
            return workspace_flag
        else:
            console.print(f"[red]Error: Workspace '{workspace_flag}' not found in config[/red]")
            console.print(f"[dim]Available workspaces: {', '.join(w.name for w in config.repos.workspaces)}[/dim]")
            sys.exit(1)

    # Priority 2: session.workspace_name (previously selected)
    if session and session.workspace_name:
        workspace = config.repos.get_workspace_by_name(session.workspace_name)
        if workspace:
            console_print(f"[dim]Using workspace from session: {session.workspace_name}[/dim]")
            return session.workspace_name
        else:
            # Workspace was deleted from config - fall through to next priority
            console.print(f"[yellow]Warning: Session workspace '{session.workspace_name}' not found in config[/yellow]")

    # Priority 3: last-used workspace (global preference)
    if config.repos.last_used_workspace:
        workspace = config.repos.get_workspace_by_name(config.repos.last_used_workspace)
        if workspace:
            if not skip_prompt:
                console_print(f"[dim]Using last-used workspace: {workspace.name}[/dim]")
            return workspace.name
        else:
            # Last-used workspace was deleted - fall through to prompt
            console.print(f"[yellow]Warning: Last-used workspace '{config.repos.last_used_workspace}' not found in config[/yellow]")

    # Priority 4: prompt user (if not skipped)
    if skip_prompt:
        return None

    # Show workspace selection menu
    if not config.repos.workspaces:
        console.print("[red]Error: No workspaces configured[/red]")
        console.print("[dim]Configure workspaces with: daf workspace add <name> <path>[/dim]")
        sys.exit(1)

    console.print("\n[cyan]Select workspace:[/cyan]")
    last_used = config.repos.last_used_workspace
    default_idx = 1
    for idx, workspace in enumerate(config.repos.workspaces, start=1):
        # Show ⭐ for last-used workspace
        if workspace.name == last_used:
            marker = " [yellow]⭐ Last Used[/yellow]"
            default_idx = idx  # Set as default selection
        else:
            marker = ""
        console.print(f"  {idx}. {workspace.name} ({workspace.path}){marker}")

    # Get user selection
    while True:
        try:
            choice = IntPrompt.ask("\nWorkspace", default=default_idx)
            if 1 <= choice <= len(config.repos.workspaces):
                selected = config.repos.workspaces[choice - 1]
                console.print(f"[green]✓[/green] Selected workspace: {selected.name}")

                # Save as last-used workspace for future sessions
                if save_last_used:
                    config.repos.last_used_workspace = selected.name
                    # Update only this preference so a stale session cannot
                    # overwrite unrelated configuration sections.
                    try:
                        from devflow.config.loader import ConfigLoader
                        config_loader = ConfigLoader()
                        config_loader.update_last_used_workspace(selected.name)
                    except Exception as e:
                        # Don't fail if save fails, just warn
                        console.print(f"[dim yellow]Warning: Could not save last-used workspace preference: {e}[/dim yellow]")

                return selected.name
            else:
                console.print(f"[red]Invalid selection. Please choose 1-{len(config.repos.workspaces)}[/red]")
        except KeyboardInterrupt:
            console.print("\n[yellow]Workspace selection cancelled[/yellow]")
            sys.exit(1)


def get_workspace_path(config: Config, workspace_name: Optional[str]) -> Optional[str]:
    """Get the path for a workspace by name.

    Args:
        config: Config object with workspace definitions
        workspace_name: Workspace name to lookup

    Returns:
        Workspace path or None if not found

    Examples:
        >>> get_workspace_path(config, "product-a")
        '/Users/john/repos/product-a'

        >>> get_workspace_path(config, None)
        None
    """
    if not workspace_name:
        return None

    workspace = config.repos.get_workspace_by_name(workspace_name)
    return workspace.path if workspace else None

def resolve_workspace_path(
    config: Config,
    selected_workspace_name: Optional[str] = None
) -> Optional[str]:
    """Resolve workspace path using selected workspace or default.

    This utility consolidates the common pattern:
    ```python
    if selected_workspace_name:
        workspace_path = get_workspace_path(config, selected_workspace_name)
    else:
        workspace_path = config.repos.get_default_workspace_path()
    ```

    Args:
        config: Configuration object
        selected_workspace_name: Optional workspace name from workspace selection

    Returns:
        Workspace path string or None if no workspace found

    Examples:
        >>> resolve_workspace_path(config, "product-a")
        '/Users/john/repos/product-a'

        >>> resolve_workspace_path(config, None)  # Uses default
        '/Users/john/repos/default-workspace'
    """
    if not config or not config.repos:
        return None

    if selected_workspace_name:
        # Use selected workspace
        return get_workspace_path(config, selected_workspace_name)
    else:
        # Fall back to default workspace
        return config.repos.get_default_workspace_path()


def scan_workspace_repositories(workspace_path: str) -> list[str]:
    """Scan workspace directory for git repositories.

    This utility consolidates the common pattern of scanning a workspace
    for git repositories.

    Args:
        workspace_path: Path to workspace directory

    Returns:
        Sorted list of repository names (directory names)

    Raises:
        ValueError: If workspace path doesn't exist or isn't a directory
        RuntimeError: If scanning fails

    Examples:
        >>> scan_workspace_repositories("/Users/john/repos")
        ['backend-api', 'frontend-app', 'shared-lib']
    """
    workspace = Path(workspace_path).expanduser()

    if not workspace.exists():
        raise ValueError(f"Workspace directory does not exist: {workspace}")

    if not workspace.is_dir():
        raise ValueError(f"Workspace path is not a directory: {workspace}")

    try:
        from devflow.git.utils import GitUtils

        # List all directories (excluding hidden ones)
        directories = [
            d for d in workspace.iterdir()
            if d.is_dir() and not d.name.startswith('.')
        ]

        # Filter to only include git repositories
        git_repos = [
            d.name for d in directories
            if GitUtils.is_git_repository(d)
        ]

        return sorted(git_repos)

    except Exception as e:
        raise RuntimeError(f"Failed to scan workspace: {e}")


def prompt_repository_selection(
    repo_options: list[str],
    workspace_path: str,
    allow_cancel: bool = True,
    default_repo: Optional[str] = None
) -> Optional[str]:
    """Prompt user to select a repository from a list.

    This utility consolidates the common repository selection UI pattern.

    Args:
        repo_options: List of repository names to choose from
        workspace_path: Workspace path (for constructing full paths)
        allow_cancel: If True, allow user to cancel selection
        default_repo: Optional default repository name (will be shown as [default])

    Returns:
        Full path to selected repository, or None if user cancelled

    Examples:
        >>> repos = ['backend-api', 'frontend-app']
        >>> prompt_repository_selection(repos, "/Users/john/repos")
        '/Users/john/repos/backend-api'  # If user selected option 1
        >>> prompt_repository_selection(repos, "/Users/john/repos", default_repo="backend-api")
        '/Users/john/repos/backend-api'  # If user pressed Enter (uses default)
    """
    from rich.prompt import Prompt

    if not repo_options:
        console.print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
        return None

    workspace = Path(workspace_path).expanduser()

    # Display available repositories
    console.print(f"\n[bold]Available repositories ({len(repo_options)}):[/bold]")
    for i, repo in enumerate(repo_options, 1):
        console.print(f"  {i}. {repo}")

    # Prompt for selection
    console.print(f"\n[bold]Select repository:[/bold]")
    console.print(f"  • Enter a number (1-{len(repo_options)}) to select from the list")
    console.print(f"  • Enter a repository name")
    if allow_cancel:
        console.print(f"  • Enter 'cancel' or 'q' to exit")

    # Calculate default selection
    default_selection = "1"  # Default to first repository
    if default_repo and default_repo in repo_options:
        default_index = repo_options.index(default_repo) + 1
        default_selection = str(default_index)

    selection = Prompt.ask("Selection", default=default_selection)

    # Validate input is not empty
    if not selection or selection.strip() == "":
        console.print(
            f"[red]✗[/red] Empty selection not allowed. "
            f"Please enter a number (1-{len(repo_options)}), repository name"
            + (", or 'cancel'/'q'" if allow_cancel else "")
        )
        return None

    # Handle cancel
    if allow_cancel and selection.lower() in ["cancel", "q"]:
        console.print(f"\n[yellow]Cancelled[/yellow]")
        return None

    # Check if it's a number (selecting from list)
    if selection.isdigit():
        repo_index = int(selection) - 1
        if 0 <= repo_index < len(repo_options):
            repo_name = repo_options[repo_index]
            console_print(f"[dim]Selected: {repo_name}[/dim]")
            return str(workspace / repo_name)
        else:
            console.print(f"[red]✗[/red] Invalid selection. Please choose 1-{len(repo_options)}")
            return None

    # Otherwise treat as repository name
    repo_name = selection
    project_path = workspace / repo_name

    if not project_path.exists():
        console.print(f"[yellow]⚠[/yellow] Repository not found: {project_path}")
        if Confirm.ask("Use this path anyway?", default=False):
            return str(project_path)
        else:
            console.print(f"\n[yellow]Cancelled[/yellow]")
            return None

    return str(project_path)


def prompt_multi_project_selection(
    repo_options: list[str],
    workspace_path: str,
    suggested_repo: Optional[str] = None
) -> Optional[list[str]]:
    """Prompt user to select multiple projects from a list.

    Extracted from open_command.py (Issue #177) for reuse in daf git new and daf jira new (Issue #179).

    Args:
        repo_options: List of repository names to choose from
        workspace_path: Workspace path (for constructing full paths)
        suggested_repo: Optional suggested repository (e.g., from issue metadata)

    Returns:
        List of full paths to selected repositories, or None if user cancelled

    Examples:
        >>> repos = ['backend-api', 'frontend-app', 'database']
        >>> prompt_multi_project_selection(repos, "/Users/john/repos")
        ['/Users/john/repos/backend-api', '/Users/john/repos/frontend-app']  # If user selected 1,2
    """
    from rich.prompt import Prompt

    if not repo_options:
        console.print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
        return None

    workspace = Path(workspace_path).expanduser()

    # Show selection UI
    console.print("\n[bold]Select projects (comma-separated numbers or names):[/bold]")
    for i, repo in enumerate(repo_options, 1):
        if suggested_repo and repo == suggested_repo:
            console.print(f"{i}. {repo} [dim](suggested)[/dim]")
        else:
            console.print(f"{i}. {repo}")

    # Calculate default selection based on suggested repo
    default_selection = "1"  # Default to first repository
    if suggested_repo and suggested_repo in repo_options:
        default_index = repo_options.index(suggested_repo) + 1
        default_selection = str(default_index)

    selection = Prompt.ask("\nEnter project numbers or names (e.g., 1,3,5 or backend-api,frontend-app)", default=default_selection)

    # Parse selection (could be numbers or names)
    selected_projects = []
    for item in selection.split(','):
        item = item.strip()
        if item.isdigit():
            # Numeric selection
            idx = int(item) - 1
            if 0 <= idx < len(repo_options):
                selected_projects.append(repo_options[idx])
            else:
                console.print(f"[yellow]⚠[/yellow] Invalid index '{item}' - skipping")
        else:
            # Name selection
            if item in repo_options:
                selected_projects.append(item)
            else:
                console.print(f"[yellow]⚠[/yellow] Project '{item}' not found - skipping")

    if not selected_projects:
        console.print(f"[yellow]⚠[/yellow] No valid projects selected")
        return None

    # Convert names to full paths
    selected_paths = [str(workspace / proj) for proj in selected_projects]

    console.print(f"\n[green]✓[/green] Selected {len(selected_projects)} project(s):")
    for proj in selected_projects:
        console.print(f"  • {proj}")

    return selected_paths


def prompt_repository_selection_with_multiproject(
    config,
    workspace_flag: Optional[str] = None,
    allow_multiple: bool = False,
    suggested_repo: Optional[str] = None
) -> tuple[Optional[list[str]], Optional[str]]:
    """Prompt user to select one or more repositories from workspace.

    Enhanced version of _prompt_for_repository_selection that supports multi-project mode (Issue #179).

    Args:
        config: Configuration object
        workspace_flag: Optional workspace name from command line flag
        allow_multiple: If True, offer multi-project selection
        suggested_repo: Optional suggested repository

    Returns:
        Tuple of (project_paths_list, workspace_name) if selected, (None, None) if cancelled
        project_paths_list is always a list (single item for single selection, multiple for multi-project)

    Examples:
        >>> # Single-project mode
        >>> paths, ws = prompt_repository_selection_with_multiproject(config, allow_multiple=False)
        >>> paths  # ['/workspace/backend-api']

        >>> # Multi-project mode
        >>> paths, ws = prompt_repository_selection_with_multiproject(config, allow_multiple=True)
        >>> paths  # ['/workspace/backend-api', '/workspace/frontend-app']
    """
    # Select workspace using priority resolution system
    selected_workspace_name = select_workspace(
        config,
        workspace_flag=workspace_flag,
        session=None,
        skip_prompt=False
    )

    if not selected_workspace_name:
        # No workspace selected - fall back to current directory
        console.print(f"[yellow]⚠[/yellow] No workspace selected")
        console.print(f"[dim]Using current directory: {Path.cwd()}[/dim]")
        return [str(Path.cwd())], None

    # Get workspace path from workspace name
    workspace_path = get_workspace_path(config, selected_workspace_name)
    if not workspace_path:
        console.print(f"[yellow]⚠[/yellow] Could not find workspace path for: {selected_workspace_name}")
        console.print(f"[dim]Using current directory: {Path.cwd()}[/dim]")
        return [str(Path.cwd())], None

    console.print(f"\n[cyan]Scanning workspace:[/cyan] {workspace_path}")

    # Scan for git repositories in workspace
    try:
        repo_options = scan_workspace_repositories(workspace_path)
    except (ValueError, RuntimeError) as e:
        console.print(f"[yellow]Warning: {e}[/yellow]")
        console.print(f"[dim]Using current directory: {Path.cwd()}[/dim]")
        return [str(Path.cwd())], None

    if not repo_options:
        console.print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
        console.print(f"[dim]Make sure your workspace contains git repositories.[/dim]")
        console.print(f"[dim]Using current directory: {Path.cwd()}[/dim]")
        return [str(Path.cwd())], None

    # Multi-project selection (if enabled and multiple repos available)
    if allow_multiple and len(repo_options) > 1:
        # Display list of available repositories BEFORE asking multi-project question (Issue #216)
        console.print(f"\n[bold]Available repositories ({len(repo_options)}):[/bold]")
        for i, repo in enumerate(repo_options, 1):
            if suggested_repo and repo == suggested_repo:
                console.print(f"  {i}. {repo} [dim](suggested)[/dim]")
            else:
                console.print(f"  {i}. {repo}")

        if Confirm.ask("\nCreate multi-project session (analyze multiple repos)?", default=False):
            # User wants multi-project mode
            project_paths = prompt_multi_project_selection(repo_options, workspace_path, suggested_repo)
            if not project_paths:
                return None, None

            # Return list of paths
            return project_paths, selected_workspace_name

    # Single-project selection (fallback or default)
    project_path = prompt_repository_selection(repo_options, workspace_path, allow_cancel=True, default_repo=suggested_repo)
    if not project_path:
        return None, None

    # Return as list for consistency
    return [project_path], selected_workspace_name


def extract_repository_from_issue_key(issue_key: str, issue_tracker: Optional[str]) -> Optional[str]:
    """Extract repository name from GitHub/GitLab issue key.

    Args:
        issue_key: Issue key (e.g., "owner/repo#123", "#123", "PROJ-123")
        issue_tracker: Issue tracker type ("github", "gitlab", "jira", etc.)

    Returns:
        Repository name (e.g., "repo") if extractable, None otherwise

    Examples:
        >>> extract_repository_from_issue_key("itdove/devaiflow#146", "github")
        'devaiflow'
        >>> extract_repository_from_issue_key("#123", "github")
        >>> extract_repository_from_issue_key("PROJ-123", "jira")
    """
    if not issue_tracker or issue_tracker not in ["github", "gitlab"]:
        return None

    if not issue_key:
        return None

    # Format: owner/repo#123
    if "/" in issue_key and "#" in issue_key:
        try:
            parts = issue_key.split("/")
            if len(parts) >= 2:
                repo_with_number = parts[-1]
                repo = repo_with_number.split("#")[0]
                return repo if repo else None
        except (IndexError, ValueError):
            return None

    return None


def unified_project_selection(
    workspace_path: str,
    repo_options: list,
    *,
    suggested_repo: Optional[str] = None,
    suggested_repo_source: Optional[str] = None,
    default_repo: Optional[str] = None,
    allow_multi_project: bool = False,
    on_selection: Optional[Callable] = None,
    config_loader=None,
    workspace_name: Optional[str] = None,
) -> Tuple[Optional[List[str]], bool]:
    """Unified project/repository selection matching daf open UX.

    Canonical flow:
    1. Show numbered repo list with optional markers
    2. If allow_multi_project and 2+ repos: ask multi-project question
    3. Single selection prompt: number / name / path / cancel

    When config_loader and workspace_name are provided, automatically uses and
    saves the last-used repository per workspace as default.

    Args:
        workspace_path: Resolved workspace directory path
        repo_options: List of repository names found in workspace
        suggested_repo: Repository name to highlight and prefer as the default
            when it is available (e.g., from an issue key)
        suggested_repo_source: Label for suggestion (e.g., "from issue", "remembered")
        default_repo: Repository name to use as the fallback default selection
            (overrides last-used when no suggested repository is available)
        allow_multi_project: Whether to offer multi-project session option
        on_selection: Callback(repo_name, workspace_path) called after selection
        config_loader: ConfigLoader for reading/saving last-used repo per workspace
        workspace_name: Workspace name for last-used repo tracking

    Returns:
        Tuple of (selected_paths, is_multi_project).
        selected_paths is None if user cancelled.
    """
    from rich.prompt import Prompt

    workspace = Path(workspace_path).expanduser()

    if not repo_options:
        console.print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
        return None, False

    # Auto-detect last-used repo per workspace when config is available
    last_used_repo = None
    if not default_repo and config_loader and workspace_name:
        try:
            config = config_loader.load_config()
            if config and config.prompts and config.prompts.last_used_repo_per_workspace:
                remembered = config.prompts.last_used_repo_per_workspace.get(workspace_name)
                if remembered and remembered in repo_options:
                    last_used_repo = remembered
                    default_repo = remembered
        except Exception:
            pass

    # Put suggested repo first if it exists in the list
    display_repos = list(repo_options)
    suggested_repo_index = None
    if suggested_repo and suggested_repo in display_repos:
        display_repos.remove(suggested_repo)
        display_repos = [suggested_repo] + sorted(display_repos)
        suggested_repo_index = 0

    # 1. Show numbered list
    source_label = suggested_repo_source or "suggested"
    console.print(f"\n[bold]Available repositories ({len(display_repos)}):[/bold]")
    for i, repo in enumerate(display_repos, 1):
        markers = []
        if suggested_repo and repo == suggested_repo:
            markers.append(source_label)
        if last_used_repo and repo == last_used_repo:
            markers.append("last used")
        if markers:
            console.print(f"  {i}. {repo} [dim]({', '.join(markers)})[/dim]")
        else:
            console.print(f"  {i}. {repo}")

    # 2. Multi-project question (after list, matching daf open)
    if allow_multi_project and len(display_repos) > 1:
        if Confirm.ask("\nCreate multi-project session (work across multiple repos)?", default=False):
            project_paths = prompt_multi_project_selection(display_repos, workspace_path, suggested_repo)
            if not project_paths:
                return None, False
            return project_paths, True

    # 3. Single selection prompt
    console.print(f"\n[bold]Select working directory:[/bold]")
    console.print(f"  • Enter a number (1-{len(display_repos)}) to select from the list above")
    console.print(f"  • Enter a repository name")
    console.print(f"  • Enter an absolute path (starting with / or ~)")
    console.print(f"  • Enter 'cancel' or 'q' to exit")

    # Prefer an available suggestion (for example, the repository from an issue
    # key) over remembered or explicitly supplied defaults. If the suggestion
    # is unavailable, preserve the existing default-repository behavior.
    default_value = "1"
    if suggested_repo_index is not None:
        default_value = str(suggested_repo_index + 1)
    elif default_repo and default_repo in display_repos:
        default_value = str(display_repos.index(default_repo) + 1)

    selection = Prompt.ask("Selection", default=default_value)

    if not selection or selection.strip() == "":
        console.print(f"[red]✗[/red] Empty selection not allowed. Please enter a number (1-{len(display_repos)}), repository name, path, or 'cancel'/'q'")
        return None, False

    # Handle cancel
    if selection.lower() in ["cancel", "q"]:
        console.print(f"\n[yellow]Cancelled[/yellow]")
        return None, False

    def _save_last_used(repo_name: str) -> None:
        """Save the selected repo as last-used for this workspace."""
        if on_selection:
            on_selection(repo_name, workspace_path)
        if config_loader and workspace_name:
            try:
                config_loader.update_last_used_repo(workspace_name, repo_name)
            except Exception:
                pass

    # Number selection
    if selection.isdigit():
        repo_index = int(selection) - 1
        if 0 <= repo_index < len(display_repos):
            repo_name = display_repos[repo_index]
            console_print(f"[dim]Selected: {repo_name}[/dim]")
            _save_last_used(repo_name)
            return [str(workspace / repo_name)], False
        else:
            console.print(f"[red]✗[/red] Invalid selection. Please choose 1-{len(display_repos)}")
            return None, False

    # Absolute path
    if selection.startswith("/") or selection.startswith("~"):
        project_path = Path(selection).expanduser().absolute()
        if not project_path.exists():
            console.print(f"[yellow]⚠[/yellow] Path does not exist: {project_path}")
            if not Confirm.ask("Use this path anyway?", default=False):
                return None, False
        _save_last_used(project_path.name)
        return [str(project_path)], False

    # Repository name
    repo_name = selection
    project_path = workspace / repo_name
    if not project_path.exists():
        console.print(f"[yellow]⚠[/yellow] Repository not found: {project_path}")
        if not Confirm.ask("Use this path anyway?", default=False):
            return None, False
    _save_last_used(repo_name)
    return [str(project_path)], False
