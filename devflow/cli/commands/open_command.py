"""Implementation of 'daf open' command."""

import logging
import os
import signal
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Dict, NoReturn, Optional, Set

import click
from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm, Prompt
from rich.table import Table

from devflow.cli.commands.new_command import _generate_initial_prompt
from devflow.cli.utils import (
    check_concurrent_session,
    console_print,
    extract_repository_from_issue_key,
    get_session_with_prompt,
    get_status_display,
    get_workspace_path,
    is_json_mode,
    is_non_interactive,
    output_json as emit_json,
    require_outside_claude,
    scan_workspace_repositories,
    should_launch_claude_code,
    sync_captured_agent_session,
    unified_project_selection,
)
from devflow.config.loader import ConfigLoader
from devflow.config.models import Config, Session, WorkspaceDefinition
from devflow.agent.interface import AgentInterface
from devflow.git.utils import GitUtils, RemoteBranchDiscoveryError
from devflow.jira import transition_on_start as jira_transition_on_start
from devflow.jira.exceptions import JiraError, JiraAuthError, JiraApiError, JiraNotFoundError, JiraValidationError, JiraConnectionError
from devflow.github import transition_on_start as github_transition_on_start
from devflow.issue_tracker.exceptions import IssueTrackerApiError, IssueTrackerAuthError, IssueTrackerNotFoundError
from devflow.agent import get_agent_display_name
from devflow.agent.factory import (
    KILO_CAPTURE_TIMEOUT,
    OPENCODE_CAPTURE_TIMEOUT,
    resolve_agent_backend,
    sync_kilo_session_title,
)
from devflow.agent.opencode_agent import OpenCodeAgent, OpenCodeSessionQueryError
from devflow.agent.kilo_agent import KiloAgent, KiloSessionQueryError
from devflow.utils.backend_detection import get_issue_tracker_backend
from devflow.session.capture import SessionCapture
from devflow.session.manager import SessionManager
from devflow.session.summary import generate_session_summary
from devflow.agent.diagnostics import (
    AgentLaunchError,
    failure_from_exception,
    failure_from_process,
)

# Import unified utilities
from devflow.cli.signal_handler import setup_signal_handlers, is_cleanup_done
from devflow.utils.context_files import load_hierarchical_context_files
from devflow.utils.clone_lifecycle import (
    TemporaryDirectoryInUseError,
    assert_session_clones_unused,
    assert_temp_directory_unused,
    completion_refusal_message,
    temporary_directory_lock,
    unused_session_clones,
)
from devflow.utils.model_provider import get_active_profile, build_env_from_profile, get_profile_display_name
from devflow.utils.paths import get_claude_config_dir
from devflow.utils.daf_agents_validation import (
    validate_daf_agents_md as _validate_context_files,
    _install_bundled_cs_agents,
    _get_bundled_daf_agents_content,
    _check_and_upgrade_daf_agents
)


class _JsonAwareConsole:
    """Suppress Rich output while a command is producing JSON."""

    def __init__(self) -> None:
        self._console = Console()
        self._json_override = False

    def print(self, *args, **kwargs) -> None:
        if not self._json_override and not is_json_mode():
            self._console.print(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._console, name)


console = _JsonAwareConsole()


def _display_worktree_git_ref(ref: str) -> str:
    """Return a readable source-ref label without changing its Git identity."""
    return ref.removeprefix("refs/remotes/").removeprefix("refs/heads/")


def _worktree_source_refs(path: Path) -> tuple[list[tuple[str, str]], str | None]:
    """List local and remote refs, retaining unambiguous Git ref identities."""
    from devflow.cli.commands.new_command import _get_default_source_branch

    options: list[tuple[str, str]] = []
    for branch in GitUtils.list_local_branches(path):
        options.append((branch, f"refs/heads/{branch}"))

    remotes = GitUtils.get_remote_names(path)
    remote_order: list[str] = [
        remote for remote in ("upstream", "origin") if remote in remotes
    ]
    remote_order.extend(
        sorted(remote for remote in remotes if remote not in remote_order)
    )
    for remote in remote_order:
        try:
            branches = GitUtils.list_remote_branches(
                path, remote, raise_on_error=True
            )
        except RemoteBranchDiscoveryError as error:
            console_print(
                f"[yellow]Could not list source branches on remote '{escape(remote)}': "
                f"{escape(str(error))}[/yellow]"
            )
            continue
        options.extend(
            (f"{remote}/{branch}", f"{remote}/{branch}") for branch in branches
        )

    default_source = _get_default_source_branch(path)
    if default_source:
        default_source = default_source.removeprefix("refs/remotes/")
        remotes = GitUtils.get_remote_names(path)
        if not any(default_source.startswith(f"{remote}/") for remote in remotes):
            default_source = f"refs/heads/{default_source.removeprefix('refs/heads/')}"
    return options, default_source


def _prompt_for_worktree_source_branch(path: Path) -> str | None:
    """Prompt for a new worktree branch source, defaulting to the preferred remote."""
    options, default_source = _worktree_source_refs(path)
    if not options:
        console_print(
            "[yellow]No local or remote branch refs are available for this worktree.[/yellow]"
        )
        return None

    console_print(
        "\n[cyan]Create a new session branch from which source ref?[/cyan]"
    )
    console_print(
        "[dim]A worktree is a separate checkout; choosing its branch source does not "
        "merge or rebase the session branch with a later base update. Remote source "
        "refs are fetched before branch creation.[/dim]"
    )
    cancel_choice = len(options) + 1
    default_choice = str(cancel_choice)
    for index, (label, ref) in enumerate(options, 1):
        if ref == default_source:
            console_print(f"  {index}. {escape(label)} [green](default)[/green]")
            default_choice = str(index)
        else:
            console_print(f"  {index}. {escape(label)}")
    console_print(f"  {cancel_choice}. Cancel")
    if default_choice == str(cancel_choice):
        console_print(
            "[yellow]The default source ref is unresolved or unavailable. "
            "Select a source explicitly; Enter cancels.[/yellow]"
        )

    choice = Prompt.ask(
        "Select source ref",
        choices=[str(index) for index in range(1, cancel_choice + 1)],
        default=default_choice,
    )
    selected_index = int(choice)
    if selected_index == cancel_choice:
        return None

    label, source_ref = options[selected_index - 1]
    console_print(f"[green]✓[/green] Selected source ref '{escape(label)}'")
    return source_ref


def _json_output_scope(function):
    """Apply the explicit ``open_session`` JSON flag to the local console."""

    @wraps(function)
    def wrapper(*args, **kwargs):
        previous = console._json_override
        console._json_override = bool(kwargs.get("output_json", False))
        try:
            return function(*args, **kwargs)
        finally:
            console._json_override = previous

    return wrapper


def prompt_session_selection(session_manager: SessionManager, status_filter: Optional[str] = None) -> Optional[str]:
    """Display paginated list of sessions and prompt for selection.

    Args:
        session_manager: SessionManager instance
        status_filter: Optional status filter (e.g., "in_progress,paused")

    Returns:
        Selected session name, or None if user cancelled
    """
    # Get all sessions sorted by last activity
    sessions = session_manager.list_sessions(status=status_filter)

    if not sessions:
        if status_filter:
            console.print(f"[dim]No sessions found with status: {status_filter}[/dim]")
            console.print("[dim]Try without filter or use 'daf new' to create a session.[/dim]")
        else:
            console.print("[dim]No sessions found. Use 'daf new' to create one.[/dim]")
        return None

    # Sort by last activity (most recent first)
    sessions.sort(key=lambda s: s.last_active, reverse=True)

    # Store the most recent session for highlighting
    most_recent_session = sessions[0] if sessions else None

    # Pagination settings
    limit = 25
    total_sessions = len(sessions)
    total_pages = (total_sessions + limit - 1) // limit
    current_page = 1

    # Show filter info if active
    if status_filter:
        console.print(f"\n[dim]Filtering by status: {status_filter}[/dim]")

    while current_page <= total_pages:
        # Clear screen for cleaner UX
        console.print()

        # Calculate slice for current page
        start_idx = (current_page - 1) * limit
        end_idx = min(start_idx + limit, total_sessions)
        sessions_page = sessions[start_idx:end_idx]

        # Create table
        table = Table(
            title=f"Your Sessions (Page {current_page}/{total_pages})",
            show_header=True,
            header_style="bold magenta"
        )
        table.add_column("#", style="cyan", justify="right", width=4)
        table.add_column("Name", style="bold", no_wrap=True)
        table.add_column("Workspace", style="dim")
        table.add_column("Issue", style="dim")
        table.add_column("Summary")
        table.add_column("Status", style="dim")
        table.add_column("Last Activity", style="dim", justify="right")

        # Add rows with global numbering
        for idx, session in enumerate(sessions_page, start=start_idx + 1):
            # Status display
            status_text, status_color = get_status_display(session.status)

            # Last activity
            time_diff = datetime.now() - session.last_active
            hours_ago = int(time_diff.total_seconds() // 3600)
            days_ago = hours_ago // 24

            if days_ago > 0:
                last_activity = f"{days_ago}d ago"
            elif hours_ago > 0:
                last_activity = f"{hours_ago}h ago"
            else:
                minutes_ago = int((time_diff.total_seconds() % 3600) // 60)
                last_activity = f"{minutes_ago}m ago" if minutes_ago > 0 else "just now"

            # Workspace display
            workspace_display = session.workspace_name or "-"

            # Issue key display
            issue_display = session.issue_key or "-"

            # Summary display
            summary = session.issue_metadata.get("summary") if session.issue_metadata else session.goal or ""

            # Highlight most recent session with indicator
            is_most_recent = (session.name == most_recent_session.name if most_recent_session else False)
            name_display = f"[green]▶[/green] {session.name}" if is_most_recent else f"  {session.name}"

            table.add_row(
                str(idx),
                name_display,
                workspace_display,
                issue_display,
                summary,
                f"[{status_color}]{status_text}[/{status_color}]",
                last_activity,
            )

        console.print(table)

        # Build prompt text based on page
        if current_page < total_pages:
            prompt_text = f"\nEnter number to open (1-{total_sessions}), press Enter for next page, or 'q' to quit: "
        else:
            # Last page
            prompt_text = f"\nEnter number to open (1-{total_sessions}), or 'q' to quit: "

        # Prompt for input
        try:
            user_input = console.input(prompt_text).strip()

            # Handle quit
            if user_input.lower() == 'q':
                return None

            # Handle Enter for next page
            if user_input == '':
                if current_page < total_pages:
                    current_page += 1
                    continue
                else:
                    # On last page, Enter does nothing
                    console.print("[yellow]Already on last page. Enter a number or 'q' to quit.[/yellow]")
                    continue

            # Handle number selection
            try:
                selection = int(user_input)
                if 1 <= selection <= total_sessions:
                    selected_session = sessions[selection - 1]
                    console.print(f"\n[green]Opening session:[/green] {selected_session.name}")
                    return selected_session.name
                else:
                    console.print(f"[red]Invalid number. Please enter a number between 1 and {total_sessions}.[/red]")
                    continue
            except ValueError:
                console.print("[red]Invalid input. Please enter a number, press Enter for next page, or 'q' to quit.[/red]")
                continue

        except (EOFError, KeyboardInterrupt):
            console.print()
            return None

    return None


def _extract_repository_from_issue_key(issue_key: str, issue_tracker: Optional[str]) -> Optional[str]:
    """Deprecated: use extract_repository_from_issue_key from devflow.cli.utils."""
    return extract_repository_from_issue_key(issue_key, issue_tracker)


def _refuse_unverified_opencode_session(
    session_name: str,
    reason: str,
    output_json: bool,
    backend: str = "opencode",
    project_path: Optional[str] = None,
) -> NoReturn:
    """Preserve unresolved native identity instead of silently launching a replacement."""
    if backend == "kilo":
        agent_name = "Kilo"
        list_guidance = "Kilo's `kilo session list --format json --all`"
    else:
        agent_name = "OpenCode"
        list_guidance = (
            "`opencode session list --format json` (add `--standalone` on v2)"
        )
    recorded_location = (
        f"the recorded project/worktree `{project_path}`"
        if project_path
        else "the recorded project/worktree"
    )
    message = (
        f"Cannot safely resume {agent_name}: {reason}. No replacement conversation was launched. "
        f"If a native conversation exists, from a regular terminal in {recorded_location}, "
        f"inspect {list_guidance} and verify its ID and project directory. Then run "
        f"`daf update {session_name} --session-id VERIFIED_ID` outside the agent session "
        f"and retry `daf open {session_name}`. "
        "To explicitly archive this record and start over (even without a saved branch), "
        f"use `daf open {session_name} --new-conversation`."
    )
    if output_json:
        emit_json(
            success=False,
            error={"code": "AGENT_SESSION_UNVERIFIED", "message": message},
        )
    else:
        console.print(f"[yellow]{escape(message)}[/yellow]")
    raise click.exceptions.Exit(1)


def _set_terminal_title(session) -> None:
    """Set terminal window/tab title using ANSI escape sequences.

    Args:
        session: Session object with name, issue_key, and session_id attributes

    The ANSI escape sequence \033]0;TITLE\007 sets the terminal title.
    This works across most modern terminal emulators (xterm, iTerm2, Terminal.app, etc.).
    """
    # Build title from session metadata
    if session.issue_key:
        # Format: "PROJ-12345: session-name (#42)"
        title = f"{session.issue_key}: {session.name}"
    else:
        # Format: "session-name (#42)"
        title = f"{session.name}"

    # Write ANSI escape sequence to set terminal title
    # \033 = ESC, ]0; = set window title, \007 = BEL
    sys.stdout.write(f"\033]0;{title}\007")
    sys.stdout.flush()


def _prepare_session_worktree(
    session: Session,
    active_conv: Any,
    session_manager: SessionManager,
    config: Optional[Config],
    *,
    requested: Optional[bool],
    first_launch: bool,
    identity_preexisting: bool,
    output_json: bool,
) -> bool:
    """Offer or create an isolated worktree without re-homing agent identity."""

    def refuse(message: str) -> bool:
        if output_json:
            emit_json(
                success=False,
                error={
                    "code": "WORKTREE_UNAVAILABLE",
                    "message": message,
                    "session": session.name,
                },
            )
        else:
            console.print(f"[red]{escape(message)}[/red]")
        return False

    if active_conv and active_conv.worktree_path:
        if requested is False:
            return refuse(
                "This conversation is already bound to its recorded worktree. "
                "It cannot be moved to the source checkout; omit --no-worktree to resume it."
            )
        return True

    can_create = bool(
        active_conv
        and active_conv.project_path
        and session.session_type == "development"
        and not active_conv.is_multi_project
        and not active_conv.temp_directory
        and first_launch
        and (not identity_preexisting or active_conv.agent_launch_started is False)
    )
    if requested is True and not can_create:
        if active_conv and active_conv.ai_agent_session_id:
            return refuse(
                "Cannot move this conversation to a worktree after its agent identity has been launched. "
                "Open it in its recorded checkout, or create a new conversation first."
            )
        return refuse(
            "Worktrees require first launch of a single-project development session with a Git checkout."
        )

    use_worktree = bool(requested)
    if (
        requested is None
        and can_create
        and not output_json
        and not is_non_interactive()
    ):
        use_worktree = Confirm.ask(
            "Use a managed Git worktree instead of the existing checkout? "
            "Uncommitted files in the source checkout are not copied",
            default=False,
        )
    if not use_worktree:
        return True

    from devflow.cli.commands.new_command import _get_default_source_branch
    from devflow.utils.session_worktree import (
        SessionWorktreeError,
        create_session_worktree,
        worktree_source_fingerprint,
    )

    prompts = config.prompts if config and config.prompts else None
    branch_prefix = GitUtils.generate_branch_name(
        session.issue_key or session.name,
        session.goal,
        use_issue_key_only=prompts.use_issue_key_as_branch if prompts else True,
        backend=get_issue_tracker_backend(session, config),
    )
    source_path = Path(active_conv.project_path).expanduser().resolve()
    saved_branch = active_conv.branch
    worktree_branch_source: str | None = None
    worktree_branch = saved_branch
    worktree_base_branch = active_conv.base_branch
    interactive = not output_json and not is_non_interactive()

    console_print(
        "[dim]A worktree is a separate checkout. Branch selection and base-branch "
        "synchronization are separate decisions.[/dim]"
    )
    if saved_branch and interactive:
        console_print(f"\n[bold]Saved session branch:[/bold] {escape(saved_branch)}")
        console_print("  1. Continue on the saved session branch")
        console_print("  2. Create a new session branch from a source ref")
        branch_choice = Prompt.ask(
            "Select worktree branch setup",
            choices=["1", "2"],
            default="1",
        )
        if branch_choice == "2":
            console_print(
                f"[dim]The saved branch '{escape(saved_branch)}' will remain unchanged.[/dim]"
            )
            worktree_branch_source = _prompt_for_worktree_source_branch(source_path)
            if not worktree_branch_source:
                console_print(
                    "[yellow]Worktree setup cancelled; no branch was changed.[/yellow]"
                )
                return False
            worktree_branch = None
            worktree_base_branch = worktree_branch_source
        else:
            console_print(
                f"[green]✓[/green] Continuing on saved branch '{escape(saved_branch)}'"
            )
    elif not saved_branch:
        if interactive:
            worktree_branch_source = _prompt_for_worktree_source_branch(source_path)
        else:
            worktree_branch_source = _get_default_source_branch(source_path)
            if worktree_branch_source and not worktree_branch_source.startswith(
                "refs/"
            ):
                remotes = GitUtils.get_remote_names(source_path)
                if not any(
                    worktree_branch_source.startswith(f"{remote}/")
                    for remote in remotes
                ):
                    worktree_branch_source = f"refs/heads/{worktree_branch_source}"

        if not worktree_branch_source:
            return refuse(
                "Could not determine a source branch for the worktree. "
                "Select a source ref interactively or configure the repository's "
                "default branch."
            )
        worktree_branch = None
        worktree_base_branch = worktree_branch_source

    if saved_branch and not worktree_branch_source and not worktree_base_branch:
        worktree_base_branch = _get_default_source_branch(source_path)

    if worktree_branch_source:
        source_ref = worktree_branch_source.removeprefix("refs/remotes/")
        remotes = GitUtils.get_remote_names(source_path)
        source_remote = next(
            (
                remote
                for remote in sorted(remotes, key=len, reverse=True)
                if source_ref.startswith(f"{remote}/")
            ),
            None,
        )
        if source_remote:
            fetched, _error = GitUtils.fetch_remote(source_path, source_remote)
            if not fetched:
                return refuse(
                    f"Could not fetch worktree source ref "
                    f"'{_display_worktree_git_ref(worktree_branch_source)}' from "
                    f"remote '{source_remote}'; no worktree was created."
                )

    try:
        source_fingerprint = worktree_source_fingerprint(source_path)
        worktree_path, worktree_branch, worktree_base_branch = create_session_worktree(
            source_path,
            session_name=session.name,
            branch=worktree_branch,
            base_branch=worktree_base_branch,
            branch_prefix=branch_prefix,
            config=config,
        )
    except (OSError, SessionWorktreeError) as error:
        return refuse(f"Could not create session worktree: {error}")

    active_conv.original_project_path = str(source_path)
    active_conv.project_path = str(worktree_path)
    active_conv.worktree_path = str(worktree_path)
    active_conv.worktree_source_fingerprint = source_fingerprint
    active_conv.branch = worktree_branch
    active_conv.base_branch = worktree_base_branch
    if not active_conv.remote_url:
        active_conv.remote_url = GitUtils.get_remote_url(source_path)
    session_manager.update_session(session)
    if worktree_branch_source:
        console_print(
            f"[green]✓[/green] Created worktree branch '{escape(worktree_branch)}' from "
            f"source ref '{escape(_display_worktree_git_ref(worktree_branch_source))}'"
        )
    elif saved_branch and worktree_branch == saved_branch:
        console_print(
            f"[green]✓[/green] Continuing on saved session branch '{escape(saved_branch)}'"
        )
    elif saved_branch:
        console_print(
            f"[green]✓[/green] Saved branch '{escape(saved_branch)}' is already checked out; "
            f"using worktree branch '{escape(worktree_branch)}' based on it"
        )
    console_print(
        f"[dim]Base synchronization will be checked separately against "
        f"'{escape(_display_worktree_git_ref(worktree_base_branch))}'.[/dim]"
    )
    console_print(f"[green]✓[/green] Session worktree: {worktree_path}")
    return True


@require_outside_claude
@_json_output_scope
def open_session(
    identifier: str,
    output_json: bool = False,
    skip_jira_transition: bool = False,
    path: Optional[str] = None,
    workspace: Optional[str] = None,
    projects: Optional[str] = None,
    new_conversation: bool = False,
    conversation_id: Optional[str] = None,
    model_profile: Optional[str] = None,
    model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    create_branch: Optional[bool] = None,
    source_branch: Optional[str] = None,
    on_branch_exists: Optional[str] = None,
    allow_uncommitted: bool = False,
    sync_upstream: Optional[bool] = None,
    auto_workspace: bool = False,
    sync_strategy: Optional[str] = None,
    skip_feature_warning: bool = False,
    headless: bool = False,
    auto_approve: bool = False,
    agent: Optional[str] = None,
    worktree: Optional[bool] = None,
) -> None:
    """Open/resume an existing session.

    Args:
        identifier: Session group name or issue tracker key
        output_json: If True, output results in JSON format
        skip_jira_transition: If True, skip JIRA status transition (used by daf jira open)
        path: Optional project path to auto-select conversation in multi-conversation sessions
        workspace: Optional workspace name to override session's stored workspace (AAP-63377)
        projects: Optional comma-separated list of projects to add to session (requires workspace)
        new_conversation: If True, create a new conversation (archive current and start fresh) - PROJ-63490
        conversation_id: Optional Claude session UUID to resume specific archived conversation - PROJ-63490
        model_profile: Optional model provider profile to use (overrides session default)
        create_branch: Whether to create a new branch when adding projects (None = prompt)
        skip_feature_warning: If True, skip feature orchestration warning (used by daf feature run/resume)
        source_branch: Source branch to create from when adding projects (None = prompt/default)
        on_branch_exists: Action when branch exists (error/use-existing/add-suffix/skip)
        allow_uncommitted: Allow uncommitted changes when switching branches
        sync_upstream: Sync with upstream when opening session (None = prompt)
        auto_workspace: Auto-select workspace without prompting
        sync_strategy: Strategy for syncing with upstream (merge/rebase/skip)
        worktree: Whether to use a managed Git worktree instead of the existing checkout
    """
    config_loader = ConfigLoader()
    session_manager = SessionManager(config_loader)
    config: Any = config_loader.load_config()

    # Get session using common utility (handles multi-session selection)
    session = get_session_with_prompt(session_manager, identifier, error_if_not_found=False)

    # If the found session is a ticket_creation session and the user searched by issue key
    # (not by full session name), treat it as not found.
    # This prevents `daf open PROJ-12345` from matching `creation-PROJ-12345`
    # But allows `daf open creation-PROJ-12345` or `daf open test-session-name`
    ticket_creation_session = None
    if session and session.session_type == "ticket_creation":
        # Check if identifier is a issue key that matched this session
        # (identifier != session.name means it was found by issue key, not by exact name)
        if identifier != session.name and not identifier.startswith("creation-"):
            console.print(f"[yellow]No development session found for '{identifier}'[/yellow]")
            console.print(f"[dim]Found ticket creation session '{session.name}' (for analysis only)[/dim]")
            console.print(f"[dim]To create a development session, use: [cyan]daf sync[/cyan][/dim]")
            console.print(f"[dim]To open the creation session: daf open {session.name}[/dim]")
            ticket_creation_session = session  # Save reference
            session = None  # Treat as not found

    if not session:
        # Check if identifier matches issue key pattern
        from devflow.jira.utils import is_issue_key_pattern, validate_jira_ticket

        if is_issue_key_pattern(identifier):
            # If we found a ticket_creation session, don't try to create a new one
            if ticket_creation_session:
                # Session creation analysis already exists - user should use daf sync
                # Error message already printed above in ticket_creation_session check
                sys.exit(1)

            console.print(f"[dim]Identifier looks like issue key, checking if ticket exists...[/dim]")

            # Try to validate the ticket
            from devflow.jira import JiraClient
            try:
                jira_client = JiraClient()
                ticket = validate_jira_ticket(identifier, client=jira_client)

                if ticket:
                    # Valid ticket - delegate to daf jira open
                    console.print(f"[green]✓[/green] issue tracker ticket validated, creating session...")
                    console.print()

                    from devflow.cli.commands.jira_open_command import jira_open_session
                    jira_open_session(identifier)
                    return
                else:
                    # Invalid ticket or error - message already displayed by validate_jira_ticket
                    sys.exit(1)
            except Exception as e:
                console.print(f"[yellow]⚠[/yellow] Could not validate issue tracker ticket: {e}")
                console.print(f"[red]No sessions found for '{identifier}'[/red]")
                console.print(
                    f"[dim]Use 'daf new --name {identifier} --goal \"...\"' to create a session[/dim]"
                )
                sys.exit(1)
        else:
            # Not a issue key pattern - show standard error
            console.print(f"[red]No sessions found for '{identifier}'[/red]")
            console.print(
                f"[dim]Use 'daf new --name {identifier} --goal \"...\"' to create a session[/dim]"
            )
            sys.exit(1)

    # Refuse before workspace selection or explicit conversation replacement can
    # mutate a live creation session. Recovery and launch recheck their own locks.
    try:
        assert_session_clones_unused(session)
    except TemporaryDirectoryInUseError as error:
        _report_clone_in_use(session, error)
        raise click.exceptions.Exit(1) from error

    # AAP-63377: Workspace selection
    # Select workspace using priority resolution (--workspace flag > session.workspace_name > default > prompt)
    from devflow.cli.utils import select_workspace
    selected_workspace_name = select_workspace(
        config,
        workspace_flag=workspace,
        session=session,
        skip_prompt=output_json
    )

    # Get workspace path (will be None if using old single workspace config)
    workspace_path = None
    if selected_workspace_name:
        workspace_path = get_workspace_path(config, selected_workspace_name)
        if workspace_path is None:
            console.print(f"[red]Workspace '{selected_workspace_name}' has no configured path.[/red]")
            return

        # Auto-upgrade skills and commands for this workspace if needed
        from devflow.utils.workspace_utils import ensure_workspace_skills_and_commands
        success, error = ensure_workspace_skills_and_commands(
            workspace_path, quiet=True, config=config
        )
        if not success:
            console.print(f"[yellow]⚠[/yellow] Warning: {error}")

        # AAP-64886: Save selected workspace to session if it changed
        # This ensures the -w flag persists the workspace selection for future reopens
        if selected_workspace_name != session.workspace_name:
            session.workspace_name = selected_workspace_name
            session_manager.update_session(session)

    # AAP-64497: Workspace mismatch confirmation (improved in #208)
    # Three-tier workspace selection logic:
    # Case 1: If --workspace flag provided -> already handled above, skip mismatch check
    # Case 2: If detected workspace == session workspace -> skip prompt, continue
    # Case 3: If detected workspace != session workspace -> show ALL workspaces in prompt
    #
    # Only check if:
    # - Workspace was selected (not None)
    # - User did NOT explicitly provide --workspace flag (intentional override)
    # - Session has a workspace_name (not a new/old session without workspace)
    if selected_workspace_name and not workspace and session.workspace_name:
        # Detect current workspace from cwd
        current_dir = Path.cwd()
        detected_workspace_name = _detect_workspace_from_cwd(current_dir, config_loader)

        # Case 2: If detected workspace matches session workspace, skip prompt and continue
        # (No need to prompt user when they're already in the right place)
        if detected_workspace_name and detected_workspace_name == selected_workspace_name:
            # Workspaces match - continue without prompting
            pass

        # Case 3: If detected workspace differs from selected workspace, show ALL workspaces
        elif detected_workspace_name and detected_workspace_name != selected_workspace_name:
            # Get detected workspace path for display
            detected_workspace_path = str(current_dir)

            # Get all configured workspaces
            all_workspaces = config.repos.workspaces if config and config.repos else []

            if not _handle_workspace_mismatch(
                session,
                session_manager,
                selected_workspace_name,
                detected_workspace_name,
                all_workspaces,
                detected_workspace_path=detected_workspace_path,
                skip_prompt=output_json or auto_workspace
            ):
                # User cancelled - exit without opening session
                return

            # Re-fetch selected workspace name in case user switched
            # (session.workspace_name was updated by _handle_workspace_mismatch)
            selected_workspace_name = session.workspace_name
            if selected_workspace_name:

                workspace_path = get_workspace_path(config, selected_workspace_name)
                if workspace_path is None:
                    console.print(f"[red]Workspace '{selected_workspace_name}' has no configured path.[/red]")
                    return

    # Check if session is part of a feature orchestration
    # Warn user and confirm before continuing (unless called from feature run/resume)
    if not skip_feature_warning:
        if not _check_and_warn_feature_orchestration(session, session_manager):
            # User cancelled - exit without opening
            return

    # Handle --projects flag (add multiple projects to session)
    if projects:
        console.print(f"\n[bold cyan]Adding projects to session:[/bold cyan] {session.name}\n")

        # Parse project names
        project_list = [p.strip() for p in projects.split(',')]

        # Delegate to add_project_to_session function
        from devflow.cli.commands.session_project_command import add_project_to_session

        if selected_workspace_name is None:
            console.print("[red]A workspace is required when adding projects.[/red]")
            return
        add_project_to_session(session.name, project_list, selected_workspace_name, branch=None)

        # Reload session after adding projects
        session = session_manager.get_session(session.name)
        if session is None:
            console.print("[red]Session disappeared while adding projects.[/red]")
            return

        console.print(f"\n[bold]To work on added projects, run:[/bold]")
        console.print(f"  daf open {session.name} --path <project-name>\n")

        # Exit after adding projects (don't launch Claude)
        return

    # Handle --conversation-id flag
    # This allows resuming a specific archived conversation
    if conversation_id:
        console.print(f"[cyan]Resuming conversation: {conversation_id}[/cyan]")
        if session.reactivate_conversation(conversation_id):
            console.print(f"[green]✓[/green] Reactivated conversation")
            session_manager.update_session(session)
        else:
            console.print(f"[red]✗[/red] Conversation {conversation_id} not found in this session")
            console.print(f"[dim]Use 'daf info {session.name}' to see all conversations[/dim]")
            return

    # Handle --new-conversation flag
    # This creates a new conversation and archives the current active one
    if new_conversation:
        # Get the active conversation to copy its settings
        active_conv = session.active_conversation
        if not active_conv:
            console.print(f"[red]✗[/red] No active conversation found to create a new one from")
            console.print(f"[dim]This flag requires an existing conversation in the session[/dim]")
            return

        replacement_backend = resolve_agent_backend(
            cli_override=agent,
            session=session,
            config=config,
            model_profile=model_profile or session.model_profile,
        )
        if not active_conv.project_path or (
            not active_conv.branch and replacement_backend not in ("opencode", "opencode-ai", "kilo")
        ):
            console.print("[red]Active conversation is missing project or branch information.[/red]")
            return

        # Get the working directory and project path
        working_dir = session.working_directory
        if not working_dir:
            console.print(f"[red]✗[/red] No working directory set")
            return

        # AAP-63377: Use selected workspace path
        # Create new conversation (this archives the current one)
        try:
            with unused_session_clones(session):
                console.print(
                    f"[yellow]Archiving current conversation "
                    f"({active_conv.message_count} messages)[/yellow]"
                )
                new_conv = session.create_new_conversation(
                    working_dir=working_dir,
                    project_path=active_conv.project_path,
                    branch=active_conv.branch or "",
                    base_branch=active_conv.base_branch or "main",
                    remote_url=active_conv.remote_url,
                    workspace=workspace_path,
                )
                new_conv.temp_directory = active_conv.temp_directory
                new_conv.original_project_path = active_conv.original_project_path
                new_conv.worktree_path = active_conv.worktree_path
                new_conv.worktree_source_fingerprint = active_conv.worktree_source_fingerprint

                # Only this freshly allocated context is proven never launched.
                # Never retrofit that proof onto a legacy pending record.
                new_conv.agent_launch_started = False
                if replacement_backend in ("opencode", "opencode-ai", "kilo"):
                    from devflow.agent.factory import generate_agent_session_id

                    new_conv.ai_agent_session_id = generate_agent_session_id(replacement_backend)
                    new_conv.conversation_history = [new_conv.ai_agent_session_id]
                session_manager.update_session(session)
        except TemporaryDirectoryInUseError as error:
            _report_clone_in_use(session, error)
            raise click.exceptions.Exit(1) from error

        agent_name = get_agent_display_name(
            resolve_agent_backend(
                cli_override=agent,
                session=session,
                config=config,
                model_profile=model_profile or session.model_profile,
            )
        )
        console.print(f"[green]✓[/green] Created new conversation with fresh {agent_name} session")
        console.print(f"[dim]New session ID: {new_conv.ai_agent_session_id}[/dim]")

    # Multi-project session detection (Issue #149)
    # Check if this is a multi-project session (one conversation, multiple projects)
    active_conv = session.active_conversation
    is_multi_project_session = active_conv and active_conv.is_multi_project
    if active_conv and is_multi_project_session:
        # Multi-project session: skip conversation selection
        # The single conversation already has access to all projects
        console.print(f"[dim]Multi-project session detected: {len(active_conv.get_all_repo_names())} projects[/dim]")
        for repo in active_conv.get_all_repo_names():
            console.print(f"[dim]  • {repo}[/dim]")
        # Skip to Claude Code launch - no conversation selection needed
    # Multi-conversation selection (old mode)
    # If --path parameter is provided, auto-detect the conversation based on path
    # Otherwise prompt user to select which conversation to open
    elif path:
        # User provided --path parameter - auto-detect conversation
        detected_repo_name = _detect_working_directory_from_path(Path(path), config_loader)

        if not detected_repo_name:
            console.print(f"[red]✗[/red] Could not detect repository from path: {path}")
            console.print(f"[yellow]Please specify a valid repository path or name[/yellow]")
            return

        # Check if conversation exists for this detected repository
        existing_conversation = session.get_conversation(detected_repo_name)

        if existing_conversation:
            # Conversation exists for specified path - switch to it
            console.print(f"[dim]Detected working directory from --path: {detected_repo_name}[/dim]")
            session.working_directory = detected_repo_name
            session_manager.update_session(session)
        elif len(session.conversations) > 0:
            # Conversation does NOT exist for this path, but other conversations exist
            # Create new conversation for this path
            console.print(f"[yellow]⚠ No conversation found for repository: {detected_repo_name}[/yellow]")
            console.print(f"[cyan]Creating new conversation for: {detected_repo_name}[/cyan]")

            if not _create_conversation_for_path(session, detected_repo_name, Path(path), session_manager, config_loader):
                # User cancelled or failed to create conversation
                return
        # else: No conversations exist yet - will be handled by _prompt_for_working_directory below
    elif len(session.conversations) > 1:
        # No --path parameter and multiple conversations exist - prompt user to select
        if not _handle_conversation_selection_without_detection(session, session_manager, config_loader):
            # User cancelled or failed to select/create conversation
            return
    else:
        # Single conversation or no conversations yet
        # Auto-detect working directory from current directory
        current_dir = Path.cwd()
        detected_repo_name = _detect_working_directory_from_cwd(current_dir, config_loader)

        if detected_repo_name:
            # Check if conversation exists for this detected repository
            existing_conversation = session.get_conversation(detected_repo_name)

            if existing_conversation:
                # Conversation exists for current directory - switch to it
                console.print(f"[dim]Detected working directory: {detected_repo_name}[/dim]")
                session.working_directory = detected_repo_name
                session_manager.update_session(session)
            elif session.conversations:
                # Conversation does NOT exist for current directory, but other conversations exist
                # Prompt user to create new conversation or select existing one
                if not _handle_conversation_selection(session, detected_repo_name, current_dir, session_manager, config_loader):
                    # User cancelled or failed to select/create conversation
                    return
            # else: No conversations exist yet - will be handled by _prompt_for_working_directory below
        else:
            # Not in a detected repository - if conversations exist and no working_directory
            # is set, prompt to select one or create a new one
            if session.conversations and len(session.conversations) > 0 and not session.working_directory:
                if not _handle_conversation_selection_without_detection(session, session_manager, config_loader):
                    # User cancelled or failed to select/create conversation
                    return

    # Check if this is a first-time launch
    # This happens when:
    # 1. Sessions created via 'daf sync' (no ai_agent_session_id)
    # 2. Session has a ai_agent_session_id but the agent reports the session doesn't exist
    # 3. Session has a "pending-capture" placeholder (OpenCode ID not yet captured)
    # Use conversation-based API
    from devflow.agent.factory import is_pending_capture
    active_conv = session.active_conversation
    identity_preexisting = bool(active_conv and active_conv.ai_agent_session_id)
    has_real_session_id = (
        active_conv
        and active_conv.ai_agent_session_id
        and not is_pending_capture(active_conv.ai_agent_session_id)
    )

    # Resolve the profile before the backend: an explicit --model-profile selects
    # the agent adapter for this launch and must beat the stored session backend.
    effective_profile_name = model_profile or session.model_profile
    effective_agent_backend = resolve_agent_backend(
        cli_override=agent,
        session=session,
        config=config,
        model_profile=effective_profile_name,
    )
    agent_name = get_agent_display_name(effective_agent_backend)
    is_first_launch = not has_real_session_id or (
        new_conversation and effective_agent_backend not in ("opencode", "opencode-ai", "kilo")
    )

    # Persist command profile/backend overrides for subsequent resumes.
    profile_changed = bool(model_profile and model_profile != session.model_profile)
    backend_changed = effective_agent_backend != session.agent_backend
    if profile_changed:
        session.model_profile = model_profile
    if backend_changed:
        session.agent_backend = effective_agent_backend
    if profile_changed or backend_changed:
        session_manager.update_session(session)

    # Recover before testing agent-session existence or replacing a native ID.
    # A missing clone must never cause a different repository/conversation launch.
    if active_conv and active_conv.worktree_path:
        if not _restore_session_worktree(session, session_manager, config):
            raise click.exceptions.Exit(1)
    elif active_conv and active_conv.temp_directory:
        if not _restore_session_clone(session, session_manager, config):
            raise click.exceptions.Exit(1)

    if (
        effective_agent_backend in ("opencode", "opencode-ai", "kilo")
        and active_conv
        and (
            not active_conv.ai_agent_session_id
            or is_pending_capture(active_conv.ai_agent_session_id)
        )
        and active_conv.agent_launch_started is not False
    ):
        _refuse_unverified_opencode_session(
            session.name,
            "the saved ID is missing or pending-capture and there is no verified launch ID "
            "or explicit never-launched provenance; automatic recovery is unavailable",
            output_json,
            backend=effective_agent_backend,
            project_path=(
                active_conv.temp_directory
                or active_conv.worktree_path
                or active_conv.project_path
            ),
        )

    if (
        not is_first_launch
        and active_conv
        and active_conv.ai_agent_session_id
        and active_conv.project_path
    ):
        # Check if the session exists using the agent-aware check
        # This handles both Claude (.jsonl file) and OpenCode (database query) correctly
        from devflow.agent import create_agent_client

        agent_client = create_agent_client(effective_agent_backend)
        agent_name = agent_client.get_agent_name()

        # Agent sessions are scoped to the project directory where the agent
        # was launched. Temporary clones must therefore be checked at their
        # recorded path, not at the stable source repository path.
        check_path = active_conv.temp_directory or active_conv.project_path
        console.print(f"[dim]Checking for existing {agent_name} session...[/dim]")

        if isinstance(agent_client, (OpenCodeAgent, KiloAgent)):
            query_error = (
                KiloSessionQueryError
                if isinstance(agent_client, KiloAgent)
                else OpenCodeSessionQueryError
            )
            try:
                capture_timeout = (
                    KILO_CAPTURE_TIMEOUT
                    if isinstance(agent_client, KiloAgent)
                    else OPENCODE_CAPTURE_TIMEOUT
                )
                conversation_exists = (
                    active_conv.ai_agent_session_id
                    in agent_client.get_existing_sessions(
                        check_path, timeout=capture_timeout, strict=True
                    )
                )
            except query_error as exc:
                _refuse_unverified_opencode_session(
                    session.name,
                    str(exc),
                    output_json,
                    backend=effective_agent_backend,
                    project_path=check_path,
                )
            if not conversation_exists:
                _refuse_unverified_opencode_session(
                    session.name,
                    "the saved native ID was not found in this project",
                    output_json,
                    backend=effective_agent_backend,
                    project_path=check_path,
                )
        else:
            conversation_exists = agent_client.session_exists(active_conv.ai_agent_session_id, check_path)
        console.print(f"[dim]  {'found' if conversation_exists else 'not found'}[/dim]")

        if not conversation_exists:
            if session.session_type in ("ticket_creation", "investigation"):
                # For ticket_creation and investigation sessions, no session at stable location means first launch
                # Don't generate new session ID yet - will check again after temp directory handling
                console.print(f"[dim]No session at stable location - will verify after temp directory handling[/dim]")
            else:
                # Normal sessions: missing session means we need a new session ID
                console.print(f"\n[yellow]⚠ Session not found for {agent_name} session {active_conv.ai_agent_session_id}[/yellow]")
                console.print(f"[dim]This can happen if the session was interrupted or {agent_name} failed to start.[/dim]")
                console.print(f"[dim]Will create a new conversation with a new session ID.[/dim]")
                is_first_launch = True

    if is_first_launch:
        console.print(f"\n[cyan]First-time launch for session: {session.name}[/cyan]")
        if not (active_conv and active_conv.ai_agent_session_id):
            console.print(f"[dim]This session was synced but hasn't been opened yet.[/dim]")

        # Generate a new session ID for the active conversation
        # For Claude-style agents (claude, ollama), use UUID format
        # For self-ID agents (opencode), use a placeholder that will be replaced after launch
        from devflow.agent.factory import generate_agent_session_id
        new_session_id = generate_agent_session_id(effective_agent_backend)

        # Update the active conversation with the new session ID
        if session.active_conversation:
            session.active_conversation.ai_agent_session_id = new_session_id
        else:
            # No active conversation exists - this shouldn't happen but handle gracefully
            # The conversation will be created by _prompt_for_working_directory below
            pass

        session_manager.update_session(session)
        console.print(f"[dim]Generated new session ID: {new_session_id}[/dim]")

    # Handle missing project_path (can happen with synced sessions)
    # Check conversation-based API for project_path
    # Skip this check for multi-project sessions (they use workspace_path instead)
    if not is_multi_project_session and not (active_conv and active_conv.project_path):
        console.print(f"\n[yellow]⚠ Session is missing working directory information[/yellow]")
        console.print(f"[dim]This can happen when sessions are created via 'daf sync'[/dim]")

        if not _prompt_for_working_directory(
            session,
            config_loader,
            session_manager,
            selected_workspace_name,
            create_branch=create_branch,
            source_branch=source_branch,
            on_branch_exists=on_branch_exists,
            allow_uncommitted=allow_uncommitted,
            sync_upstream=sync_upstream,
        ):
            # User cancelled or failed to set working directory
            # Error message already printed in _prompt_for_working_directory
            return
        # Refresh active_conv after working directory was set
        active_conv = session.active_conversation

    # Handle temporary directory for ticket_creation and investigation sessions
    if session.session_type in ("ticket_creation", "investigation"):
        if not (active_conv and active_conv.temp_directory):
            if _handle_temp_directory_for_ticket_creation(session, session_manager, config) is False:
                raise click.exceptions.Exit(1)
        # Refresh active_conv after temp directory handling
        active_conv = session.active_conversation

        # After temp directory handling, verify if session was restored
        # If not, we need to treat this as a first launch
        if (
            not is_first_launch
            and active_conv
            and active_conv.ai_agent_session_id
            and active_conv.project_path
            and effective_agent_backend not in ("opencode", "opencode-ai", "kilo")
        ):
            from devflow.agent import create_agent_client
            agent_client = create_agent_client(effective_agent_backend)
            agent_name = agent_client.get_agent_name()

            conversation_exists = agent_client.session_exists(active_conv.ai_agent_session_id, active_conv.project_path)

            if not conversation_exists:
                # Session was not restored - this means user quit the session early
                # before any conversation was created. Generate a new session ID.
                console.print(f"\n[yellow]⚠ {agent_name} session was not restored (session was quit before any work was done)[/yellow]")
                console.print(f"[dim]Generating new session ID for fresh start[/dim]")
                is_first_launch = True

                # Generate new session ID (agent-aware: placeholder for self-ID backends)
                from devflow.agent.factory import generate_agent_session_id
                new_session_id = generate_agent_session_id(effective_agent_backend)

                if session.active_conversation:
                    session.active_conversation.ai_agent_session_id = new_session_id

                session_manager.update_session(session)
                console.print(f"[dim]Generated new session ID: {new_session_id}[/dim]")

    # Offer worktree isolation on every eligible interactive first launch. Isolated
    # paths do not contend for the source checkout's branch or index; declining
    # preserves the current clone/strict-mode conflict behavior.
    if not _prepare_session_worktree(
        session,
        active_conv,
        session_manager,
        config,
        requested=worktree,
        first_launch=is_first_launch,
        identity_preexisting=identity_preexisting,
        output_json=output_json,
    ):
        return

    # Check for concurrent active sessions in the same project BEFORE any git operations
    # This preserves the legacy shared-checkout behavior when the user declines worktrees.
    if active_conv and active_conv.project_path:
        concurrency_result = check_concurrent_session(session_manager, active_conv.project_path, session.name, selected_workspace_name, action="open", config=config)
        if not concurrency_result.safe_to_proceed:
            return
        if concurrency_result.clone_path:
            active_conv.temp_directory = concurrency_result.clone_path
            active_conv.original_project_path = active_conv.project_path
            active_conv.project_path = concurrency_result.clone_path
            session_manager.update_session(session)

    # Feature orchestration: Create story-specific branch from feature branch
    # Each story gets its own branch, all merge back to the feature branch
    # MULTI-PROJECT: Ensure feature branch exists in ALL repos that are part of this session
    if session.conversations:
        from devflow.orchestration.feature import FeatureManager
        from devflow.cli.commands.feature_command import _ensure_feature_branch, _create_story_branch

        try:
            feature_manager = FeatureManager()
            feature_context = feature_manager.get_session_context(session.name)

            if feature_context:
                feature = feature_context['feature']
                feature_branch = feature.branch
                feature_base_branch = feature.base_branch

                # Generate story branch name: feature/demo1-aap-70185
                story_branch = f"{feature_branch}-{session.issue_key.lower()}" if session.issue_key else f"{feature_branch}-{session.name}"

                console.print(f"[dim]🎯 Feature orchestration: {feature.name}[/dim]")

                # Multi-project support: Handle both patterns
                # Pattern 1: Multi-conversation (separate conversations per repo)
                # Pattern 2: Single multi-project conversation (one conversation, multiple projects)
                for working_dir, conversation in session.conversations.items():
                    conv_context = conversation.active_session

                    if not conv_context:
                        continue

                    # Pattern 2: Multi-project conversation (one conversation with multiple projects)
                    if conv_context.is_multi_project and conv_context.projects:
                        for repo_name, project_info in conv_context.projects.items():
                            # Step 1: Ensure feature branch exists in this repo
                            if not _ensure_feature_branch(project_info.project_path, feature_branch, feature_base_branch):
                                console.print(f"[yellow]⚠[/yellow] Failed to ensure feature branch exists in {repo_name}")
                                continue

                            # Step 2: Create story branch from feature branch (with user choice)
                            success, selected_branch = _create_story_branch(project_info.project_path, story_branch, feature_branch)
                            if success:
                                # Update project's branch to selected branch
                                if project_info.branch != selected_branch:
                                    project_info.branch = selected_branch
                                    # Set base_branch based on selected branch
                                    if selected_branch == feature_branch:
                                        project_info.base_branch = feature_base_branch
                                    else:
                                        project_info.base_branch = feature_branch
                                    session_manager.update_session(session)
                                    console.print(f"[dim]Branch: {selected_branch} → {project_info.base_branch} ({repo_name})[/dim]")
                            else:
                                console.print(f"[yellow]⚠[/yellow] Failed to set up branch in {repo_name}, using feature branch")
                                if project_info.branch != feature_branch:
                                    project_info.branch = feature_branch
                                    project_info.base_branch = feature_base_branch
                                    session_manager.update_session(session)

                    # Pattern 1: Single-project conversation
                    elif conv_context.project_path:
                        repo_name = working_dir or "main"

                        # Step 1: Ensure feature branch exists in this repo
                        if not _ensure_feature_branch(conv_context.project_path, feature_branch, feature_base_branch):
                            console.print(f"[yellow]⚠[/yellow] Failed to ensure feature branch exists in {repo_name}")
                            continue

                        # Step 2: Create story branch from feature branch (only for active conversation, with user choice)
                        if active_conv and conv_context.project_path == active_conv.project_path:
                            success, selected_branch = _create_story_branch(conv_context.project_path, story_branch, feature_branch)
                            if success:
                                # Set session's branch to selected branch
                                if conv_context.branch != selected_branch:
                                    conv_context.branch = selected_branch
                                    # Set base_branch based on selected branch
                                    if selected_branch == feature_branch:
                                        conv_context.base_branch = feature_base_branch
                                    else:
                                        conv_context.base_branch = feature_branch
                                    session_manager.update_session(session)
                                    console.print(f"[dim]Branch: {selected_branch} → {conv_context.base_branch} ({repo_name})[/dim]")
                            else:
                                console.print(f"[yellow]⚠[/yellow] Failed to set up branch in {repo_name}, using feature branch")
                                if conv_context.branch != feature_branch:
                                    conv_context.branch = feature_branch
                                    conv_context.base_branch = feature_base_branch
                                    session_manager.update_session(session)

        except Exception as e:
            # Silently skip if feature lookup fails
            console.print(f"[yellow]⚠[/yellow] Feature orchestration error: {e}")
            pass

    # Handle missing branch (can happen with synced sessions on first launch)
    # Skip branch creation for ticket_creation sessions (analysis-only) - PROJ-62990
    # Check session type BEFORE is_first_launch to prevent prompt for ticket_creation sessions
    if session.session_type == "ticket_creation":
        # Always skip branch creation for ticket_creation sessions regardless of is_first_launch
        if is_first_launch and active_conv and not active_conv.branch and active_conv.project_path:
            console.print(f"[dim]Skipping branch creation (session_type: {session.session_type})[/dim]")
    elif is_first_launch and active_conv and not active_conv.branch and active_conv.project_path:
        # Import here to avoid circular dependency
        from devflow.cli.commands.new_command import _handle_branch_creation

        # Use issue_key if available, otherwise use session name for branch creation
        branch_identifier = session.issue_key if session.issue_key else session.name
        # Prompt user for branch creation strategy (same as daf new)
        branch_result = _handle_branch_creation(
            active_conv.project_path,
            branch_identifier,
            session.goal
        )

        # Check if user explicitly cancelled due to uncommitted changes
        if branch_result is False:
            console.print("\n[yellow]Session open cancelled[/yellow]")
            return

        # Handle return value: could be tuple (branch, source_branch) or just branch name
        source_branch_for_base = None
        branch: Optional[str]
        if isinstance(branch_result, tuple):
            branch, source_branch_for_base = branch_result
        elif isinstance(branch_result, str):
            branch = branch_result
        else:
            branch = None

        # A skipped branch creation still needs the current branch persisted.
        if branch is None and active_conv.project_path:
            branch = GitUtils.get_current_branch(Path(active_conv.project_path))

        if branch:
            # Update active conversation's branch
            if session.active_conversation:
                session.active_conversation.branch = branch
                # Set base_branch to source_branch if available (fixes #139 - no sync prompt after creating branch)
                if source_branch_for_base:
                    session.active_conversation.base_branch = source_branch_for_base
            session_manager.update_session(session)

    # Display session summary (use conversation-based API)
    issue_display = f" ({session.issue_key})" if session.issue_key else ""
    action = "Opening" if is_first_launch else "Reopening"
    console.print(f"\n[bold]📋 {action}: {session.name}{issue_display}[/bold]")
    console.print(f"📁 Working Directory: {session.working_directory}")
    if active_conv and active_conv.project_path:
        console.print(f"📂 Path: {active_conv.project_path}")
    if active_conv and active_conv.branch:
        console.print(f"🌿 Branch: {active_conv.branch}")
    status_text, status_color = get_status_display(session.status)
    console.print(f"📊 Status: [{status_color}]{status_text}[/{status_color}]")
    if not is_first_launch:
        message_count = active_conv.message_count if active_conv else 0
        console.print(f"💬 Messages: {message_count}")
    console.print(f"📅 Last active: {session.last_active.strftime('%Y-%m-%d %H:%M')}")
    if active_conv and active_conv.ai_agent_session_id:
        console.print(f"🆔 {agent_name} Session ID: {active_conv.ai_agent_session_id}")

    # Feature orchestration awareness
    _display_feature_context(session)

    # Generate and display session summary
    _display_session_summary(session)

    # Show recent notes
    session_dir = config_loader.get_session_dir(session.name)
    notes_file = session_dir / "notes.md"
    if notes_file.exists():
        console.print("\n[bold]Recent notes:[/bold]")
        with open(notes_file, "r") as f:
            lines = f.readlines()
            # Show last 10 lines
            console.print("".join(lines[-10:]))

    # Load config for prompt settings
    config = config_loader.load_config()

    # Handle git branch sync and checkout if needed
    # Skip for ticket_creation sessions - they use placeholder branches and don't need git operations
    if active_conv and active_conv.project_path and active_conv.branch and session.session_type != "ticket_creation":
        remote_url = active_conv.remote_url if active_conv else None
        base_branch_for_checkout = active_conv.base_branch if active_conv and active_conv.base_branch else None
        checkout_successful = _checkout_and_sync_session_branch(
            active_conv.project_path,
            active_conv.branch,
            config,
            base_branch_for_checkout,
            remote_url,
        )

        # Only proceed to sync check if checkout succeeded
        if not checkout_successful:
            console.print(f"[yellow]⚠ Cannot proceed: not on session branch '{active_conv.branch}'[/yellow]")
            console.print(f"[dim]Branch sync check requires being on the correct branch[/dim]")
            _log_error(f"Branch checkout failed or declined - cannot sync with base branch")
            return

        # Check if branch is behind base branch and offer to sync
        base_branch = active_conv.base_branch if active_conv and active_conv.base_branch else (GitUtils.get_default_branch(Path(active_conv.project_path)) or "main")
        sync_successful = _check_and_sync_with_base_branch(
            active_conv.project_path,
            active_conv.branch,
            base_branch,
            identifier,
            config,
            sync_upstream=sync_upstream,
            sync_strategy=sync_strategy,
        )

        # Stop execution if sync failed (merge/rebase conflicts)
        if not sync_successful:
            _log_error("Branch sync failed - cannot continue until conflicts are resolved")
            return

        # Check for unresolved merge conflicts before continuing
        if GitUtils.has_merge_conflicts(Path(active_conv.project_path)):
            _log_error(f"Merge conflicts detected before launching {agent_name}")
            _display_conflict_resolution_help(active_conv.project_path, session.name, agent_name=agent_name)
            return

    # Issue tracker auto-transition: New/To Do → In Progress
    # Skip for ticket_creation sessions (analysis-only, no status changes)
    # Skip if skip_jira_transition flag is set (e.g., from daf jira open command)
    if skip_jira_transition:
        console.print(f"[dim]Skipping issue tracker status transition (opened via daf jira open)[/dim]")
    elif config and session.issue_key and session.session_type != "ticket_creation":
        # Detect backend for this session
        backend = get_issue_tracker_backend(session, config)
        console.print(f"[dim]Detected issue tracker backend: {backend}[/dim]")

        if backend == "jira":
            # JIRA-specific transition logic (strict, blocking)
            from devflow.jira import JiraClient
            jira_client = JiraClient()
            try:
                ticket_data = jira_client.get_ticket(session.issue_key)
                if not session.issue_metadata:
                    session.issue_metadata = {}
                session.issue_metadata["status"] = ticket_data.get("status")
                console.print(f"[dim]Current JIRA status: {session.issue_metadata.get('status')}[/dim]")
            except JiraNotFoundError as e:
                console.print(f"[yellow]⚠[/yellow] JIRA ticket not found: {e}")
            except (JiraAuthError, JiraApiError, JiraConnectionError) as e:
                console.print(f"[dim]Could not fetch JIRA status: {e}[/dim]")

            # Check if ticket is in a closed/done state and handle reopening
            current_status = session.issue_metadata.get("status") if session.issue_metadata else None
            if current_status and _is_closed_status(current_status):
                if not _handle_closed_ticket_reopen(session, jira_client):
                    # User declined to reopen or reopen failed
                    return

            # Attempt JIRA transition and stop if it fails (JIRA is strict)
            if not jira_transition_on_start(session, config):
                console.print(f"\n[red]Cannot continue without successful JIRA transition[/red]")
                console.print(f"[yellow]Please update the required fields in JIRA and try again[/yellow]")
                return

            # Save updated session (JIRA status may have changed)
            session_manager.update_session(session)

        elif backend == "github":
            # GitHub-specific transition logic (non-blocking, advisory)
            # GitHub transitions are less strict - we don't block session start
            github_transition_on_start(session, config)
            session_manager.update_session(session)

        else:
            # Unknown backend - skip transition
            console.print(f"[dim]Skipping transition for unknown backend: {backend}[/dim]")

    elif session.session_type == "ticket_creation":
        console.print(f"[dim]Skipping issue tracker status transition (session_type: ticket_creation)[/dim]")

    # Resolve the display name before entering the guarded launch block so the
    # error handler can always identify the selected backend.
    from devflow.agent.factory import (
        get_agent_display_name as _get_display_name,
        get_agent_metadata,
    )
    _display_agent_name = _get_display_name(effective_agent_backend)
    _agent_executable = get_agent_metadata(effective_agent_backend).get(
        "cli_command", effective_agent_backend
    )
    from devflow.agent import create_agent_client

    agent_client = create_agent_client(effective_agent_backend)
    model_provider_profile: Optional[Dict[str, Any]] = None
    env: Dict[str, str] = {}
    launch_phase = "launch" if is_first_launch else "resume"
    clone_locks = ExitStack()

    def persist_launch_attempt() -> None:
        """Consume never-launched proof before the adapter can create native state."""
        if active_conv and active_conv.agent_launch_started is False:
            # Merge only this transition into the latest metadata, not a setup
            # snapshot that could overwrite notes, tags, or another conversation.
            session_manager.index = session_manager.config_loader.load_sessions()
            current_session = session_manager.get_session(session.name)
            current_conv = current_session.active_conversation if current_session else None
            if (
                not current_session
                or not current_conv
                or current_conv.created != active_conv.created
                or current_conv.ai_agent_session_id != active_conv.ai_agent_session_id
                or current_conv.project_path != active_conv.project_path
                or current_conv.workspace_path != active_conv.workspace_path
                or current_conv.temp_directory != active_conv.temp_directory
                or current_conv.worktree_path != active_conv.worktree_path
                or current_conv.branch != active_conv.branch
                or current_conv.agent_launch_started is not False
            ):
                raise RuntimeError("Conversation changed during setup; retry daf open")
            current_conv.agent_launch_started = True
            session_manager.update_session(current_session)
            active_conv.agent_launch_started = True

    def persist_native_session_id(native_id: str) -> None:
        """Save launch-proven identity before starting or waiting for OpenCode."""
        if active_conv:
            active_conv.ai_agent_session_id = native_id
            session_manager.index = session_manager.config_loader.load_sessions()
            sync_captured_agent_session(
                session_manager, session, session.name, effective_agent_backend
            )

    try:
        # Get active model provider profile
        from devflow.utils.model_provider import apply_model_override, get_model_name_from_profile
        model_provider_profile = get_active_profile(
            config,
            override_profile_name=effective_profile_name,
            agent_backend=effective_agent_backend,
            command="open",
        ) if config else None
        profile_model_id = get_model_name_from_profile(model_provider_profile, command="open")
        if model is not None:
            effective_model_id: Optional[str] = model
        elif model_profile is not None:
            # An explicit profile is an intentional selection, so use its
            # model instead of carrying an override from the previous profile.
            effective_model_id = profile_model_id
        else:
            effective_model_id = session.model_id or profile_model_id
        model_provider_profile = apply_model_override(
            model_provider_profile, effective_model_id
        )

        if session.model_id != effective_model_id:
            session.model_id = effective_model_id
            session_manager.update_session(session)

        # Check if we should launch Claude Code (after resolving and persisting
        # the effective model selection).
        if not should_launch_claude_code(
            config=config, mock_mode=True, agent_backend=effective_agent_backend
        ):
            return

        # Display launch/resume message using correct agent name.
        if is_first_launch:
            console.print(f"\n[cyan]Launching {_display_agent_name} for the first time...[/cyan]")
        else:
            console.print(f"\n[cyan]Resuming {_display_agent_name} session...[/cyan]")

        # Update session status and start work session.
        session.status = "in_progress"
        session_manager.start_work_session(identifier)

        # Install cleanup before any further fallible setup work.
        setup_signal_handlers(session, session_manager, identifier, config)

        # Display context banner.
        jira_url = config.jira.url if config and config.jira else None
        _display_resume_banner(session, jira_url)

        # Note: daf-workflow skill is auto-loaded, no validation needed.
        if active_conv and not _validate_context_files(session, config_loader):
            session_manager.end_work_session(identifier, status="paused")
            return

        # Display which model provider is being used
        if model_provider_profile:
            provider_name = get_profile_display_name(model_provider_profile)
            console.print(f"[dim]Using model provider: {provider_name}[/dim]")

        # Build environment variables from model provider profile
        env = build_env_from_profile(model_provider_profile)

        # Set additional DevAIFlow environment variables
        # DEVAIFLOW_IN_SESSION: Flag to indicate we're inside an AI session (used by safety guards)
        # AI_AGENT_SESSION_ID: Generic session ID (works with any AI agent)
        env["DEVAIFLOW_IN_SESSION"] = "1"
        env["DAF_SESSION_NAME"] = session.name
        env["CS_SESSION_NAME"] = session.name  # backward compat
        env["DAF_COMMAND"] = "open"
        if active_conv and active_conv.ai_agent_session_id:
            env["AI_AGENT_SESSION_ID"] = active_conv.ai_agent_session_id

        # Set GCP Vertex AI region if configured (deprecated - use model_provider instead)
        if config and config.gcp_vertex_region and not model_provider_profile:
            env["CLOUD_ML_REGION"] = config.gcp_vertex_region

        if is_first_launch:
            # First launch: use --session-id with initial prompt
            # Check if this session has multiple conversations (multi-project work)
            current_project = session.working_directory
            other_projects = None
            if len(session.conversations) > 1:
                # Build list of other project names (excluding current)
                other_projects = [
                    working_dir for working_dir in session.conversations.keys()
                    if working_dir != current_project
                ]

            # AAP-XXXXX: Use selected workspace instead of default workspace for skill discovery
            workspace = None
            if selected_workspace_name and config and config.repos:
                workspace = get_workspace_path(config, selected_workspace_name)
            elif config and config.repos:
                workspace = config.repos.get_default_workspace_path()

            # Collect project paths for multi-project sessions
            project_paths_dict = None
            if active_conv and active_conv.is_multi_project and active_conv.projects:
                project_paths_dict = {
                    repo_name: proj_info.project_path
                    for repo_name, proj_info in active_conv.projects.items()
                }

            if headless:
                initial_prompt = _generate_initial_prompt(
                    name=session.name,
                    goal=session.goal,
                    issue_key=session.issue_key,
                    issue_title=session.issue_metadata.get("summary") if session.issue_metadata else None,
                    session_type=session.session_type,
                    current_project=current_project,
                    other_projects=other_projects,
                    project_path=active_conv.project_path if active_conv else None,
                    workspace=workspace,
                    is_multi_project=active_conv.is_multi_project if active_conv else False,
                    project_paths=project_paths_dict,
                )
            else:
                initial_prompt = "Read your daf-workflow skill and follow the Session Initialization instructions."

            # Get workspace path for skills discovery
            # AAP-XXXXX: Use selected workspace instead of default workspace
            workspace_path_for_cmd = None
            if selected_workspace_name and config and config.repos:
                workspace_path_for_cmd = get_workspace_path(config, selected_workspace_name)
            elif config and config.repos:
                workspace_path_for_cmd = config.repos.get_default_workspace_path()

            # Get project path from active conversation
            # For multi-project sessions, use workspace_path instead
            # Fallback to workspace_path from config if active_conv.workspace_path is not set
            if active_conv and active_conv.is_multi_project:
                project_path = active_conv.workspace_path or workspace_path
                launch_dir = active_conv.workspace_path or workspace_path
            else:
                project_path = active_conv.project_path if active_conv else None
                launch_dir = active_conv.project_path if active_conv else None

            # Use effective agent backend (session-stored > config > "claude")
            agent_backend = effective_agent_backend

            # Warn if agent does not support permission prompts
            if not agent_client.supports_permission_prompts():
                console.print(
                    "\n[bold yellow]⚠  Warning:[/bold yellow] [yellow]"
                    f"{agent_client.get_agent_name()} does not support permission prompts. "
                    "Code may be modified without confirmation.[/yellow]"
                )

            # Set terminal window/tab title before launching Claude Code
            if not output_json:
                _set_terminal_title(session)

            # Launch agent with snapshot/capture lifecycle
            from devflow.agent.factory import launch_and_capture
            launch_failed = False
            try:
                if active_conv and launch_dir:
                    launch_and_capture(
                        agent_client, agent_backend, launch_dir, active_conv,
                        initial_prompt=initial_prompt,
                        session_id=active_conv.ai_agent_session_id,
                        model_provider_profile=model_provider_profile,
                        workspace_path=workspace_path_for_cmd,
                        config=config,
                        env=env,
                        headless=headless,
                        auto_approve=auto_approve,
                        reasoning_effort=reasoning_effort,
                        model_override=effective_model_id,
                        display_name=session.name,
                        session=session,
                        phase="launch",
                        on_session_id=persist_native_session_id,
                        on_launch=persist_launch_attempt,
                    )
            except Exception:
                launch_failed = True
                raise
            finally:
                session_manager.index = session_manager.config_loader.load_sessions()
                current_session = sync_captured_agent_session(
                    session_manager,
                    session,
                    session.name,
                    agent_backend,
                )
                if current_session is None:
                    current_session = session_manager.get_session(session.name) or session

                if not is_cleanup_done() and not launch_failed:
                    console.print(f"\n[green]✓[/green] {_display_agent_name} session completed")

                    # Persist paused status and close the work interval
                    # together so exit tracking cannot be left half-written.
                    current_session = (
                        session_manager.end_work_session(
                            current_session.name, status="paused"
                        )
                        or current_session
                    )

                    console.print(f"[dim]Resume anytime with: daf open {current_session.name}[/dim]")

                    # Save conversation file to stable location before cleaning up temp directory
                    if current_session.active_conversation and (
                        current_session.active_conversation.temp_directory
                        or current_session.active_conversation.worktree_path
                    ):
                        managed_path = (
                            current_session.active_conversation.worktree_path
                            or current_session.active_conversation.temp_directory
                        )
                        if managed_path:
                            _copy_conversation_from_temp(current_session, managed_path, config)

                    # Offer explicit completion while the clone remains available.
                    _prompt_for_complete_on_exit(current_session, config)

                    # Keep temporary directories while the session is paused.
                    # Explicit `daf complete` or `daf delete` owns cleanup so a
                    # restart can resume from the same agent project path.
        else:
            # Resume existing session
            # Use effective agent backend (session-stored > config > "claude")
            agent_backend = effective_agent_backend

            # Initialize self-ID capture state (used by self-identifying agents)
            _resume_needs_capture = False
            _resume_sessions_before: Set[str] = set()
            oc_project_path = None

            # For Claude and Ollama agents, use resume with skills directories
            # Other agents may not support resume in the same way
            if active_conv is None:
                raise RuntimeError("Session has no active conversation to launch")

            managed_path = active_conv.worktree_path or active_conv.temp_directory
            if managed_path:
                from devflow.utils.clone_cache import CloneCache

                CloneCache(config).use(Path(managed_path))
            clone_locks.enter_context(temporary_directory_lock(managed_path))
            if managed_path and not Path(managed_path).is_dir():
                workspace_kind = (
                    "Managed worktree" if active_conv.worktree_path else "Cached clone"
                )
                raise FileNotFoundError(
                    f"{workspace_kind} disappeared; retry daf open to restore it"
                )

            if agent_backend in ("claude", "ollama", "ollama-claude"):
                # Build resume command with --model flag if using alternative provider
                from devflow.utils.model_provider import get_profile_arguments
                agent_cmd = "ollama" if agent_backend in ("ollama", "ollama-claude") else "claude"
                base_cmd = [agent_cmd]

                if agent_cmd == "ollama":
                    base_cmd.extend(["launch", "claude"])

                base_cmd.extend(get_profile_arguments(model_provider_profile, agent_backend))

                # Add session display name
                if agent_cmd == "claude":
                    base_cmd.extend(["--name", session.name])

                # Add model flag for alternative providers
                if model_provider_profile and model_provider_profile.get("model_name"):
                    base_cmd.extend(["--model", model_provider_profile["model_name"]])

                # Add resume flag with session ID
                base_cmd.extend(["--resume", active_conv.ai_agent_session_id])
                cmd = base_cmd

                # Add all skills directories to allowed paths (auto-approve skill file reads)
                # Skills can be in 3 locations: user-level, workspace-level, project-level
                skills_dirs = []

                # 1. User-level skills: ~/.claude/skills/ (or $CLAUDE_CONFIG_DIR/skills/)
                user_skills = get_claude_config_dir() / "skills"
                if user_skills.exists():
                    skills_dirs.append(str(user_skills))

                # 2. Workspace-level skills: <workspace>/.claude/skills/
                # AAP-XXXXX: Use selected workspace instead of default workspace
                workspace_for_skills = None
                if selected_workspace_name and config and config.repos:
                    workspace_for_skills = get_workspace_path(config, selected_workspace_name)
                elif config and config.repos:
                    workspace_for_skills = config.repos.get_default_workspace_path()

                if workspace_for_skills:
                    from devflow.utils.claude_commands import get_workspace_skills_dir
                    workspace_skills = get_workspace_skills_dir(workspace_for_skills)
                    if workspace_skills.exists():
                        skills_dirs.append(str(workspace_skills))

                # 3. Project-level skills: <project>/.claude/skills/
                # For multi-project sessions, check all projects for skills
                if active_conv:
                    if active_conv.is_multi_project and active_conv.projects:
                        # Multi-project: check each project for skills
                        for proj_info in active_conv.projects.values():
                            project_skills = Path(proj_info.project_path) / ".claude" / "skills"
                            if project_skills.exists():
                                skills_dirs.append(str(project_skills))
                    elif active_conv.project_path:
                        # Single project: check main project path
                        project_skills = Path(active_conv.project_path) / ".claude" / "skills"
                        if project_skills.exists():
                            skills_dirs.append(str(project_skills))

                # Add all discovered skills directories
                for skills_dir in skills_dirs:
                    cmd.extend(["--add-dir", skills_dir])

                # Add DEVAIFLOW_HOME to allowed paths if hierarchical context files exist
                # This allows Claude Code to read ENTERPRISE.md, ORGANIZATION.md, TEAM.md, USER.md
                from devflow.utils.paths import get_cs_config_home
                cs_config = get_cs_config_home()
                if cs_config.exists():
                    hierarchical_files = load_hierarchical_context_files(config)
                    if hierarchical_files:
                        cmd.extend(["--add-dir", str(cs_config)])
            elif agent_backend in ("opencode", "opencode-ai", "kilo", "codex", "pi", "pi-coding-agent"):
                # Self-identifying agents support session resume.
                from devflow.agent.factory import (
                    get_agent_metadata,
                    snapshot_agent_sessions,
                )
                if active_conv and active_conv.is_multi_project:
                    oc_project_path = active_conv.workspace_path or workspace_path
                else:
                    oc_project_path = active_conv.project_path if active_conv else None

                # Track whether we need to capture a new session ID
                _resume_needs_capture = False
                _resume_sessions_before = set()

                if oc_project_path and active_conv:
                    sid = active_conv.ai_agent_session_id
                    if sid and sid != "pending-capture" and not sid.startswith("pending"):
                        launch_phase = "resume"
                        resume_kwargs: Dict[str, Any] = {
                            "session_id": sid,
                            "project_path": oc_project_path,
                            "env": env,
                            "model_provider_profile": model_provider_profile,
                        }
                        if (active_conv.temp_directory or active_conv.worktree_path) and agent_backend in (
                            "opencode",
                            "opencode-ai",
                            "kilo",
                        ):
                            resume_kwargs["isolated_workspace"] = True
                        if get_agent_metadata(agent_backend).get(
                            "features", {}
                        ).get("session_title", False):
                            resume_kwargs["display_name"] = session.name
                        process = getattr(agent_client, "resume_session")(
                            **resume_kwargs
                        )
                    else:
                        # Fallback: launch new session and capture ID
                        launch_phase = "launch"
                        _resume_sessions_before = snapshot_agent_sessions(
                            agent_client,
                            agent_backend,
                            oc_project_path,
                            isolated_workspace=bool(managed_path),
                        )
                        _resume_needs_capture = True
                        launch_kwargs: Dict[str, Any] = {
                            "env": env,
                            "model_provider_profile": model_provider_profile,
                        }
                        if (active_conv.temp_directory or active_conv.worktree_path) and agent_backend in (
                            "opencode",
                            "opencode-ai",
                            "kilo",
                        ):
                            launch_kwargs["isolated_workspace"] = True
                        if agent_backend in ("opencode", "opencode-ai", "kilo"):
                            launch_kwargs["on_session_id"] = persist_native_session_id
                        if get_agent_metadata(agent_backend).get(
                            "features", {}
                        ).get("session_title", False):
                            launch_kwargs["display_name"] = session.name
                        process = getattr(agent_client, "launch_session")(
                            oc_project_path, **launch_kwargs
                        )
                    cmd = None
            else:
                # For other agent backends (GitHub Copilot, Cursor, Windsurf),
                # launch a new session since they don't support resume
                # Determine project path
                if active_conv and active_conv.is_multi_project:
                    project_path = active_conv.workspace_path or workspace_path
                else:
                    project_path = active_conv.project_path if active_conv else None

                # Launch new session
                if project_path:
                    launch_phase = "launch"
                    process = getattr(agent_client, "launch_session")(
                        project_path,
                        env=env,
                        model_provider_profile=model_provider_profile,
                    )
                    # Note: We don't wait here, we'll handle it in the try block below
                    cmd = None  # Signal that we've already launched

            # Set terminal window/tab title before launching Claude Code
            if not output_json:
                _set_terminal_title(session)

            # Determine working directory for Claude Code
            # For multi-project sessions, use workspace_path
            # Fallback to workspace_path from config if active_conv.workspace_path is not set
            if active_conv and active_conv.is_multi_project:
                launch_dir = active_conv.workspace_path or workspace_path
            elif active_conv:
                launch_dir = active_conv.project_path
            else:
                launch_dir = None

            resume_launch_failed = False
            try:
                if cmd and launch_dir:
                    result = subprocess.run(
                        cmd,
                        cwd=launch_dir,
                        env=env,
                    )
                    agent_client.cleanup_after_exit(headless)
                    if isinstance(getattr(result, "returncode", None), int) and result.returncode != 0:
                        raise AgentLaunchError(
                            failure_from_process(
                                result,
                                backend=agent_backend,
                                display_name=_display_agent_name,
                                phase=launch_phase,
                                executable=_agent_executable,
                                env=env,
                                profile=model_provider_profile,
                            )
                        )
                elif not cmd and 'process' in locals():
                    if (
                        _resume_needs_capture
                        and isinstance(agent_client, KiloAgent)
                        and not headless
                        and oc_project_path
                        and active_conv
                    ):
                        from devflow.agent.factory import (
                            capture_agent_session_id as _cap_early,
                        )

                        early_previous_id = active_conv.ai_agent_session_id
                        early_captured = _cap_early(
                            agent_client,
                            agent_backend,
                            oc_project_path,
                            active_conv,
                            _resume_sessions_before,
                            quiet=True,
                            isolated_workspace=bool(managed_path),
                        )
                        early_native_id = active_conv.ai_agent_session_id
                        if (
                            early_captured
                            and isinstance(early_native_id, str)
                            and early_native_id != early_previous_id
                        ):
                            persist_native_session_id(early_native_id)
                            sync_kilo_session_title(
                                agent_client,
                                early_native_id,
                                session.name,
                                oc_project_path,
                                env,
                                managed_path,
                            )
                    agent_client.wait_for_exit(process, headless)
                    if isinstance(getattr(process, "returncode", None), int) and process.returncode != 0:
                        raise AgentLaunchError(
                            failure_from_process(
                                process,
                                backend=agent_backend,
                                display_name=_display_agent_name,
                                phase=launch_phase,
                                executable=_agent_executable,
                                env=env,
                                profile=model_provider_profile,
                            )
                        )
            except Exception:
                resume_launch_failed = True
                raise
            finally:
                clone_locks.close()
                # The fallback launch creates a new self-identifying agent
                # session.  Capture it before the cleanup guard, because a
                # signal may have already caused the command to exit.
                if _resume_needs_capture:
                    from devflow.agent.factory import capture_agent_session_id as _cap_resume
                    if oc_project_path and active_conv:
                        previous_native_id = active_conv.ai_agent_session_id
                        captured = _cap_resume(
                            agent_client,
                            agent_backend,
                            oc_project_path,
                            active_conv,
                            _resume_sessions_before,
                            quiet=resume_launch_failed,
                            isolated_workspace=bool(managed_path),
                        )
                        captured_native_id = active_conv.ai_agent_session_id
                        if (
                            captured
                            and isinstance(agent_client, KiloAgent)
                            and isinstance(captured_native_id, str)
                            and captured_native_id != previous_native_id
                            and get_agent_metadata(agent_backend).get("features", {}).get(
                                "session_title", False
                            )
                        ):
                            sync_kilo_session_title(
                                agent_client,
                                captured_native_id,
                                session.name,
                                oc_project_path,
                                env,
                                managed_path,
                            )

                session_manager.index = session_manager.config_loader.load_sessions()
                current_session = None
                if _resume_needs_capture:
                    current_session = sync_captured_agent_session(
                        session_manager,
                        session,
                        session.name,
                        agent_backend,
                    )
                if current_session is None:
                    current_session = session_manager.get_session(session.name) or session

                if not is_cleanup_done() and not resume_launch_failed:
                    console.print(f"\n[green]✓[/green] {_display_agent_name} session completed")

                    # Persist paused status and close the work interval
                    # together so exit tracking cannot be left half-written.
                    current_session = (
                        session_manager.end_work_session(
                            current_session.name, status="paused"
                        )
                        or current_session
                    )

                    console.print(f"[dim]Resume anytime with: daf open {current_session.name}[/dim]")

                    # Save conversation file to stable location before cleaning up temp directory
                    if current_session.active_conversation and (
                        current_session.active_conversation.temp_directory
                        or current_session.active_conversation.worktree_path
                    ):
                        managed_path = (
                            current_session.active_conversation.worktree_path
                            or current_session.active_conversation.temp_directory
                        )
                        if managed_path:
                            _copy_conversation_from_temp(current_session, managed_path, config)

                    # Offer explicit completion while the clone remains available.
                    _prompt_for_complete_on_exit(current_session, config)

                    # Keep temporary directories while the session is paused.
                    # Explicit `daf complete` or `daf delete` owns cleanup so a
                    # restart can resume from the same agent project path.

    except Exception as e:
        if isinstance(e, AgentLaunchError):
            failure = e.failure
        else:
            failure = failure_from_exception(
                e,
                backend=effective_agent_backend,
                display_name=_display_agent_name,
                phase=launch_phase,
                executable=_agent_executable,
                env=env,
                profile=model_provider_profile,
            )

        _log_error(failure.log_message())
        if output_json:
            emit_json(success=False, error=failure.as_error())
        else:
            console.print(f"\n[red]✗[/red] {failure.display_message}")

        # Update session status to paused on error
        session_manager.index = session_manager.config_loader.load_sessions()
        current_session = session_manager.get_session(session.name)
        if current_session:
            session_manager.end_work_session(current_session.name, status="paused")

        # Auto-pause: End work session even if agent launch failed
        try:
            session_manager.end_work_session(identifier, status="paused")
        except Exception:
            # Silently ignore if work session wasn't started
            pass

        if (
            active_conv
            and active_conv.ai_agent_session_id
            and active_conv.project_path
            and not (
                effective_agent_backend in ("opencode", "opencode-ai", "kilo")
                and is_pending_capture(active_conv.ai_agent_session_id)
            )
        ):
            # Show agent-specific manual resume instructions
            resume_cmd = agent_client.get_manual_resume_command(active_conv.ai_agent_session_id, active_conv.project_path)
            console.print(f"\n[yellow]You can manually resume with:[/yellow]")
            console.print(f"  cd {active_conv.project_path}")
            console.print(f"  {resume_cmd}")
    finally:
        clone_locks.close()
        managed_path = (
            active_conv.worktree_path or active_conv.temp_directory
            if active_conv
            else None
        )
        if managed_path:
            from devflow.utils.clone_cache import CloneCache

            try:
                CloneCache(config).use(Path(managed_path))
            except (OSError, TemporaryDirectoryInUseError):
                console.print("[yellow]⚠[/yellow] Could not refresh clone cache activity")


def _check_and_warn_feature_orchestration(session, session_manager) -> bool:
    """Check if session is part of a feature and warn user.

    Args:
        session: Session object
        session_manager: SessionManager instance

    Returns:
        True to continue opening, False to cancel
    """
    from devflow.orchestration.feature import FeatureManager
    from rich.prompt import Confirm

    try:
        manager = FeatureManager()
        context = manager.get_session_context(session.name)

        if not context:
            # Not part of a feature - continue normally
            return True

        # Session is part of a feature - show warning
        feature_name = context['feature_name']
        is_current = context['is_current']
        is_completed = context['is_completed']
        current_pos = context['current_index'] + 1
        total = context['total_sessions']

        console.print(f"\n[yellow]⚠️  Warning: Feature Orchestration Detected[/yellow]")
        console.print(f"[bold]Feature:[/bold] {feature_name}")
        console.print(f"[bold]Session:[/bold] {session.name} (Session {current_pos} of {total})")

        if is_current:
            console.print(f"[bold]Status:[/bold] [green]Current session in workflow[/green]")
            console.print(f"\n[yellow]Recommendation:[/yellow] Use [cyan]daf -e feature resume {feature_name}[/cyan] instead")
            console.print(f"[dim]This ensures proper workflow continuation and verification.[/dim]")
        elif is_completed:
            console.print(f"[bold]Status:[/bold] [green]✓ Already completed[/green]")
            console.print(f"\n[yellow]Info:[/yellow] This session was already completed in the feature workflow.")
            console.print(f"[dim]Opening it manually is fine for fixes or additional work.[/dim]")
        else:
            console.print(f"[bold]Status:[/bold] [yellow]○ Pending (not current)[/yellow]")
            console.print(f"\n[yellow]Warning:[/yellow] Opening this session may break execution order!")
            console.print(f"[dim]Feature orchestration requires sequential execution.[/dim]")
            console.print(f"\n[yellow]Recommendation:[/yellow] Use [cyan]daf -e feature run {feature_name}[/cyan] instead")

        console.print(f"\n[bold]Reasons to continue anyway:[/bold]")
        console.print(f"  • Making fixes to already-completed work")
        console.print(f"  • Investigating code in this session")
        console.print(f"  • You know what you're doing")

        # Ask for confirmation
        if not Confirm.ask("\nContinue opening this session manually?", default=False):
            console.print("[yellow]Cancelled[/yellow]")
            console.print(f"[dim]Use [cyan]daf -e feature resume {feature_name}[/cyan] to follow the workflow[/dim]")
            return False

        console.print("[dim]Continuing with manual open...[/dim]\n")
        return True

    except Exception:
        # If feature lookup fails, just continue normally
        return True


def _display_feature_context(session) -> None:
    """Display feature orchestration context if session is part of a feature.

    Args:
        session: Session object
    """
    from devflow.orchestration.feature import FeatureManager

    try:
        manager = FeatureManager()
        context = manager.get_session_context(session.name)

        if context:
            # Display feature context
            console.print(f"\n[bold cyan]🎯 Feature Orchestration:[/bold cyan]")
            console.print(f"   Feature: {context['feature_name']}")

            # Progress indicator
            current_pos = context['current_index'] + 1
            total = context['total_sessions']
            progress_pct = int((current_pos / total) * 100)
            console.print(f"   Progress: Session {current_pos} of {total} ({progress_pct}%)")

            # Status indicator
            if context['is_current']:
                console.print(f"   Status: [green]⧗ Current session[/green]")
            elif context['is_completed']:
                console.print(f"   Status: [green]✓ Completed[/green]")
            else:
                console.print(f"   Status: [yellow]○ Pending[/yellow]")

            # Next session
            if context['next_session']:
                console.print(f"   Next: {context['next_session']}")

            # Feature status
            status_emoji = {
                'created': '○',
                'running': '⧗',
                'paused': '⏸',
                'complete': '✓',
                'failed': '✗',
            }.get(context['feature_status'], '?')
            console.print(f"   Feature Status: {status_emoji} {context['feature_status']}")
    except Exception:
        # Silently skip if feature lookup fails
        pass


def _display_session_summary(session) -> None:
    """Display session summary from conversation parsing.

    Args:
        session: Session object
    """
    try:
        summary = generate_session_summary(session)

        # Only display if we have some summary data
        if (summary.files_created or summary.files_modified or
            summary.commands_run or summary.last_assistant_message):

            console.print("\n[bold]━━━ Session Summary ━━━[/bold]\n")

            # Files modified
            total_files = len(summary.files_created) + len(summary.files_modified)
            if total_files > 0:
                console.print(f"[bold]Files Modified ({total_files}):[/bold]")
                for file in summary.files_created[:5]:  # Limit to 5
                    console.print(f"  ✏️  {file} [dim](created)[/dim]")
                for file in summary.files_modified[:5]:  # Limit to 5
                    console.print(f"  ✏️  {file} [dim](edited)[/dim]")
                if total_files > 10:
                    console.print(f"  [dim]... and {total_files - 10} more[/dim]")
                console.print()

            # Commands run
            if summary.commands_run:
                console.print(f"[bold]Commands Run ({len(summary.commands_run)}):[/bold]")
                for cmd in summary.commands_run[:5]:  # Limit to 5
                    # Truncate long commands
                    command_text = cmd.command
                    if len(command_text) > 60:
                        command_text = command_text[:57] + "..."
                    console.print(f"  $ {command_text}")
                if len(summary.commands_run) > 5:
                    console.print(f"  [dim]... and {len(summary.commands_run) - 5} more[/dim]")
                console.print()

            # Last activity
            if summary.last_assistant_message:
                # Truncate to reasonable length
                message = summary.last_assistant_message
                if len(message) > 300:
                    message = message[:297] + "..."

                console.print("[bold]Last Activity:[/bold]")
                console.print(f"  \"{message}\"")
                console.print()

            console.print("[bold]━━━━━━━━━━━━━━━━━━━━[/bold]")

    except Exception as e:
        # If summary generation fails, don't block the open command
        # Just silently skip the summary
        pass


def _sync_branch_for_import(project_path: str, branch_name: str, remote_url: Optional[str] = None) -> bool:
    """Sync branch after import for team handoff (with fork support).

    Fetches branch from remote if missing, or merges if behind.
    Supports cross-fork collaboration by handling remote URLs.

    Args:
        project_path: Project directory path
        branch_name: Branch name to sync
        remote_url: Optional git remote URL where branch was pushed (for fork support)

    Returns:
        True if branch was synced successfully, False otherwise
    """
    from rich.prompt import Prompt

    path = Path(project_path)

    # Check if this is a git repository
    if not GitUtils.is_git_repository(path):
        return True  # Not a git repo, nothing to sync

    console.print(f"\n[cyan]Syncing branch for imported session...[/cyan]")

    # Handle fork support: add remote if needed
    # Convention: 'origin' is your primary remote (your fork or main repo)
    remote_name = "origin"

    # Check if 'origin' remote exists, prompt if not
    local_origin_url = GitUtils.get_remote_url(path, "origin")
    if not local_origin_url:
        # No 'origin' remote found - ask user which remote to use
        remotes = GitUtils.get_remote_names(path)
        if remotes:
            console.print("\n[yellow]No 'origin' remote found[/yellow]")
            console.print("[dim]Available remotes:[/dim]")
            for remote in remotes:
                url = GitUtils.get_remote_url(path, remote)
                console.print(f"  - {remote}: {url}")
            console.print("\n[cyan]Which remote should be used as your primary remote?[/cyan]")
            console.print("[dim]Common convention: 'origin' points to your fork or main repository[/dim]")
            remote_name = Prompt.ask("Primary remote name", choices=remotes, default=remotes[0])
            local_origin_url = GitUtils.get_remote_url(path, remote_name)
        else:
            console.print("[yellow]⚠[/yellow] No git remotes configured")
            remote_name = "origin"  # Use default, will likely fail but handled below

    if remote_url and local_origin_url:
        # Check if this remote URL is different from our primary remote
        if GitUtils._normalize_git_url(local_origin_url) != GitUtils._normalize_git_url(remote_url):
            # Different fork - check if we already have this remote
            existing_remote = GitUtils.get_remote_name_for_url(path, remote_url)
            if existing_remote:
                console.print(f"[dim]Using existing remote '{existing_remote}' for fork: {remote_url}[/dim]")
                remote_name = existing_remote
            else:
                # Need to add a new remote for this fork
                # Extract username/org from URL for remote name
                import re
                match = re.search(r'[:/]([^/]+)/[^/]+(?:\.git)?$', remote_url)
                suggested_remote_name = match.group(1) if match else "teammate"

                console.print(f"\n[yellow]⚠[/yellow] This branch is from a different fork: {remote_url}")
                console.print(f"[dim]Your origin: {local_origin_url}[/dim]")

                if Confirm.ask(f"Add remote '{suggested_remote_name}' for this fork?", default=True):
                    remote_name = Prompt.ask("Remote name", default=suggested_remote_name)
                    if GitUtils.add_remote(path, remote_name, remote_url):
                        console.print(f"[green]✓[/green] Added remote '{remote_name}': {remote_url}")
                    else:
                        console.print(f"[red]✗[/red] Failed to add remote")
                        console.print(f"[yellow]Falling back to 'origin' - branch may not exist there[/yellow]")
                        remote_name = "origin"
                else:
                    console.print(f"[yellow]Skipping remote add - will try to fetch from 'origin'[/yellow]")
                    remote_name = "origin"

    # Fetch latest from remote
    console.print(f"[dim]Fetching latest from {remote_name}...[/dim]")
    result = subprocess.run(
        ["git", "fetch", remote_name],
        cwd=path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        console.print(f"[yellow]⚠[/yellow] Could not fetch from {remote_name}")
        console.print(f"[yellow]Continuing anyway - branch may be out of sync[/yellow]")
        return True

    # Check if branch exists locally
    branch_exists_locally = GitUtils.branch_exists(path, branch_name)

    # Check if branch exists on remote (use the correct remote name)
    try:
        ls_remote_result = subprocess.run(
            ["git", "ls-remote", "--heads", remote_name, branch_name],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        console.print(
            f"[yellow]⚠ Could not check remote state for branch '{branch_name}': "
            "the remote query timed out.[/yellow]"
        )
        if branch_exists_locally:
            console.print(
                "[yellow]Continuing with the local branch; remote synchronization was skipped.[/yellow]"
            )
            return True

        console.print(
            f"[yellow]Remote state for branch '{branch_name}' is unknown; "
            "it will not be treated as missing.[/yellow]"
        )
        return False

    branch_exists_remotely = ls_remote_result.returncode == 0 and bool(ls_remote_result.stdout.strip())

    if not branch_exists_locally and not branch_exists_remotely:
        # Branch doesn't exist anywhere - this is unexpected but not critical
        console.print(f"[yellow]⚠[/yellow] Branch '{branch_name}' does not exist locally or on {remote_name}")
        console.print(f"[dim]This can happen if the branch was deleted or the export was from a different repo[/dim]")
        return True

    if not branch_exists_locally and branch_exists_remotely:
        # Branch only exists on remote - fetch and checkout
        console.print(f"[yellow]Branch '{branch_name}' does not exist locally[/yellow]")
        if Confirm.ask(f"Fetch branch '{branch_name}' from {remote_name}?", default=True):
            console.print(f"[dim]Fetching {branch_name} from {remote_name}...[/dim]")
            # Use custom fetch+checkout since we need to specify remote name
            fetch_result = subprocess.run(
                ["git", "fetch", remote_name, branch_name],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if fetch_result.returncode == 0:
                checkout_result = subprocess.run(
                    ["git", "checkout", "-b", branch_name, f"{remote_name}/{branch_name}"],
                    cwd=path,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if checkout_result.returncode == 0:
                    console.print(f"[green]✓[/green] Fetched and checked out branch: {branch_name}")
                    return True

            console.print(f"[red]✗[/red] Failed to fetch branch from {remote_name}")
            console.print(f"[yellow]You'll need to create the branch manually[/yellow]")
            return False
        else:
            console.print(f"[dim]Skipping branch fetch - you'll need to create it manually[/dim]")
            return False

    # Branch exists locally - check if it's behind remote
    if branch_exists_remotely:
        # Use git rev-list to count commits behind
        result = subprocess.run(
            [
                "git",
                "rev-list",
                "--count",
                f"refs/heads/{branch_name}..refs/remotes/{remote_name}/{branch_name}",
            ],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        commits_behind = 0
        if result.returncode == 0:
            count_str = result.stdout.strip()
            commits_behind = int(count_str) if count_str.isdigit() else 0

        if commits_behind > 0:
            console.print(f"\n[yellow]⚠[/yellow] Local branch '{branch_name}' is {commits_behind} commits behind {remote_name}")
            if Confirm.ask(f"Merge {remote_name} changes into local branch?", default=True):
                # Checkout the branch first
                current_branch = GitUtils.get_current_branch(path)
                if current_branch != branch_name:
                    success, error_msg = GitUtils.checkout_branch(path, branch_name)
                    if not success:
                        console.print(f"[red]✗[/red] Failed to checkout branch")
                        if error_msg:
                            console.print(f"\n[red]Checkout error:[/red]")
                            console.print(f"{error_msg}")
                        return False

                # Merge remote changes
                console.print(f"[dim]Merging {remote_name}/{branch_name} into {branch_name}...[/dim]")
                success, error_msg = GitUtils.merge_branch(path, f"{remote_name}/{branch_name}")
                if success:
                    console.print(f"[green]✓[/green] Successfully merged remote changes")
                    return True
                else:
                    console.print(f"[red]✗[/red] Merge conflicts detected")
                    if error_msg:
                        console.print(f"\n[red]Merge error:[/red]")
                        console.print(f"{error_msg}")
                    console.print(f"[yellow]Please resolve conflicts manually:[/yellow]")
                    console.print(f"  1. Resolve conflicts in your editor")
                    console.print(f"  2. Run: git add <resolved-files>")
                    console.print(f"  3. Run: git commit")
                    console.print(f"\n[dim]Continuing with session open - conflicts need to be resolved[/dim]")
                    return False
            else:
                console.print(f"[dim]Skipping merge - branch may be out of sync[/dim]")
        else:
            console.print(f"[dim]Branch '{branch_name}' is up-to-date with {remote_name}[/dim]")

    return True


def _handle_branch_checkout(project_path: str, branch_name: str, config: Optional[Any] = None, base_branch: Optional[str] = None) -> bool:
    """Handle git branch checkout.

    Args:
        project_path: Project directory path
        branch_name: Branch name to checkout
        config: Configuration object (optional)
        base_branch: Base branch to create from if branch doesn't exist (optional, defaults to repository default)

    Returns:
        True if on correct branch after checkout, False otherwise
    """
    path = Path(project_path)

    # Check if this is a git repository
    if not GitUtils.is_git_repository(path):
        console.print(f"[yellow]Warning: Not a git repository, cannot checkout branch {branch_name}[/yellow]")
        return False

    # Get current branch
    current_branch = GitUtils.get_current_branch(path)
    if current_branch == branch_name:
        console.print(f"[dim]Already on branch: {branch_name}[/dim]")
        return True

    # Check if branch exists
    if not GitUtils.branch_exists(path, branch_name):
        console.print(f"[yellow]Branch '{branch_name}' does not exist[/yellow]")
        if Confirm.ask("Create it now?", default=True):
            # Get base branch to create from (use provided base_branch or default)
            source_branch = base_branch
            if not source_branch:
                source_branch = GitUtils.get_default_branch(path)
                if not source_branch:
                    source_branch = "main"

            if base_branch:
                console.print(f"[dim]Creating from base branch: {source_branch}[/dim]")

            # Ensure we're on the source branch and it's up-to-date
            current = GitUtils.get_current_branch(path)
            if current != source_branch:
                console.print(f"[cyan]Checking out {source_branch}...[/cyan]")
                checkout_success, _ = GitUtils.checkout_branch(path, source_branch)
                if not checkout_success:
                    console.print(f"[yellow]⚠[/yellow] Could not checkout {source_branch}, creating from current branch")

            # Pull latest changes before creating branch
            console.print(f"[cyan]Pulling latest changes from {source_branch}...[/cyan]")
            pull_success, pull_error = GitUtils.pull_current_branch(path)
            if not pull_success:
                console.print(f"[yellow]⚠[/yellow] Could not pull latest changes: {pull_error}")
                console.print(f"[yellow]Branch may be created from outdated commit[/yellow]")
                if not Confirm.ask("Continue anyway?", default=False):
                    return False

            # Create the branch
            success, error_msg = GitUtils.create_branch(path, branch_name)
            if success:
                console.print(f"[green]✓[/green] Created and switched to branch: {branch_name}")
                return True
            else:
                console.print(f"[red]✗[/red] Failed to create branch")
                if error_msg:
                    console.print(f"\n[red]Create branch error:[/red]")
                    console.print(f"{error_msg}")
                return False
        return False

    # Branch exists, ask to switch (or use configured default)
    should_checkout = True
    if config and config.prompts and config.prompts.auto_checkout_branch is not None:
        should_checkout = config.prompts.auto_checkout_branch
        if should_checkout:
            console.print(f"[dim]Automatically checking out branch (configured in prompts)[/dim]")
    else:
        should_checkout = Confirm.ask(f"Switch to branch '{branch_name}'?", default=True)

    if should_checkout:
        success, error_msg = GitUtils.checkout_branch(path, branch_name)
        if success:
            console.print(f"[green]✓[/green] Switched to branch: {branch_name}")
            return True
        else:
            console.print(f"[red]✗[/red] Failed to switch branch")
            if error_msg:
                console.print(f"\n[red]Checkout error:[/red]")
                console.print(f"{error_msg}")
            return False
    else:
        # User declined to checkout
        return False


def _checkout_and_sync_session_branch(
    project_path: str,
    branch_name: str,
    config: Any | None = None,
    base_branch: str | None = None,
    remote_url: str | None = None,
) -> bool:
    """Restore the session branch before syncing it with its remote.

    A locally available session branch is checked out first so any remote-sync
    prompt and comparison apply to the session branch, not the branch that
    happened to be checked out when ``daf open`` started. If the session branch
    is missing locally, sync first so imported branches can still be fetched
    from their remote before the normal checkout/create flow.

    Returns:
        True if the session branch is checked out, False otherwise.
    """
    path = Path(project_path)
    branch_exists_locally = GitUtils.branch_exists(path, branch_name)

    if not branch_exists_locally:
        # Preserve imported-session recovery: fetch a remote-only branch before
        # asking whether to create a new local branch.
        if not _sync_branch_for_import(project_path, branch_name, remote_url):
            return False

    checkout_successful = _handle_branch_checkout(
        project_path,
        branch_name,
        config,
        base_branch=base_branch,
    )
    if not checkout_successful:
        return False

    if branch_exists_locally:
        # Check for remote changes only after the session branch is active.
        _sync_branch_for_import(project_path, branch_name, remote_url)

    return True


def _detect_working_directory_from_path(path: Path, config_loader) -> Optional[str]:
    """Detect the working directory name from a given path.

    This function handles both absolute paths and repository names from workspace.
    It resolves the path and determines the repository name.

    Args:
        path: Path to resolve (can be absolute path or repo name)
        config_loader: ConfigLoader instance

    Returns:
        Repository name (directory name) if detected, None otherwise
    """
    # Convert string to Path if needed
    if isinstance(path, str):
        path = Path(path)

    # Case 1: Absolute path provided
    if path.is_absolute():
        # Check if it's a git repository
        if not GitUtils.is_git_repository(path):
            console.print(f"[yellow]⚠[/yellow] Path is not a git repository: {path}")
            return None

        # Get configuration to check if we're in the workspace
        try:
            config = config_loader.load_config()
        except Exception:
            # If config loading fails, use directory name
            return path.name

        if config and config.repos:
            workspace_path = config.repos.get_default_workspace_path()

            if not workspace_path:

                console.print("[yellow]⚠[/yellow] No default workspace configured")

                return None

            workspace = Path(workspace_path).expanduser().absolute()

            # Check if path is within the workspace
            try:
                relative = path.relative_to(workspace)
                # Get the first component of the relative path (the repository name)
                repo_name = relative.parts[0] if relative.parts else path.name
                return repo_name
            except ValueError:
                # Path is not within workspace, use directory name
                return path.name
        else:
            # No workspace configured - use directory name
            return path.name

    # Case 2: Relative path or repository name
    else:
        # Try to interpret as repository name within workspace
        try:
            config = config_loader.load_config()
            if config and config.repos:
                workspace_path = config.repos.get_default_workspace_path()

                if not workspace_path:

                    console.print("[yellow]⚠[/yellow] No default workspace configured")

                    return None

                workspace = Path(workspace_path).expanduser()
                repo_path = workspace / str(path)

                # Check if this repository exists in workspace
                if repo_path.exists() and repo_path.is_dir():
                    # Use the repository name
                    return str(path)
                else:
                    # Try current directory + relative path
                    resolved_path = (Path.cwd() / path).resolve()
                    if resolved_path.exists() and GitUtils.is_git_repository(resolved_path):
                        return resolved_path.name

            # Fallback: try as relative to current directory
            resolved_path = (Path.cwd() / path).resolve()
            if resolved_path.exists() and GitUtils.is_git_repository(resolved_path):
                return resolved_path.name

        except Exception as e:
            console.print(f"[yellow]⚠[/yellow] Error resolving path: {e}")

        return None


def _find_most_specific_workspace(
    current_dir: Path, workspaces: list[WorkspaceDefinition]
) -> Optional[tuple[WorkspaceDefinition, Path]]:
    """Find the deepest configured workspace containing the current directory."""
    current_dir = current_dir.expanduser().absolute()
    best_match: Optional[tuple[Path, WorkspaceDefinition, Path]] = None

    for workspace_def in workspaces:
        workspace = Path(workspace_def.path).expanduser().absolute()
        try:
            relative = current_dir.relative_to(workspace)
        except ValueError:
            continue

        if best_match is None or len(workspace.parts) > len(best_match[0].parts):
            best_match = (workspace, workspace_def, relative)

    if best_match is None:
        return None

    return best_match[1], best_match[2]


def _detect_working_directory_from_cwd(current_dir: Path, config_loader) -> Optional[str]:
    """Detect the working directory name from current working directory.

    This function checks if the current directory is:
    1. A git repository (indicating it's a project directory)
    2. Located within the configured workspace

    Args:
        current_dir: Current working directory path
        config_loader: ConfigLoader instance

    Returns:
        Repository name (directory name) if detected, None otherwise
    """
    # Check if current directory is a git repository
    if not GitUtils.is_git_repository(current_dir):
        # Silently return None - not a git repo, so can't auto-detect
        return None

    # Get configuration to check if we're in the workspace
    try:
        config = config_loader.load_config()
    except Exception:
        # If config loading fails, silently use directory name
        return current_dir.name

    if config and config.repos and config.repos.workspaces:
        workspace_match = _find_most_specific_workspace(current_dir, config.repos.workspaces)
        if workspace_match:
            workspace_def, relative = workspace_match
            # Get the first component of the relative path (the repository name)
            repo_name = relative.parts[0] if relative.parts else current_dir.name
            console.print(f"[dim]Detected repository in workspace '{workspace_def.name}': {repo_name}[/dim]")
            return repo_name

        # Not in any workspace, use directory name
        repo_name = current_dir.name
        console.print(f"[dim]Detected repository outside workspace: {repo_name}[/dim]")
        return repo_name
    else:
        # No workspace configured - use current directory name
        repo_name = current_dir.name
        console.print(f"[dim]Detected repository (no workspace configured): {repo_name}[/dim]")
        return repo_name


def _detect_workspace_from_cwd(current_dir: Path, config_loader) -> Optional[str]:
    """Detect which workspace contains the current working directory.

    This function checks if the current directory is within any configured workspace.

    Args:
        current_dir: Current working directory path
        config_loader: ConfigLoader instance

    Returns:
        Workspace name if detected, None otherwise
    """
    # Get configuration to check workspaces
    try:
        config = config_loader.load_config()
    except Exception:
        return None

    if not config or not config.repos or not config.repos.workspaces:
        return None

    workspace_match = _find_most_specific_workspace(current_dir, config.repos.workspaces)
    if workspace_match:
        return workspace_match[0].name

    # Not in any workspace
    return None


def _handle_workspace_mismatch(
    session,
    session_manager,
    selected_workspace_name: str,
    detected_workspace_name: str,
    all_workspaces: list,
    detected_workspace_path: Optional[str] = None,
    skip_prompt: bool = False
) -> bool:
    """Handle workspace mismatch confirmation when opening session from different context.

    This function prompts the user to confirm what to do when the detected workspace
    (from current directory) differs from the session's stored workspace.

    Shows ALL configured workspaces with session's previous workspace as default selection.

    Args:
        session: Session object
        session_manager: SessionManager instance
        selected_workspace_name: Workspace name selected for this session
        detected_workspace_name: Workspace name detected from current directory
        all_workspaces: List of all configured WorkspaceDefinition objects
        detected_workspace_path: Full path where detected workspace was found (for display)
        skip_prompt: If True (e.g., --json mode), default to session workspace without prompt

    Returns:
        True if should continue (user chose workspace or switched), False if user cancelled
    """
    from rich.prompt import IntPrompt

    # Non-interactive mode: default to session workspace without prompt
    if skip_prompt:
        return True

    # Display workspace mismatch warning with explanation
    console.print(f"\n[yellow]⚠ Workspace mismatch detected[/yellow]\n")
    console.print(f"[dim]Session was previously used in workspace:[/dim] [cyan]{selected_workspace_name}[/cyan]")

    # Show detected workspace with explanation
    if detected_workspace_path:
        console.print(f"[dim]Currently detected workspace:[/dim] [cyan]{detected_workspace_name}[/cyan] " +
                     f"[dim](based on current directory: {detected_workspace_path})[/dim]")
    else:
        console.print(f"[dim]Currently detected workspace:[/dim] [cyan]{detected_workspace_name}[/cyan] " +
                     f"[dim](based on current directory)[/dim]")
    console.print()

    # Build workspace options menu showing ALL configured workspaces
    console.print("[bold]Select workspace for this session:[/bold]")

    # Build choices list with session workspace first (as default), then detected, then others
    workspace_choices = []
    choice_to_workspace = {}
    choice_num = 1

    # Option 1: Session's previous workspace - marked as DEFAULT for reopens
    workspace_choices.append((choice_num, selected_workspace_name, "(session's previous workspace) [DEFAULT]", True))
    choice_to_workspace[choice_num] = selected_workspace_name
    choice_num += 1

    # Option 2: Detected workspace (from current directory) - if different from session workspace
    if detected_workspace_name != selected_workspace_name:
        workspace_choices.append((choice_num, detected_workspace_name, "(detected from current directory)", False))
        choice_to_workspace[choice_num] = detected_workspace_name
        choice_num += 1

    # Options 3+: All other configured workspaces
    for workspace in all_workspaces:
        if workspace.name not in [detected_workspace_name, selected_workspace_name]:
            workspace_choices.append((choice_num, workspace.name, "", False))
            choice_to_workspace[choice_num] = workspace.name
            choice_num += 1

    # Add Cancel option
    cancel_choice = choice_num

    # Display menu
    for num, name, label, is_default in workspace_choices:
        # Get full path for this workspace
        ws_obj = next((w for w in all_workspaces if w.name == name), None)
        ws_path = ws_obj.path if ws_obj else ""

        default_marker = " [DEFAULT]" if is_default else ""
        label_text = f" {label}" if label else ""
        console.print(f"  [cyan]{num}.[/cyan] {name}{label_text}{default_marker}")
        if ws_path:
            console.print(f"      [dim]{ws_path}[/dim]")

    console.print(f"  [cyan]{cancel_choice}.[/cyan] Cancel")
    console.print()

    # Get valid choice numbers as strings
    valid_choices = [str(i) for i in range(1, choice_num + 1)]

    try:
        choice = IntPrompt.ask("Enter choice", choices=valid_choices, default=1)
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled[/yellow]")
        return False

    if choice == cancel_choice:
        # User chose to cancel
        console.print("[yellow]Cancelled[/yellow] - session not opened")
        return False

    # User selected a workspace
    selected_name = choice_to_workspace[choice]

    # Update session if workspace changed
    if selected_name != session.workspace_name:
        console.print(f"[green]✓[/green] Switching to workspace: [cyan]{selected_name}[/cyan]")
        session.workspace_name = selected_name
        session_manager.update_session(session)
    else:
        console.print(f"[green]✓[/green] Using workspace: [cyan]{selected_name}[/cyan]")

    return True


def _handle_conversation_selection_without_detection(
    session,
    session_manager,
    config_loader,
) -> bool:
    """Handle conversation selection when no repository is detected.

    Shows existing conversations with option to create a new one.
    This is called when user runs 'daf open' from a non-project directory.

    Args:
        session: Session object
        session_manager: SessionManager instance
        config_loader: ConfigLoader instance

    Returns:
        True if conversation was selected/created successfully, False if user cancelled
    """
    from rich.prompt import IntPrompt

    console.print(f"\n[bold]Found {len(session.conversations)} conversation(s) for {session.name}:[/bold]\n")

    # Show existing conversations
    for i, (working_dir, conversation) in enumerate(session.conversations.items(), 1):
        # Get active session
        active = conversation.active_session

        # Get workspace for path display
        config = config_loader.load_config()
        workspace = config.repos.get_default_workspace_path() if config and config.repos else None
        project_path = active.get_project_path(workspace)

        # Format last active time
        from datetime import datetime
        time_diff = datetime.now() - active.last_active
        hours_ago = int(time_diff.total_seconds() // 3600)
        if hours_ago > 24:
            days_ago = hours_ago // 24
            last_active = f"{days_ago}d ago"
        elif hours_ago > 0:
            last_active = f"{hours_ago}h ago"
        else:
            minutes_ago = int((time_diff.total_seconds() % 3600) // 60)
            last_active = f"{minutes_ago}m ago" if minutes_ago > 0 else "just now"

        console.print(f"  {i}. {working_dir}")
        console.print(f"     Path: {project_path}")
        if active.branch:
            console.print(f"     Branch: {active.branch}")
        console.print(f"     Last active: {last_active}")
        console.print()

    # Add "Create new conversation" option
    new_option_number = len(session.conversations) + 1
    console.print(f"  {new_option_number}. → Create new conversation (in a different project)")
    console.print()

    # Build choices list
    choices = [str(i) for i in range(1, new_option_number + 1)]

    choice = IntPrompt.ask(
        "Which conversation?",
        choices=choices,
        default=1
    )

    # Rich returns the default value as-is when the user presses Enter. Keep
    # the comparison and list indexing below safe for older Rich versions or
    # test doubles that return the choice as a string.
    try:
        choice = int(choice)
    except (TypeError, ValueError):
        console.print("[red]Invalid selection[/red]")
        return False

    # Check if user selected "Create new conversation"
    if choice == new_option_number:
        # Prompt for directory selection and create new conversation
        return _create_conversation_from_workspace_selection(session, session_manager, config_loader)

    # User selected an existing conversation by number
    if 1 <= choice < new_option_number:
        # Get the Nth conversation
        selected_working_dir = list(session.conversations.keys())[choice - 1]
        console.print(f"[dim]Selected conversation: {selected_working_dir}[/dim]")
        session.working_directory = selected_working_dir
        session_manager.update_session(session)
        return True

    console.print(f"[red]Invalid selection[/red]")
    return False


def _handle_conversation_selection(
    session,
    detected_repo_name: str,
    current_dir: Path,
    session_manager,
    config_loader,
) -> bool:
    """Handle conversation selection when opening a session in a new repository.

    This prompts the user to either:
    1. Create a new conversation for the detected repository
    2. Select an existing conversation from the session

    Args:
        session: Session object
        detected_repo_name: Detected repository name from current directory
        current_dir: Current working directory path
        session_manager: SessionManager instance
        config_loader: ConfigLoader instance

    Returns:
        True if conversation was selected/created successfully, False if user cancelled
    """
    from rich.prompt import Prompt

    console.print(f"\n[yellow]⚠ No conversation found for repository: {detected_repo_name}[/yellow]")
    console.print(f"[dim]This session has {len(session.conversations)} existing conversation(s)[/dim]")

    # Show existing conversations
    console.print(f"\n[bold]Existing conversations:[/bold]")
    for i, (working_dir, conversation) in enumerate(session.conversations.items(), 1):
        console.print(f"  {i}. {working_dir}")
        # Access active_session fields
        active = conversation.active_session
        console.print(f"     Path: {active.project_path}")
        if active.branch:
            console.print(f"     Branch: {active.branch}")

    # In mock mode, auto-select the first conversation if there's only one
    from devflow.utils import is_mock_mode
    mock_mode = is_mock_mode()
    if mock_mode and len(session.conversations) == 1:
        console.print(f"\n[dim]Mock mode: Auto-selecting the existing conversation[/dim]")
        choice = "1"
    else:
        # Default to the most recently active conversation
        most_recent_idx = 1
        if len(session.conversations) > 1:
            most_recent_time = None
            for i, (_, conv) in enumerate(session.conversations.items(), 1):
                conv_time = conv.active_session.last_active
                if most_recent_time is None or conv_time > most_recent_time:
                    most_recent_time = conv_time
                    most_recent_idx = i
        default_selection = str(most_recent_idx)

        console.print(f"\n[bold]Options:[/bold]")
        console.print(f"  [cyan]n[/cyan] - Create new conversation for '{detected_repo_name}'")
        console.print(f"  [cyan]1-{len(session.conversations)}[/cyan] - Select existing conversation")
        console.print(f"  [cyan]c[/cyan] - Cancel")

        choice = Prompt.ask("Selection", default=default_selection)

    if choice.lower() == "c":
        console.print(f"\n[yellow]Cancelled[/yellow] - session not opened")
        return False

    if choice.lower() == "n":
        # Create new conversation for current repository
        return _create_conversation_for_current_directory(
            session, detected_repo_name, current_dir, session_manager, config_loader
        )

    # User selected an existing conversation by number
    try:
        selection_index = int(choice)
        if 1 <= selection_index <= len(session.conversations):
            # Get the Nth conversation
            selected_working_dir = list(session.conversations.keys())[selection_index - 1]
            console.print(f"[dim]Selected conversation: {selected_working_dir}[/dim]")
            session.working_directory = selected_working_dir
            session_manager.update_session(session)
            return True
        else:
            console.print(f"[red]Invalid selection. Please choose 1-{len(session.conversations)}[/red]")
            return False
    except ValueError:
        console.print(f"[red]Invalid selection. Please enter 'n', 'c', or a number[/red]")
        return False


def _create_conversation_from_workspace_selection(
    session,
    session_manager,
    config_loader,
) -> bool:
    """Create a new conversation by selecting a directory from workspace.

    Prompts user to select a project directory from workspace and creates
    a new conversation for that project.

    Args:
        session: Session object
        session_manager: SessionManager instance
        config_loader: ConfigLoader instance

    Returns:
        True if conversation was created successfully, False otherwise
    """
    from rich.prompt import IntPrompt, Prompt
    import uuid

    console.print(f"\n[bold]Create conversation in another directory:[/bold]\n")

    # Get workspace configuration
    config = config_loader.load_config()
    repo_options = []

    if config and config.repos:
        workspace_path = config.repos.get_default_workspace_path()

        if not workspace_path:

            console.print("[yellow]⚠[/yellow] No default workspace configured")

            return False

        workspace = Path(workspace_path).expanduser()

        if workspace.exists() and workspace.is_dir():
            # List all git repositories in workspace, excluding those already in conversations
            try:
                from devflow.git.utils import GitUtils
                directories = [d for d in workspace.iterdir() if d.is_dir() and not d.name.startswith('.')]
                # Filter to only include git repositories
                git_repos = [d.name for d in directories if GitUtils.is_git_repository(d)]
                existing_dirs = set(session.conversations.keys())

                # Filter out directories that already have conversations
                all_repos = sorted(git_repos)
                available_repos = [repo for repo in all_repos if repo not in existing_dirs]
                repo_options = available_repos

                if not available_repos:
                    console.print(f"[yellow]All projects in workspace already have conversations[/yellow]")
                    console.print(f"\n[bold]Existing conversations:[/bold]")
                    for existing_dir in sorted(existing_dirs):
                        console.print(f"  • {existing_dir}")
                    console.print(f"\n[dim]You can specify a different path using 'Other' option[/dim]")
                else:
                    console.print("[bold]Available projects (for new conversation):[/bold]")
                    option_number = 1
                    for repo_name in available_repos:
                        console.print(f"  {option_number}. {repo_name}")
                        option_number += 1

                    if existing_dirs:
                        console.print(f"\n[dim]Note: {len(existing_dirs)} project(s) already have conversations[/dim]")

                console.print(f"  {len(repo_options) + 1}. Other (specify path)")
                console.print()

            except Exception as e:
                console.print(f"[yellow]Warning: Could not scan workspace: {e}[/yellow]")
                return False
    else:
        console.print(f"[yellow]No workspace configured[/yellow]")
        console.print(f"[dim]Configure workspace with: daf config edit[/dim]")
        return False

    if not repo_options:
        console.print(f"[yellow]No directories found in workspace[/yellow]")
        return False

    # Prompt for selection
    choices = [str(i) for i in range(1, len(repo_options) + 2)]  # +2 for "Other" option
    choice = IntPrompt.ask("Which project?", choices=choices, default=1)

    # Handle "Other" option
    if choice == len(repo_options) + 1:
        path_input = Prompt.ask("Enter full path to project directory")
        if not path_input or not path_input.strip():
            console.print("[red]✗[/red] Project path cannot be empty")
            return False
        path_input = path_input.strip()
        project_path = Path(path_input).expanduser().absolute()
        repo_name = project_path.name
    else:
        # User selected from list
        repo_name = repo_options[choice - 1]
        project_path = workspace / repo_name

    # Verify path exists
    if not project_path.exists():
        console.print(f"[red]✗[/red] Path does not exist: {project_path}")
        return False

    console.print(f"\n[cyan]Creating conversation for: {repo_name}[/cyan]")

    # Check if conversation already exists for this directory
    if session.get_conversation(repo_name):
        console.print(f"\n[yellow]⚠[/yellow] Conversation already exists for '{repo_name}'")
        console.print(f"[dim]Switching to existing conversation instead[/dim]")
        session.working_directory = repo_name
        session_manager.update_session(session)
        return True

    # Generate a new session ID for this conversation (agent-aware)
    from devflow.agent.factory import generate_agent_session_id
    _backend = resolve_agent_backend(session=session)
    new_session_id = generate_agent_session_id(_backend)

    # Get workspace for portable paths
    workspace_path = config.repos.get_default_workspace_path() if config and config.repos else None

    # Create the conversation
    try:
        new_conv = session.add_conversation(
            working_dir=repo_name,
            ai_agent_session_id=new_session_id,
            project_path=str(project_path),
            branch="",  # Leave empty so branch creation logic can run
            workspace=workspace_path,
        )
        new_conv.agent_launch_started = False
    except ValueError as e:
        # This shouldn't happen due to check above, but handle gracefully
        console.print(f"[red]✗[/red] {e}")
        return False

    # Set this as the active conversation
    session.working_directory = repo_name

    # Save the session
    session_manager.update_session(session)

    _agent_name = get_agent_display_name(resolve_agent_backend(session=session, config=config))
    console.print(f"[green]✓[/green] Created conversation for {repo_name}")
    console.print(f"[dim]Project path: {project_path}[/dim]")
    console.print(f"[dim]{_agent_name} session ID: {new_session_id}[/dim]")

    return True


def _create_conversation_for_path(
    session, repo_name: str, path: Path, session_manager, config_loader
) -> bool:
    """Create a new conversation for the specified path.

    Args:
        session: Session object
        repo_name: Repository name (working directory name)
        path: Path to the project directory
        session_manager: SessionManager instance
        config_loader: ConfigLoader instance

    Returns:
        True if conversation was created successfully, False otherwise
    """
    import uuid

    console.print(f"[cyan]Creating new conversation for: {repo_name}[/cyan]")

    # Check if conversation already exists for this directory
    if session.get_conversation(repo_name):
        console.print(f"\n[yellow]⚠[/yellow] Conversation already exists for '{repo_name}'")
        console.print(f"[dim]Switching to existing conversation instead[/dim]")
        session.working_directory = repo_name
        session_manager.update_session(session)
        return True

    # Resolve the path to get the absolute project path
    project_path = path.resolve()

    # Verify path exists
    if not project_path.exists():
        console.print(f"[red]✗[/red] Path does not exist: {project_path}")
        return False

    # Generate a new session ID for this conversation (agent-aware)
    from devflow.agent.factory import generate_agent_session_id
    _backend = resolve_agent_backend(session=session)
    new_session_id = generate_agent_session_id(_backend)

    # Get workspace for portable paths
    config = config_loader.load_config()
    workspace = config.repos.get_default_workspace_path() if config and config.repos else None

    # Create the conversation
    try:
        new_conv = session.add_conversation(
            working_dir=repo_name,
            ai_agent_session_id=new_session_id,
            project_path=str(project_path),
            branch="",  # Leave empty so branch creation logic can run
            workspace=workspace,
        )
        new_conv.agent_launch_started = False
    except ValueError as e:
        # This shouldn't happen due to check above, but handle gracefully
        console.print(f"[red]✗[/red] {e}")
        return False

    # Set this as the active conversation
    session.working_directory = repo_name

    # Save the session
    session_manager.update_session(session)

    _agent_name = get_agent_display_name(resolve_agent_backend(session=session, config=config))
    console.print(f"[green]✓[/green] Created conversation for {repo_name}")
    console.print(f"[dim]Project path: {project_path}[/dim]")
    console.print(f"[dim]{_agent_name} session ID: {new_session_id}[/dim]")

    # Auto-create template if enabled
    from devflow.templates.manager import TemplateManager
    template_manager = TemplateManager()

    config = config_loader.load_config()
    if config and config.templates.auto_create:
        # Check if template already exists for this directory
        existing_template = template_manager.find_matching_template(project_path)

        if not existing_template:
            # Auto-create template
            template = template_manager.auto_create_template(
                project_path=project_path,
                description=f"Auto-created template for {repo_name}",
                default_jira_project=session.issue_key.split('-')[0] if session.issue_key and '-' in session.issue_key else None,
            )
            console.print(f"\n[cyan]✓ Auto-created template:[/cyan] [bold]{template.name}[/bold]")
            console.print(f"[dim]Template will be automatically used for future sessions in this directory[/dim]")

    return True


def _create_conversation_for_current_directory(
    session, repo_name: str, current_dir: Path, session_manager, config_loader
) -> bool:
    """Create a new conversation for the current directory.

    Args:
        session: Session object
        repo_name: Repository name (working directory name)
        current_dir: Current directory path
        session_manager: SessionManager instance
        config_loader: ConfigLoader instance

    Returns:
        True if conversation was created successfully, False otherwise
    """
    import uuid

    console.print(f"\n[cyan]Creating new conversation for: {repo_name}[/cyan]")

    # Check if conversation already exists for this directory
    if session.get_conversation(repo_name):
        console.print(f"\n[yellow]⚠[/yellow] Conversation already exists for '{repo_name}'")
        console.print(f"[dim]Switching to existing conversation instead[/dim]")
        session.working_directory = repo_name
        session_manager.update_session(session)
        return True

    # Use current_dir as project_path
    project_path = str(current_dir.absolute())

    # Generate a new session ID for this conversation (agent-aware)
    from devflow.agent.factory import generate_agent_session_id
    _backend = resolve_agent_backend(session=session)
    new_session_id = generate_agent_session_id(_backend)

    # Get workspace for portable paths
    config = config_loader.load_config()
    workspace = config.repos.get_default_workspace_path() if config and config.repos else None

    # Create the conversation
    try:
        new_conv = session.add_conversation(
            working_dir=repo_name,
            ai_agent_session_id=new_session_id,
            project_path=project_path,
            branch="",  # Leave empty so branch creation logic can run
            workspace=workspace,
        )
        new_conv.agent_launch_started = False
    except ValueError as e:
        # This shouldn't happen due to check above, but handle gracefully
        console.print(f"[red]✗[/red] {e}")
        return False

    # Set this as the active conversation
    session.working_directory = repo_name

    # Save the session
    session_manager.update_session(session)

    _agent_name = get_agent_display_name(resolve_agent_backend(session=session, config=config))
    console.print(f"[green]✓[/green] Created conversation for {repo_name}")
    console.print(f"[dim]Project path: {project_path}[/dim]")
    console.print(f"[dim]{_agent_name} session ID: {new_session_id}[/dim]")

    # Auto-create template if enabled
    from devflow.templates.manager import TemplateManager
    template_manager = TemplateManager()

    config = config_loader.load_config()
    if config and config.templates.auto_create:
        # Check if template already exists for this directory
        existing_template = template_manager.find_matching_template(current_dir)

        if not existing_template:
            # Auto-create template
            template = template_manager.auto_create_template(
                project_path=current_dir,
                description=f"Auto-created template for {repo_name}",
                default_jira_project=session.issue_key.split('-')[0] if session.issue_key and '-' in session.issue_key else None,
            )
            console.print(f"\n[cyan]✓ Auto-created template:[/cyan] [bold]{template.name}[/bold]")
            console.print(f"[dim]Template will be automatically used for future sessions in this directory[/dim]")

    return True


def _create_multi_project_conversation_for_open(
    session,
    project_names,
    workspace_path,
    config,
    config_loader,
    session_manager,
    selected_workspace_name=None,
    create_branch: Optional[bool] = None,
    source_branch: Optional[str] = None,
    on_branch_exists: Optional[str] = None,
    allow_uncommitted: bool = False,
    sync_upstream: Optional[bool] = None,
) -> bool:
    """Create multi-project conversation for synced session (Issue #177).

    Args:
        session: Session object to update
        project_names: List of project names to include
        workspace_path: Workspace root path
        config: Loaded configuration
        config_loader: ConfigLoader instance
        session_manager: SessionManager instance
        selected_workspace_name: Optional workspace name
        create_branch: Whether to create a new branch (None = prompt)
        source_branch: Source branch to create from (None = prompt/default)
        on_branch_exists: Action when branch exists (error/use-existing/add-suffix/skip)
        allow_uncommitted: Allow uncommitted changes when switching branches
        sync_upstream: Sync with upstream before creating branch (None = prompt)

    Returns:
        True if multi-project conversation was created successfully, False otherwise
    """
    import uuid
    from devflow.cli.commands.new_command import _get_default_source_branch, _handle_branch_creation
    from devflow.git.utils import GitUtils

    workspace_path_obj = Path(workspace_path)

    # Generate a shared branch name for all projects
    branch_identifier = session.issue_key if session.issue_key else session.name
    backend = None
    if session.issue_key:
        from devflow.utils.backend_detection import detect_backend_from_key
        backend = detect_backend_from_key(session.issue_key, config) or "jira"

    # Get use_issue_key_only setting
    use_issue_key_only = True
    if config and hasattr(config, 'prompts') and config.prompts:
        use_issue_key_only = config.prompts.use_issue_key_as_branch

    suggested_branch = GitUtils.generate_branch_name(
        branch_identifier,
        session.goal,
        use_issue_key_only=use_issue_key_only,
        backend=backend or "jira"
    )

    # Determine if non-interactive mode
    non_interactive = create_branch is not None or source_branch is not None or on_branch_exists is not None

    # Prompt for branch name (or use default in non-interactive mode)
    if non_interactive:
        shared_branch_name = suggested_branch
        console.print(f"[dim]Using branch name: {shared_branch_name} (non-interactive mode)[/dim]")
    else:
        console.print(f"\n[bold]Branch name for all projects:[/bold] {suggested_branch}")
        from rich.prompt import Prompt
        shared_branch_name = Prompt.ask("Enter branch name", default=suggested_branch)

    # Collect base branch for each project
    project_base_branches = {}
    if not non_interactive:
        console.print(f"\n[bold]Select base branch for each project:[/bold]")

    for proj_name in project_names:
        proj_path = workspace_path_obj / proj_name

        # Get default base branch for this project
        default_base = _get_default_source_branch(proj_path)

        # Use source_branch parameter if provided, otherwise prompt or use default
        selected_base: Optional[str]
        if source_branch:
            selected_base = source_branch
        elif non_interactive:
            selected_base = default_base
        else:
            console_print(f"\n[cyan]{proj_name}[/cyan] (default: {default_base or 'unresolved'})")

            # Offer common base branch options
            from devflow.cli.commands.new_command import _prompt_for_source_branch
            selected_base = _prompt_for_source_branch(proj_path, default_base)

        if not selected_base:
            console_print(
                f"[yellow]No source branch selected for {proj_name}. Specify --source-branch "
                "or select a branch interactively. Multi-project session creation cancelled.[/yellow]"
            )
            return False

        project_base_branches[proj_name] = selected_base

        if not non_interactive:
            console.print(f"  → Will create branch from: [bold]{selected_base}[/bold]")

    # Create branches in all projects
    console.print(f"\n[bold]Creating branches...[/bold]")

    branch_creation_results: Dict[str, Dict[str, str]] = {}
    for proj_name in project_names:
        proj_path = workspace_path_obj / proj_name
        base_branch = project_base_branches[proj_name]

        console.print(f"\n[cyan]Processing {proj_name}...[/cyan]")

        # Create branch using the shared name and project-specific base branch
        branch_result = _handle_branch_creation(
            project_path=str(proj_path),
            issue_key=branch_identifier,
            goal=session.goal,
            auto_from_default=non_interactive,
            config=config,
            source_branch=base_branch,
            branch_name=shared_branch_name,
            project_name=proj_name,
            create_branch=create_branch,
            on_branch_exists=on_branch_exists,
            allow_uncommitted=allow_uncommitted,
            sync_upstream=sync_upstream,
            non_interactive=non_interactive,
        )

        # Check if user explicitly cancelled
        if branch_result is False:
            console.print(f"\n[yellow]Branch creation cancelled for {proj_name}[/yellow]")
            return False

        # Extract branch name and source branch
        if isinstance(branch_result, tuple):
            created_branch, source_branch = branch_result
        elif isinstance(branch_result, str):
            created_branch = branch_result
            source_branch = base_branch
        else:
            created_branch = None
            source_branch = base_branch

        branch_creation_results[proj_name] = {
            'branch': created_branch or shared_branch_name,
            'base_branch': source_branch or base_branch,
        }

        # Update shared_branch_name for subsequent projects if it changed
        actual_branch = branch_creation_results[proj_name]['branch']
        if actual_branch != shared_branch_name:
            console.print(f"\n[cyan]ℹ Using updated branch name for remaining projects: {actual_branch}[/cyan]")
            shared_branch_name = actual_branch

    # Create ONE shared session ID for all projects (agent-aware)
    from devflow.agent.factory import generate_agent_session_id
    _backend = resolve_agent_backend(session=session)
    session_id = generate_agent_session_id(_backend)

    # Build projects_info dict for multi-project conversation
    projects_info = {}
    for proj_name in project_names:
        proj_path = workspace_path_obj / proj_name
        branch_info = branch_creation_results[proj_name]
        projects_info[proj_name] = {
            'project_path': str(proj_path),
            'branch': branch_info['branch'],
            'base_branch': branch_info['base_branch'],
        }

    # Clear any existing conversations (synced sessions shouldn't have any, but be safe)
    session.conversations = {}

    # Add multi-project conversation (ONE conversation for all projects)
    new_conv = session.add_multi_project_conversation(
        ai_agent_session_id=session_id,
        projects_info=projects_info,
        workspace_path=workspace_path,
    )
    new_conv.agent_launch_started = False

    # Store workspace name
    if selected_workspace_name:
        session.workspace_name = selected_workspace_name

    # Update session working_directory to the multi-project identifier
    # This is used for display purposes
    session.working_directory = f"multiproject-{len(project_names)}-repos"

    # Save updated session
    session_manager.update_session(session)

    console.print(f"\n[green]✓[/green] Multi-project session created with {len(project_names)} projects")
    return True


def _prompt_for_working_directory(
    session,
    config_loader,
    session_manager,
    selected_workspace_name=None,
    create_branch: Optional[bool] = None,
    source_branch: Optional[str] = None,
    on_branch_exists: Optional[str] = None,
    allow_uncommitted: bool = False,
    sync_upstream: Optional[bool] = None,
) -> bool:
    """Prompt user to select a working directory for a session.

    This is used when opening sessions that were created via 'daf sync' without
    specifying a working directory.

    Supports both single-project and multi-project selection (Issue #177).

    Args:
        session: Session object to update
        config_loader: ConfigLoader instance
        session_manager: SessionManager instance
        selected_workspace_name: Optional workspace name selected via -w flag or session preference
        create_branch: Whether to create a new branch (None = prompt)
        source_branch: Source branch to create from (None = prompt/default)
        on_branch_exists: Action when branch exists (error/use-existing/add-suffix/skip)
        allow_uncommitted: Allow uncommitted changes when switching branches
        sync_upstream: Sync with upstream before creating branch (None = prompt)

    Returns:
        True if working directory was set successfully, False if user cancelled
    """
    console.print(f"\n[bold]Select working directory for session:[/bold] {session.name}")
    if session.issue_key:
        console.print(f"[dim]Issue: {session.issue_key}[/dim]")
    if session.goal:
        console.print(f"[dim]Goal: {session.goal}[/dim]")

    # Try to extract repository suggestion from issue key (GitHub/GitLab)
    suggested_repo = None
    if session.issue_key and session.issue_tracker:
        suggested_repo = extract_repository_from_issue_key(session.issue_key, session.issue_tracker)

    # Resolve workspace and scan repos
    config = config_loader.load_config()
    workspace_path = None

    if config and config.repos:
        if selected_workspace_name:
            workspace_path = get_workspace_path(config, selected_workspace_name)
        else:
            workspace_path = config.repos.get_default_workspace_path()

    if not workspace_path:
        console.print("[yellow]⚠[/yellow] No workspace configured")
        return False

    try:
        repo_options = scan_workspace_repositories(workspace_path)
    except (ValueError, RuntimeError) as e:
        console.print(f"[yellow]Warning: Could not scan workspace: {e}[/yellow]")
        repo_options = []

    if not repo_options:
        console.print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
        return False

    # Use unified project selection
    selected_paths, is_multi = unified_project_selection(
        workspace_path=workspace_path,
        repo_options=repo_options,
        suggested_repo=suggested_repo,
        suggested_repo_source="from issue" if suggested_repo else None,
        allow_multi_project=True,
        config_loader=config_loader,
        workspace_name=selected_workspace_name,
    )

    if not selected_paths:
        console.print(f"\n[yellow]Cancelled[/yellow] - session not opened")
        return False

    if is_multi:
        project_names = [Path(p).name for p in selected_paths]
        return _create_multi_project_conversation_for_open(
            session=session,
            project_names=project_names,
            workspace_path=workspace_path,
            config=config,
            config_loader=config_loader,
            session_manager=session_manager,
            selected_workspace_name=selected_workspace_name,
            create_branch=create_branch,
            source_branch=source_branch,
            on_branch_exists=on_branch_exists,
            allow_uncommitted=allow_uncommitted,
            sync_upstream=sync_upstream,
        )

    project_path = Path(selected_paths[0])

    # Update session with selected directory
    # For multi-conversation sessions, update or create active conversation
    if session.active_conversation:
        session.active_conversation.project_path = str(project_path)
    else:
        # Create initial conversation
        import uuid

        # Get workspace for portable paths - use selected workspace if provided
        config = config_loader.load_config()
        if selected_workspace_name and config and config.repos:
            workspace = get_workspace_path(config, selected_workspace_name)
        else:
            workspace = config.repos.get_default_workspace_path() if config and config.repos else None

        from devflow.agent.factory import generate_agent_session_id
        _backend = resolve_agent_backend(session=session)
        new_conv = session.add_conversation(
            working_dir=project_path.name,
            ai_agent_session_id=generate_agent_session_id(_backend),
            project_path=str(project_path),
            branch="",  # Leave empty so branch creation logic can run
            workspace=workspace,
        )
        new_conv.agent_launch_started = False
    session.working_directory = project_path.name

    # Auto-create template if enabled and this is the first time using this directory
    from devflow.templates.manager import TemplateManager
    template_manager = TemplateManager()

    if config and config.templates.auto_create:
        # Check if template already exists for this directory
        existing_template = template_manager.find_matching_template(project_path)

        if not existing_template:
            # Auto-create template
            template = template_manager.auto_create_template(
                project_path=project_path,
                description=f"Auto-created template for {project_path.name}",
                default_jira_project=session.issue_key.split('-')[0] if session.issue_key and '-' in session.issue_key else None,
            )
            console.print(f"\n[cyan]✓ Auto-created template:[/cyan] [bold]{template.name}[/bold]")
            console.print(f"[dim]Template will be automatically used for future sessions in this directory[/dim]")

    # Save updated session
    session_manager.update_session(session)

    console.print(f"\n[green]✓[/green] Working directory set to: {project_path}")
    return True


def _resolve_base_sync_ref(path: Path, base_branch: str) -> tuple[str, str | None]:
    """Resolve a saved base-branch name to the exact ref and remote to fetch."""
    from devflow.cli.commands.new_command import _get_source_remote

    base_ref = base_branch.removeprefix("refs/remotes/")
    if base_ref.startswith("refs/heads/"):
        return base_ref, None

    remotes = GitUtils.get_remote_names(path)
    for remote in sorted(remotes, key=len, reverse=True):
        if base_ref.startswith(f"{remote}/"):
            return base_ref, remote
    if base_ref.startswith(("origin/", "upstream/")):
        return base_ref, base_ref.split("/", 1)[0]

    # Keep older saved refs such as "main" working with the historical origin
    # convention, while honoring the preferred remote when one is configured.
    remote = _get_source_remote(path)
    if remote:
        return f"{remote}/{base_ref}", remote
    return f"origin/{base_ref}", "origin"


def _check_and_sync_with_base_branch(
    project_path: str,
    branch: str,
    base_branch: str,
    identifier: str,
    config: Optional[Any] = None,
    sync_upstream: Optional[bool] = None,
    sync_strategy: Optional[str] = None,
) -> bool:
    """Check if branch is behind base branch and prompt to sync.

    Args:
        project_path: Project directory path
        branch: Current branch name
        base_branch: Base branch/ref to check against (for example, 'main' or 'origin/main')
        identifier: Session identifier (session name or JIRA key) for resume command
        config: Configuration object (optional)
        sync_upstream: Whether to sync with upstream (None = prompt)
        sync_strategy: Strategy for syncing (merge/rebase/skip)

    Returns:
        True if sync was successful or not needed, False if sync failed
    """
    from rich.prompt import Prompt

    path = Path(project_path)

    # Check if this is a git repository
    if not GitUtils.is_git_repository(path):
        return True

    # Safety check: Verify we're on the expected branch
    current_branch = GitUtils.get_current_branch(path)
    if current_branch != branch:
        console.print(f"[red]✗ Safety check failed: not on expected branch[/red]")
        console.print(f"[dim]Expected: {branch}, Current: {current_branch}[/dim]")
        console.print(f"[yellow]Cannot sync - please checkout the correct branch first[/yellow]")
        return False

    base_ref, fetch_remote = _resolve_base_sync_ref(path, base_branch)
    display_base_ref = _display_worktree_git_ref(base_ref)

    # Fetch the selected base's remote, not an implicitly prefixed origin ref.
    if fetch_remote:
        console.print(
            f"[dim]Fetching latest changes from remote '{fetch_remote}'...[/dim]"
        )
        if fetch_remote == "origin":
            success, error_msg = GitUtils.fetch_origin(path)
        else:
            success, error_msg = GitUtils.fetch_remote(path, fetch_remote)
        if not success:
            console.print(
                f"[yellow]Warning: Could not fetch from remote '{fetch_remote}' - "
                "skipping branch sync check[/yellow]"
            )
            if error_msg:
                console.print(f"[dim]Fetch error: {error_msg}[/dim]")
            return True

    # Check how many commits behind
    commits_behind = GitUtils.commits_behind(path, branch, base_ref)

    if commits_behind == 0:
        console.print(
            f"[dim]Branch '{branch}' is up-to-date with '{display_base_ref}'[/dim]"
        )
        return True

    # Branch is behind - check configured behavior
    ref_description = "fetched base ref" if fetch_remote else "local base ref"
    commit_word = "commit" if commits_behind == 1 else "commits"
    verb = "is" if commits_behind == 1 else "are"
    console.print(
        f"\n[yellow]⚠ Your branch '{branch}' is {commits_behind} {commit_word} behind "
        f"{ref_description} '{display_base_ref}' ({commits_behind} {commit_word} {verb} on "
        f"'{display_base_ref}' but not on '{branch}')[/yellow]"
    )

    should_sync = True

    # Check if sync_upstream parameter was provided (CLI override)
    if sync_upstream is not None:
        should_sync = sync_upstream
        if should_sync:
            console.print(f"[dim]Syncing with upstream (--sync-upstream flag set)[/dim]")
        else:
            console.print(f"[dim]Skipping sync (--no-sync-upstream flag set)[/dim]")
            console.print(f"[dim]Continuing with current branch state[/dim]")
            return True
    elif config and config.prompts and config.prompts.auto_sync_with_base:
        auto_sync_setting = config.prompts.auto_sync_with_base
        if auto_sync_setting == "always":
            console.print(f"[dim]Automatically syncing (configured in prompts)[/dim]")
            should_sync = True
        elif auto_sync_setting == "never":
            console.print(f"[dim]Skipping sync (configured in prompts)[/dim]")
            console.print(f"[dim]Continuing with current branch state[/dim]")
            return True
        else:  # "prompt" or anything else
            should_sync = Confirm.ask(
                f"Update your branch with latest changes from {display_base_ref}?",
                default=True,
            )
    else:
        should_sync = Confirm.ask(
            f"Update your branch with latest changes from {display_base_ref}?",
            default=True,
        )

    if not should_sync:
        console.print(f"[dim]Continuing with current branch state[/dim]")
        return True

    # Determine sync strategy
    strategy = None
    if sync_strategy:
        # CLI parameter provided - convert to single character
        strategy_map = {"merge": "m", "rebase": "r", "skip": "s"}
        strategy = strategy_map.get(sync_strategy.lower(), "m")
        console.print(
            f"[dim]Using sync strategy: {sync_strategy} (--sync-strategy flag set)[/dim]"
        )
    else:
        # Prompt for sync strategy
        console.print(f"\n[bold]Sync strategy:[/bold]")
        console.print("  [cyan]m[/cyan] - Merge (preserves commit history)")
        console.print("  [cyan]r[/cyan] - Rebase (linear history)")
        console.print("  [cyan]s[/cyan] - Skip (continue without syncing)")

        strategy = Prompt.ask("Choose strategy", choices=["m", "r", "s"], default="m")

    if strategy == "s":
        console.print(f"[dim]Continuing with current branch state[/dim]")
        return True
    elif strategy == "m":
        console.print(f"\n[cyan]Merging {display_base_ref} into {branch}...[/cyan]")
        success, error_msg = GitUtils.merge_branch(path, base_ref)
        if success:
            console.print(
                f"[green]✓[/green] Successfully merged {display_base_ref} into {branch}"
            )
            return True
        else:
            console.print(f"[red]✗[/red] Merge conflicts detected")
            if error_msg:
                console.print(f"\n[red]Merge error:[/red]")
                console.print(f"{error_msg}")
            console.print(f"\n[yellow]Cannot continue - please resolve conflicts first:[/yellow]")
            console.print(f"  1. Resolve conflicts in your editor")
            console.print(f"  2. Run: git add <resolved-files>")
            console.print(f"  3. Run: git commit")
            console.print(f"  4. Run: daf open {identifier} (to resume session after resolving conflicts)")
            return False
    else:
        console.print(f"\n[cyan]Rebasing {branch} onto {display_base_ref}...[/cyan]")
        success, error_msg = GitUtils.rebase_branch(path, base_ref)
        if success:
            console.print(
                f"[green]✓[/green] Successfully rebased {branch} onto {display_base_ref}"
            )
            return True
        else:
            console.print(f"[red]✗[/red] Rebase conflicts detected")
            if error_msg:
                console.print(f"\n[red]Rebase error:[/red]")
                console.print(f"{error_msg}")
            console.print(f"\n[yellow]Cannot continue - please resolve conflicts first:[/yellow]")
            console.print(f"  1. Resolve conflicts in your editor")
            console.print(f"  2. Run: git add <resolved-files>")
            console.print(f"  3. Run: git rebase --continue")
            console.print(f"  4. Run: daf open {identifier} (to resume session after resolving conflicts)")
            return False


def _display_resume_banner(session, jira_url: Optional[str] = None) -> None:
    """Display session resume banner.

    Args:
        session: Session object
    """
    console.print("\n" + "━" * 60)

    # Build session title
    if session.issue_key:
        title = f"{session.name} ({session.issue_key})"
        issue_summary = session.issue_metadata.get("summary") if session.issue_metadata else None
        if issue_summary:
            title = f"{session.issue_key}: {issue_summary}"
    else:
        title = session.name

    console.print(f"📋 Session: {title}")
    if session.goal:
        console.print(f"🎯 Goal: {session.goal}")
    console.print(f"📁 Working Directory: {session.working_directory}")
    active_conv = session.active_conversation
    if active_conv and active_conv.project_path:
        console.print(f"📂 Path: {active_conv.project_path}")
    if active_conv and active_conv.branch:
        console.print(f"🌿 Branch: {active_conv.branch}")
    if session.issue_key and jira_url:
        console.print(f"🔗 JIRA: {jira_url}/browse/{session.issue_key}")

    # Show time tracking
    if session.work_sessions:
        total_seconds = 0
        for ws in session.work_sessions:
            if ws.end:
                delta = ws.end - ws.start
                total_seconds += delta.total_seconds()

        hours = int(total_seconds // 3600)
        minutes = int((total_seconds % 3600) // 60)
        console.print(f"⏱️  Time: {hours}h {minutes}m (resumed)")

    console.print("━" * 60 + "\n")


def _is_closed_status(status: str) -> bool:
    """Check if a JIRA status indicates a closed/done ticket.

    Args:
        status: issue tracker ticket status

    Returns:
        True if status indicates ticket is closed, False otherwise
    """
    # Common closed/done statuses in JIRA workflows
    closed_statuses = [
        "Done",
        "Closed",
        "Resolved",
        "Complete",
        "Release Pending",
        "Review",  # Tickets in Review might also need to be reopened if changes are needed
    ]
    return status in closed_statuses


def _handle_closed_ticket_reopen(session, jira_client) -> bool:
    """Handle reopening of a closed issue tracker ticket.

    Prompts the user to confirm transition back to In Progress and adds a comment.
    In mock mode, automatically transitions without prompting.

    Args:
        session: Session object with issue key
        jira_client: JiraClient instance

    Returns:
        True if ticket was successfully reopened or user wants to continue anyway,
        False if user declined or reopen failed critically
    """
    # Check if we're in mock mode
    from devflow.utils import is_mock_mode
    from devflow.utils.backend_detection import get_issue_tracker_backend, get_backend_display_name
    from devflow.config.loader import ConfigLoader

    mock_mode = is_mock_mode()

    # Get backend display name for messages
    config_loader = ConfigLoader()
    config = config_loader.load_config()
    backend = get_issue_tracker_backend(session, config)
    backend_name = get_backend_display_name(backend)

    current_status = session.issue_metadata.get("status") if session.issue_metadata else "Unknown"
    console.print(f"\n[yellow]⚠  issue tracker ticket {session.issue_key} is currently: {current_status}[/yellow]")
    console.print(f"[dim]You are reopening work on a ticket that was previously marked as complete.[/dim]")

    # In mock mode, automatically transition without prompting
    should_transition = True
    if not mock_mode:
        should_transition = Confirm.ask(f"\nTransition {session.issue_key} back to 'In Progress'?", default=True)

    if not should_transition:
        console.print(f"[dim]Skipping {backend_name} transition[/dim]")
        console.print(f"[yellow]Note: Ticket status will remain as {current_status}[/yellow]")

        # Ask if user wants to continue anyway (skip in mock mode)
        if mock_mode:
            return True
        if not Confirm.ask(f"Continue opening session without updating {backend_name}?", default=False):
            console.print("\n[yellow]Session open cancelled[/yellow]")
            return False
        return True

    # Attempt to transition ticket to In Progress
    try:
        jira_client.transition_ticket(session.issue_key, "In Progress")
        old_status = session.issue_metadata.get("status") if session.issue_metadata else "Unknown"
        if not session.issue_metadata:
            session.issue_metadata = {}
        session.issue_metadata["status"] = "In Progress"
        console.print(f"[green]✓[/green] Transitioned {session.issue_key}: {old_status} → In Progress")

        # Add comment explaining why ticket was reopened
        comment = f"Ticket reopened via daf open (Session: {session.name})\n\nResuming work on this ticket."
        try:
            jira_client.add_comment(session.issue_key, comment)
            console.print(f"[green]✓[/green] Added comment to {session.issue_key}")
        except (JiraValidationError, JiraApiError, JiraAuthError, JiraConnectionError) as e:
            console.print(f"[dim]Could not add comment to {session.issue_key}: {e}[/dim]")

        return True
    except JiraValidationError as e:
        console.print(f"[red]✗[/red] Failed to transition {session.issue_key} to In Progress")
        console.print(f"[yellow]The ticket may have required fields that need to be set in {backend_name}.[/yellow]")
        if e.field_errors:
            console.print("  [red]Field errors:[/red]")
            for field, msg in e.field_errors.items():
                console.print(f"    [red]• {field}: {msg}[/red]")
        if e.error_messages:
            for msg in e.error_messages:
                console.print(f"    [red]• {msg}[/red]")

        # Ask if user wants to continue anyway (auto-continue in mock mode)
        if mock_mode:
            console.print(f"[dim]Mock mode: Continuing without {backend_name} update[/dim]")
            return True
        if Confirm.ask(f"Continue opening session without updating {backend_name}?", default=False):
            return True

        console.print("\n[yellow]Session open cancelled[/yellow]")
        console.print(f"[dim]Please update required fields in {backend_name} and try again[/dim]")
        return False
    except (JiraNotFoundError, JiraAuthError, JiraApiError, JiraConnectionError) as e:
        console.print(f"[red]✗[/red] Failed to transition {session.issue_key} to In Progress: {e}")

        # Ask if user wants to continue anyway (auto-continue in mock mode)
        if mock_mode:
            console.print(f"[dim]Mock mode: Continuing without {backend_name} update[/dim]")
            return True
        if Confirm.ask(f"Continue opening session without updating {backend_name}?", default=False):
            return True

        console.print("\n[yellow]Session open cancelled[/yellow]")
        console.print(f"[dim]Please update required fields in {backend_name} and try again[/dim]")
        return False


def _prompt_for_complete_on_exit(session, config: Optional[Any] = None) -> None:
    """Offer completion only after the agent and its clone resources have exited.

    This function checks the configuration setting and either:
    - Automatically runs 'daf complete' if auto_complete_on_exit is True
    - Skips running 'daf complete' if auto_complete_on_exit is False
    - Prompts the user if auto_complete_on_exit is None (default)

    Args:
        session: Session object
        config: Configuration object (optional)
    """
    # Check configuration setting
    should_complete = None
    if config and config.prompts and config.prompts.auto_complete_on_exit is not None:
        should_complete = config.prompts.auto_complete_on_exit
        if not should_complete:
            console.print("\n[dim]Skipping 'daf complete' (configured in prompts)[/dim]")
            return

    # UI exit is not proof that a shared backend's workspace resources exited.
    # Do this for prompted AND automatic completion, before offering either.
    try:
        assert_session_clones_unused(session)
    except TemporaryDirectoryInUseError as error:
        message = completion_refusal_message(session.name, error)
        console_print(f"[yellow]⚠[/yellow] {escape(message)}")
        return

    if should_complete:
        console.print("\n[dim]Automatically running 'daf complete' (configured in prompts)[/dim]")
    else:
        # Prompt user
        console.print()
        should_complete = Confirm.ask("Run 'daf complete' now?", default=True)

    if not should_complete:
        console.print(
            f"[dim]You can complete this session later with: daf complete {session.name}[/dim]"
        )
        return

    # Import complete_session to avoid circular import
    from devflow.cli.commands.complete_command import complete_session

    # Run daf complete for this session
    console.print()

    # Temporarily unset AI session environment variables
    # The agent has already exited, so we're not actually in an AI session anymore
    # We need to unset these to bypass the @require_outside_claude safety check
    original_in_session = os.environ.pop("DEVAIFLOW_IN_SESSION", None)
    original_agent_session_id = os.environ.pop("AI_AGENT_SESSION_ID", None)

    try:
        # Call complete_session directly with the session name
        # Use the session name as the identifier
        complete_session(identifier=session.name, status=None, attach_to_issue=False, latest=False)
    except click.exceptions.Exit as error:
        # Expected refusals (including an agent starting after preflight) were
        # already explained by completion. Do not turn Exit(1) into the opaque
        # secondary message "Failed to complete session: 1".
        if error.exit_code:
            console_print(
                "[dim]Completion was not performed; retry with: "
                f"daf complete {escape(session.name)}[/dim]"
            )
    except Exception as e:
        console.print(f"[red]✗[/red] Failed to complete session: {e}")
        console.print(f"[dim]You can complete manually with: daf complete {session.name}[/dim]")
    finally:
        # Restore environment variables if they were set
        if original_in_session:
            os.environ["DEVAIFLOW_IN_SESSION"] = original_in_session
        if original_agent_session_id:
            os.environ["AI_AGENT_SESSION_ID"] = original_agent_session_id


def _log_error(message: str) -> None:
    """Log error messages to the session manager log file.

    Args:
        message: Error message to log
    """
    try:
        from devflow.utils.paths import get_cs_home

        # Get log directory
        log_dir = get_cs_home() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        # Create/append to open.log
        log_file = log_dir / "open.log"
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with open(log_file, "a") as f:
            f.write(f"[{timestamp}] {message}\n")
    except Exception:
        # Silently ignore logging errors to avoid breaking the main flow
        pass


def _cleanup_temp_directory_on_exit(temp_dir: Optional[str]) -> None:
    """Explicitly clean up a temporary directory when requested by a caller."""
    from devflow.utils.temp_directory import cleanup_temp_directory
    cleanup_temp_directory(temp_dir)


def _copy_conversation_to_temp(session, temp_dir: str, config=None, old_temp_dir: str = None) -> bool:
    """Copy conversation file from stable location to temp directory.

    For ticket_creation sessions, we store conversation files using the original_project_path
    as a stable identifier, then copy them to the temp directory before launching Claude.

    Args:
        session: Session object
        temp_dir: Temporary directory path
        config: Optional Config object for agent backend selection
        old_temp_dir: Previous temp directory path for fallback lookup

    Returns:
        True if conversation was copied, False otherwise
    """
    import shutil

    conv = session.active_conversation
    if not conv or not conv.ai_agent_session_id or not conv.original_project_path:
        console.print(f"[dim]Cannot copy conversation: missing required fields[/dim]")
        console.print(f"[dim]  ai_agent_session_id: {conv.ai_agent_session_id if conv else 'N/A'}[/dim]")
        console.print(f"[dim]  original_project_path: {conv.original_project_path if conv else 'N/A'}[/dim]")
        return False

    # Get conversation file from stable location (based on original_project_path)
    # Use session's stored agent_backend for correct path resolution
    from devflow.agent import create_agent_client
    effective_backend = resolve_agent_backend(session=session, config=config)
    agent = create_agent_client(effective_backend)

    if not agent.uses_file_based_sessions():
        console.print(f"[dim]Skipping conversation file copy ({agent.get_agent_name()} uses database storage)[/dim]")
        return False

    capture = SessionCapture(agent=agent)
    stable_session_dir = capture.get_session_dir(conv.original_project_path)
    stable_conversation_file = agent.get_session_file_path(
        conv.ai_agent_session_id, conv.original_project_path
    )

    console.print(f"[dim]Looking for conversation at stable location:[/dim]")
    console.print(f"[dim]  {stable_conversation_file}[/dim]")

    if not stable_conversation_file.exists():
        console.print(f"[dim]Conversation file not found at stable location[/dim]")
        fallback_temp = old_temp_dir or conv.worktree_path or conv.temp_directory
        if fallback_temp:
            old_temp_resolved = str(Path(fallback_temp).resolve())
            old_temp_file = agent.get_session_file_path(
                conv.ai_agent_session_id, old_temp_resolved
            )
            if old_temp_file.exists():
                console.print(f"[dim]Found conversation in previous temp dir's agent data[/dim]")
                stable_session_dir.mkdir(parents=True, exist_ok=True)
                stable_conversation_file = stable_session_dir / old_temp_file.name
                shutil.copy2(old_temp_file, stable_conversation_file)
                console.print(f"[dim]Recovered to stable location[/dim]")
            else:
                return False
        else:
            return False

    # Copy to temp directory location
    # IMPORTANT: Use the actual resolved path that Claude Code will see
    # This handles macOS /var -> /private/var canonicalization
    temp_path_resolved = str(Path(temp_dir).resolve())

    temp_session_dir = capture.get_session_dir(temp_path_resolved)
    temp_session_dir.mkdir(parents=True, exist_ok=True)
    temp_conversation_file = temp_session_dir / stable_conversation_file.name

    # A surviving temp clone may contain newer conversation data than the
    # stable copy if the previous process ended before capture completed.
    # Never overwrite that resumable data during reopen.
    if temp_conversation_file.exists():
        console.print(f"[dim]Conversation already exists in the recorded temp directory[/dim]")
        return True

    try:
        shutil.copy2(stable_conversation_file, temp_conversation_file)
        console.print(f"[dim]Copied conversation file to temp directory ({stable_conversation_file.stat().st_size} bytes)[/dim]")
        console.print(f"[dim]  Target: {temp_conversation_file}[/dim]")
        return True
    except Exception as e:
        console.print(f"[yellow]⚠[/yellow] Could not copy conversation file: {e}")
        return False


def _copy_conversation_from_temp(session, temp_dir: str, config=None) -> bool:
    """Copy conversation file from temp directory back to stable location.

    After Claude exits, copy the conversation file from the temp directory
    back to the stable location (based on original_project_path).

    Args:
        session: Session object
        temp_dir: Temporary directory path
        config: Optional Config object for agent backend selection

    Returns:
        True if conversation was copied, False otherwise
    """
    import shutil

    conv = session.active_conversation
    if not conv or not conv.ai_agent_session_id or not conv.original_project_path:
        console.print(f"[dim]Cannot save conversation: missing required fields[/dim]")
        console.print(f"[dim]  ai_agent_session_id: {conv.ai_agent_session_id if conv else 'N/A'}[/dim]")
        console.print(f"[dim]  original_project_path: {conv.original_project_path if conv else 'N/A'}[/dim]")
        return False

    # Get conversation file from temp directory
    # Use resolved path to handle macOS /var -> /private/var canonicalization
    # SessionCapture delegates project storage to the selected agent adapter.
    from devflow.agent import create_agent_client
    effective_backend = resolve_agent_backend(session=session, config=config)
    agent = create_agent_client(effective_backend)

    if not agent.uses_file_based_sessions():
        console.print(f"[dim]Skipping conversation file save ({agent.get_agent_name()} uses database storage)[/dim]")
        return False

    capture = SessionCapture(agent=agent)
    temp_path_resolved = str(Path(temp_dir).resolve())

    temp_session_dir = capture.get_session_dir(temp_path_resolved)
    temp_conversation_file = agent.get_session_file_path(
        conv.ai_agent_session_id, temp_path_resolved
    )

    if not temp_conversation_file.exists():
        console.print(f"[dim]Conversation file not found in temp directory[/dim]")
        console.print(f"[dim]  Expected: {temp_conversation_file}[/dim]")
        return False

    # Copy to stable location (based on original_project_path)
    stable_session_dir = capture.get_session_dir(conv.original_project_path)
    stable_session_dir.mkdir(parents=True, exist_ok=True)
    stable_conversation_file = stable_session_dir / temp_conversation_file.name

    try:
        shutil.copy2(temp_conversation_file, stable_conversation_file)
        console.print(f"[dim]Saved conversation file to stable location ({temp_conversation_file.stat().st_size} bytes)[/dim]")
        return True
    except Exception as e:
        console.print(f"[yellow]⚠[/yellow] Could not save conversation file: {e}")
        return False


def _report_clone_in_use(session: Session, error: TemporaryDirectoryInUseError) -> None:
    """Report an expected open refusal without treating contention as lost data."""
    message = (
        f"Cannot open session '{session.name}': {error}.\n"
        "The managed clone or worktree is in use or could not safely be checked; "
        "this is not a missing-clone recovery failure.\n"
        "Workspace contents, session recovery metadata, and native identity were preserved."
    )
    if error.holder is not None:
        holder = error.holder
        message += (
            "\nVerified holder details (diagnostic only): "
            f"PID {holder.get('pid', 'unavailable')}, "
            f"name {holder.get('name') or 'unavailable'}, "
            f"cwd {holder.get('cwd') or 'unavailable'}; "
            f"parent PID {holder.get('parent_pid') or 'unavailable'}, "
            f"name {holder.get('parent_name') or 'unavailable'}, "
            f"cwd {holder.get('parent_cwd') or 'unavailable'}.\n"
            f"Ownership classification: {holder.get('ownership', 'shared/unknown')} ("
            f"{holder.get('ownership_reason', 'not established')}).\n"
            "If the agent UI has exited, this remaining shell, parent, or backend worker "
            "must release its cwd through the supported owner/backend lifecycle. "
            "Move terminals outside the entire managed workspace first; do not kill the "
            "reported PID, stop shared services, or remove lock files.\n"
        )
    else:
        message += "\nNo verified holder was available; resolve the lock or inspection failure before retrying.\n"
    message += f"Retry after release: daf open {session.name}."
    if console._json_override or is_json_mode():
        details: Dict[str, Any] = {
            "code": "SESSION_IN_USE",
            "message": message,
            "session": session.name,
        }
        if error.holder is not None:
            details["holder"] = error.holder
        emit_json(success=False, error=details)
    else:
        console.print(f"[red]✗[/red] {escape(message)}")


def _restore_session_clone(
    session: Session, session_manager: SessionManager, config: Optional[Config] = None
) -> bool:
    """Reuse or recover a recorded clone without changing native conversation identity."""
    from devflow.utils.clone_cache import CloneCache
    from devflow.utils.temp_directory import clone_repository_at_path

    conv = session.active_conversation
    if not conv or not conv.temp_directory:
        return True
    recorded = Path(conv.temp_directory).expanduser()
    cache = CloneCache(config)
    saved_remote, saved_branch, evicted = cache.recovery(recorded)
    remote = saved_remote or conv.remote_url
    if not remote and conv.original_project_path:
        remote = GitUtils.get_remote_url(Path(conv.original_project_path))
    needs_git = bool(remote or conv.original_project_path)
    restored = False
    detail = "Check remote access and retry, or manually restore the checkout at this exact path."
    try:
        if Path(os.path.abspath(recorded)) != recorded.resolve():
            detail = "The recorded path is redirected by a symlink; restore the original directory first."
        else:
            with temporary_directory_lock(cache.lock_path(recorded)):
                assert_temp_directory_unused(str(recorded))
                if (
                    not cache.pending_recovery(recorded)
                    and recorded.is_dir()
                    and (
                        not needs_git
                        or (
                            GitUtils.is_git_repository(recorded)
                            and GitUtils.get_remote_url(recorded) == remote
                        )
                    )
                ):
                    cache.use(recorded, locked=True)
                    restored = True
                    console.print(f"[dim]Reusing temporary directory: {recorded}[/dim]")
            if not restored:
                reason = " (evicted by clone cache retention)" if evicted else ""
                console.print(f"[yellow]⚠[/yellow] Cached clone is unavailable{reason}: {recorded}")
                if remote:
                    console.print(
                        "[cyan]Re-cloning at the recorded path before resuming the conversation...[/cyan]"
                    )
                    restored = clone_repository_at_path(
                        remote, recorded, branch=conv.branch or saved_branch, config=config
                    )
                elif session.session_type == "investigation" and recorded.name.startswith(
                    "daf-investigation-"
                ):
                    cache.prune()
                    with temporary_directory_lock(cache.lock_path(recorded)):
                        recorded.mkdir(parents=True, exist_ok=True)
                        cache.use(recorded, created=True, locked=True)
                    cache.prune()
                    restored = True
                else:
                    detail = "No saved remote is available. Manually restore the checkout at the recorded path."
    except TemporaryDirectoryInUseError as error:
        _report_clone_in_use(session, error)
        return False
    except OSError as error:
        detail = str(error)
    if not restored:
        message = f"Cannot restore cached clone at {recorded}. {detail} Session recovery metadata was preserved."
        if console._json_override or is_json_mode():
            emit_json(success=False, error={"code": "CLONE_RECOVERY_FAILED", "message": message})
        else:
            console.print(f"[red]✗[/red] {message}")
        return False
    conv.project_path = str(recorded)
    # Persist the source even if the original workspace disappears later.
    if remote and not conv.remote_url:
        conv.remote_url = remote
    session_manager.update_session(session)
    if conv.ai_agent_session_id:
        _copy_conversation_to_temp(session, str(recorded), config)
    return True


def _restore_session_worktree(
    session: Session, session_manager: SessionManager, config: Optional[Config] = None
) -> bool:
    """Verify or restore a recorded worktree without changing agent identity."""
    conv = session.active_conversation
    if not conv or not conv.worktree_path:
        return True
    if not conv.original_project_path:
        message = (
            f"Cannot restore worktree at {conv.worktree_path}: the source repository path is missing. "
            "Recovery metadata and native conversation identity were preserved."
        )
        if console._json_override or is_json_mode():
            emit_json(
                success=False,
                error={"code": "WORKTREE_RECOVERY_FAILED", "message": message},
            )
        else:
            console.print(f"[red]✗[/red] {message}")
        return False

    from devflow.utils.session_worktree import (
        SessionWorktreeError,
        restore_session_worktree,
        worktree_source_fingerprint,
    )

    recorded = Path(conv.worktree_path).expanduser()
    source_path = Path(conv.original_project_path)
    try:
        source_fingerprint = worktree_source_fingerprint(source_path)
        restore_session_worktree(
            source_path,
            recorded,
            conv.branch,
            config=config,
            expected_source_fingerprint=conv.worktree_source_fingerprint,
        )
    except TemporaryDirectoryInUseError as error:
        _report_clone_in_use(session, error)
        return False
    except (OSError, SessionWorktreeError) as error:
        message = (
            f"Cannot restore the recorded worktree at {recorded}: {error}. "
            "The source checkout, recovery metadata, and native conversation identity were preserved."
        )
        if console._json_override or is_json_mode():
            emit_json(
                success=False,
                error={"code": "WORKTREE_RECOVERY_FAILED", "message": message},
            )
        else:
            console.print(f"[red]✗[/red] {message}")
        return False

    conv.project_path = str(recorded)
    if not conv.worktree_source_fingerprint:
        conv.worktree_source_fingerprint = source_fingerprint
    session_manager.update_session(session)
    if conv.ai_agent_session_id:
        _copy_conversation_to_temp(session, str(recorded), config)
    return True


def _handle_temp_directory_for_ticket_creation(session, session_manager, config=None) -> bool:
    """Handle temporary directory management for ticket_creation and investigation sessions.

    This function:
    1. Checks if session has temp_directory metadata
    2. Reuses it when available or restores it at the recorded path
    3. If no metadata exists, prompts user to clone to a temp directory
    4. Updates session metadata without changing the agent project path
    5. Copies file-based conversation data from stable storage when needed

    Args:
        session: Session object (ticket_creation or investigation type)
        session_manager: SessionManager instance
    """
    from rich.prompt import Confirm

    conv = session.active_conversation
    if not conv:
        return True

    # Case 1: Session was previously created with temp_directory. Keep the
    # recorded path stable so database-backed agents (notably OpenCode) can
    # resolve the existing conversation after a restart.
    if conv.temp_directory:
        return _restore_session_clone(session, session_manager, config)

    # Case 2: Session does NOT have temp_directory metadata - prompt user
    else:
        current_path = Path(conv.project_path) if conv.project_path else Path.cwd()

        # Only prompt if we're in a git repository
        if not GitUtils.is_git_repository(current_path):
            console.print(f"[dim]Not a git repository - skipping temp directory prompt[/dim]")
            return True

        # Check if we should skip the prompt
        # Skip if: mock mode, JSON mode, OR this is a reopened session (already has ai_agent_session_id)
        from devflow.utils import is_mock_mode
        mock_mode = is_mock_mode()
        is_json = "--json" in sys.argv
        is_reopened_session = conv.ai_agent_session_id is not None

        # In non-interactive modes or when reopening an existing session, skip the prompt
        # Mock/JSON modes are for automated testing/scripting where no user interaction is expected
        # Reopened sessions already made the temp directory decision during initial creation
        if mock_mode or is_json or is_reopened_session:
            console.print("[dim]Non-interactive mode or reopened session: Using current directory (skipping temp directory prompt)[/dim]")
            return True

        # Prompt user
        if not Confirm.ask(
            "Clone project in a temporary directory to ensure analysis is based on main branch?",
            default=True
        ):
            console.print("[dim]Using current directory[/dim]")
            return True

        # Get remote URL
        console.print("[dim]Detecting git remote URL...[/dim]")
        remote_url = GitUtils.get_remote_url(current_path)
        if not remote_url:
            console.print("[yellow]⚠[/yellow] Could not detect git remote URL")
            console.print("[yellow]Falling back to current directory[/yellow]")
            return True

        console.print(f"[dim]Remote URL: {remote_url}[/dim]")

        from devflow.utils.temp_directory import clone_to_temp_directory

        result = clone_to_temp_directory(current_path, config=config)
        if not result:
            return False
        clone_dir, _ = result

        # Update session with temp directory (clone dir with repo name)
        # IMPORTANT: Store the resolved path (handles macOS /var -> /private/var)
        # This ensures the path matches what Claude Code will see
        resolved_temp_dir = str(Path(clone_dir).resolve())
        conv.temp_directory = resolved_temp_dir
        conv.original_project_path = str(current_path.absolute())
        conv.project_path = resolved_temp_dir
        conv.remote_url = remote_url
        session_manager.update_session(session)
        console.print(f"[green]✓[/green] Using temporary clone: {clone_dir}")
    return True


def _display_conflict_resolution_help(project_path: str, session_name: str, agent_name: str = "Claude Code") -> None:
    """Display detailed help for resolving merge conflicts.

    Args:
        project_path: Path to the project repository
        session_name: Name of the session to resume after resolution
        agent_name: Display name for the AI agent
    """
    repo_path = Path(project_path)

    console.print(f"\n[red]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/red]")
    console.print(f"[red]✗ MERGE CONFLICTS DETECTED[/red]")
    console.print(f"[red]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/red]")
    console.print()
    console.print(f"[yellow]Cannot launch {agent_name} with unresolved merge conflicts.[/yellow]")
    console.print()

    # Get merge info
    merge_info = GitUtils.get_merge_head_info(repo_path)
    if merge_info:
        console.print(f"[bold]Merge Operation:[/bold]")
        if merge_info['merge_msg']:
            # Extract branch name from merge message
            msg_lines = merge_info['merge_msg'].split('\n')
            if msg_lines:
                console.print(f"  {msg_lines[0]}")
        if merge_info['merge_mode'] == 'rebase':
            console.print(f"  [dim](rebase in progress)[/dim]")
        console.print()

    # Get and display conflicted files with details
    conflicted_files = GitUtils.get_conflicted_files(repo_path)
    if conflicted_files:
        console.print(f"[bold red]Conflicted Files ({len(conflicted_files)}):[/bold red]")
        console.print()

        for i, file_path in enumerate(conflicted_files[:5], 1):  # Show first 5 files
            console.print(f"  [red]✗[/red] [bold]{file_path}[/bold]")

            # Get conflict details
            details = GitUtils.get_conflict_details(repo_path, file_path)
            if details:
                console.print(f"    [dim]└─ {details['conflict_count']} conflict(s) | "
                             f"{details['ours_branch']} ⟷ {details['theirs_branch']}[/dim]")

                # Show a preview of the first conflict for the first file
                if i == 1 and details['preview']:
                    console.print()
                    console.print(f"    [bold]Preview of first conflict:[/bold]")
                    preview_lines = details['preview'].split('\n')
                    for line in preview_lines[:10]:  # Show first 10 lines
                        if line.startswith('<<<<<<<'):
                            console.print(f"    [yellow]{line}[/yellow]")
                        elif line.startswith('======='):
                            console.print(f"    [cyan]{line}[/cyan]")
                        elif line.startswith('>>>>>>>'):
                            console.print(f"    [magenta]{line}[/magenta]")
                        else:
                            console.print(f"    [dim]{line}[/dim]")
                    console.print()
            console.print()

        if len(conflicted_files) > 5:
            console.print(f"  [dim]... and {len(conflicted_files) - 5} more file(s)[/dim]")
            console.print()

    # Resolution instructions
    console.print(f"[bold]How to Resolve:[/bold]")
    console.print()
    console.print(f"  [bold cyan]Option 1: Manual Resolution[/bold cyan]")
    console.print(f"    1. Open conflicted files in your editor")
    console.print(f"    2. Look for conflict markers:")
    console.print(f"       [yellow]<<<<<<< HEAD[/yellow]          (your current changes)")
    console.print(f"       [cyan]=======[/cyan]              (separator)")
    console.print(f"       [magenta]>>>>>>> branch[/magenta]       (incoming changes)")
    console.print(f"    3. Edit the file to keep the desired changes")
    console.print(f"    4. Remove the conflict markers ([yellow]<<<<<<<[/yellow], [cyan]=======[/cyan], [magenta]>>>>>>>[/magenta])")
    console.print(f"    5. Stage resolved files: [cyan]git add <file>[/cyan]")
    console.print(f"    6. Complete the merge: [cyan]git commit[/cyan]")
    console.print()

    console.print(f"  [bold cyan]Option 2: Accept All Changes from One Side[/bold cyan]")
    if merge_info:
        our_branch = GitUtils.get_current_branch(repo_path) or "current branch"
        their_branch = merge_info.get('theirs_branch', 'incoming branch')
        console.print(f"    Keep your changes:      [cyan]git checkout --ours <file> && git add <file>[/cyan]")
        console.print(f"    Keep incoming changes:  [cyan]git checkout --theirs <file> && git add <file>[/cyan]")
    else:
        console.print(f"    Keep current changes:   [cyan]git checkout --ours <file> && git add <file>[/cyan]")
        console.print(f"    Keep incoming changes:  [cyan]git checkout --theirs <file> && git add <file>[/cyan]")
    console.print()

    console.print(f"  [bold cyan]Option 3: Abort the Merge[/bold cyan]")
    console.print(f"    Cancel and return to previous state: [cyan]git merge --abort[/cyan]")
    console.print()

    # Quick reference commands
    console.print(f"[bold]Quick Reference:[/bold]")
    console.print(f"  View conflicts:         [cyan]git diff --name-only --diff-filter=U[/cyan]")
    console.print(f"  View conflict details:  [cyan]git diff <file>[/cyan]")
    console.print(f"  Check status:           [cyan]git status[/cyan]")
    console.print()

    console.print(f"[bold]After resolving conflicts, run:[/bold]")
    console.print(f"  [cyan]daf open {session_name}[/cyan]")
    console.print()
