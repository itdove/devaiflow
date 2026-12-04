"""Command for daf jira new - create issue tracker ticket with session-type for ticket creation workflow."""

import os
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Optional
from rich.console import Console
from rich.prompt import Prompt, Confirm

from devflow.cli.utils import console_print, get_workspace_path, is_json_mode, output_json, require_outside_claude, scan_workspace_repositories, select_workspace, should_launch_claude_code, sync_captured_agent_session, unified_project_selection
from devflow.agent import get_agent_display_name
from devflow.agent.factory import resolve_agent_backend
from devflow.git.utils import GitUtils

# Import unified utilities
from devflow.cli.signal_handler import setup_signal_handlers, is_cleanup_done
from devflow.cli.skills_discovery import discover_skills
from devflow.utils.context_files import load_hierarchical_context_files
from devflow.utils.daf_agents_validation import validate_daf_agents_md

console = Console()


def slugify_goal(goal: str, session_manager=None) -> str:
    """Convert a goal string into a valid session name slug.

    Args:
        goal: The goal/description text
        session_manager: SessionManager instance for collision detection (optional)

    Returns:
        Slugified name suitable for session identifier, with numeric suffix if needed
    """
    import re

    # Convert to lowercase
    slug = goal.lower()

    # Replace non-alphanumeric characters with hyphens
    slug = re.sub(r'[^a-z0-9]+', '-', slug)

    # Remove leading/trailing hyphens
    slug = slug.strip('-')

    # Limit length to 50 chars
    if len(slug) > 50:
        slug = slug[:50].rstrip('-')

    # Check for collisions and add numeric suffix if needed
    if session_manager:
        base_slug = slug
        counter = 1
        while session_manager.get_session(slug) is not None:
            slug = f"{base_slug}-{counter}"
            counter += 1

    return slug


def _create_mock_jira_ticket(
    session,
    session_manager,
    name: str,
    issue_type: str,
    parent: Optional[str],
    goal: str,
    config,
    project_path: str,
    affects_versions: Optional[str] = None
) -> str:
    """Create a mock issue tracker ticket in mock mode.

    This function simulates the ticket creation workflow using MockClaudeCode
    and MockJiraClient without actually launching Claude or creating real issue tracker tickets.

    Args:
        session: Session object
        session_manager: SessionManager instance
        name: Session name
        issue_type: Type of JIRA issue (epic, story, task, bug)
        parent: Parent issue key
        goal: Goal/description for the ticket
        config: Configuration object
        project_path: Full path to the project directory

    Returns:
        The created ticket key (e.g., "PROJ-1")
    """
    from devflow.mocks.claude_mock import MockClaudeCode
    from devflow.mocks.jira_mock import MockJiraClient
    from devflow.utils import get_current_user
    from datetime import datetime

    console_print()
    console_print("[yellow]📝 Mock mode: Creating mock issue tracker ticket[/yellow]")

    # Initialize mock services
    mock_claude = MockClaudeCode()
    mock_jira = MockJiraClient(config=config)

    # Build initial prompt with session name
    # AAP-64886: Get workspace path from session instead of using default

    workspace_path = None
    if session.workspace_name and config and config.repos:
        workspace_path = get_workspace_path(config, session.workspace_name)
    elif config and config.repos and config.repos.workspaces:
        # Fallback to default if session doesn't have workspace
        workspace_path = config.repos.get_default_workspace_path()
    initial_prompt = _build_ticket_creation_prompt(issue_type, parent, goal, config, name, project_path=project_path, workspace=workspace_path, affects_versions=affects_versions)

    # Create mock Claude session with initial prompt
    ai_agent_session_id = mock_claude.create_session(
        project_path=project_path,
        initial_prompt=initial_prompt
    )

    # Simulate assistant response that creates the ticket
    if not config.jira.project:
        console.print("[yellow]Warning: No JIRA project configured. Run 'daf config edit' to set it.[/yellow]")
        project = "PROJ"  # Fallback for mock mode
    else:
        project = config.jira.project

    # Get all custom field defaults generically
    custom_fields = config.jira.custom_field_defaults if config.jira.custom_field_defaults else {}

    # Generate mock ticket summary and description
    summary = goal[:100]  # Limit to 100 chars for summary
    description = f"Mock ticket created for: {goal}"

    # Create mock issue tracker ticket with appropriate defaults
    # Pass custom fields generically (mock will handle formatting)
    ticket_data = mock_jira.create_ticket(
        issue_type=issue_type.capitalize(),
        summary=summary,
        description=description,
        project=project,
        priority="Major",
        parent=parent,
        **custom_fields,  # Pass all custom fields generically
    )

    mock_ticket_key = ticket_data["key"]

    # Build custom fields display string
    custom_fields_str = "\n".join([f"{k.replace('_', ' ').title()}: {v}" for k, v in custom_fields.items()])

    # Simulate assistant message acknowledging ticket creation
    mock_claude.add_message(
        session_id=ai_agent_session_id,
        role="assistant",
        content=f"I've created mock issue tracker ticket {mock_ticket_key} with the following details:\n\n"
                f"Summary: {summary}\n"
                f"Type: {issue_type}\n"
                f"Parent: {parent}\n"
                f"Project: {project}\n"
                f"{custom_fields_str}"
    )

    # Update session with Claude session ID
    # Extract the working directory name from project_path
    working_dir_name = Path(project_path).name

    # Get current branch (or None if not a git repo)
    current_branch = GitUtils.get_current_branch(Path(project_path)) if GitUtils.is_git_repository(Path(project_path)) else None

    session.add_conversation(
        working_dir=working_dir_name,
        ai_agent_session_id=ai_agent_session_id,
        project_path=project_path,
        branch=current_branch,  # Current branch (or None if not a git repo)
    )
    session.working_directory = working_dir_name  # Set working_directory for active_conversation lookup

    session_manager.update_session(session)

    # Auto-rename session to creation-<ticket_key>
    new_name = f"creation-{mock_ticket_key}"
    try:
        session_manager.rename_session(name, new_name)
        # Verify the rename was successful
        renamed_session = session_manager.get_session(new_name)
        if renamed_session and renamed_session.name == new_name:
            # Set JIRA metadata on renamed session
            renamed_session.issue_key = mock_ticket_key
            if not renamed_session.issue_metadata:
                renamed_session.issue_metadata = {}
            renamed_session.issue_metadata["summary"] = summary
            renamed_session.issue_metadata["type"] = issue_type.capitalize()
            renamed_session.issue_metadata["status"] = "New"
            session_manager.update_session(renamed_session)

            console_print(f"[green]✓[/green] Created mock issue tracker ticket: [bold]{mock_ticket_key}[/bold]")
            console_print(f"[green]✓[/green] Renamed session to: [bold]{new_name}[/bold]")
        else:
            # Rename may have failed silently
            console_print(f"[green]✓[/green] Created mock issue tracker ticket: [bold]{mock_ticket_key}[/bold]")
            console_print(f"[yellow]⚠[/yellow] Session rename may have failed")
            console_print(f"   Expected: [bold]{new_name}[/bold]")
            console_print(f"   Actual: [bold]{name}[/bold]")
            new_name = name  # Keep original name
    except ValueError as e:
        # Session name already exists - warn but continue
        console_print(f"[green]✓[/green] Created mock issue tracker ticket: [bold]{mock_ticket_key}[/bold]")
        console_print(f"[yellow]⚠[/yellow] Could not rename session: {e}")
        console_print(f"   Session name: [bold]{name}[/bold]")
        new_name = name  # Keep original name

    console_print(f"[dim]Summary: {summary}[/dim]")
    console_print(f"[dim]Type: {issue_type}[/dim]")
    console_print(f"[dim]Parent: {parent}[/dim]")
    console_print(f"[dim]Status: New[/dim]")
    console_print()
    console_print(f"[dim]View with: daf jira view {mock_ticket_key}[/dim]")
    console_print(f"[dim]Reopen session with: daf open {new_name}[/dim]")
    console_print()

    return mock_ticket_key


@require_outside_claude
def create_jira_ticket_session(
    issue_type: str,
    parent: Optional[str],
    goal: str,
    name: Optional[str] = None,
    path: Optional[str] = None,
    branch: Optional[str] = None,
    workspace: Optional[str] = None,
    affects_versions: Optional[str] = None,
    projects: Optional[str] = None,
    temp_clone: Optional[bool] = None,
    headless: bool = False,
    auto_approve: bool = False,
    agent: Optional[str] = None,
    model_profile: Optional[str] = None,
    model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
) -> None:
    """Create a new session for issue tracker ticket creation.

    This creates a session with session_type="ticket_creation" which:
    - Skips branch creation automatically
    - Includes analysis-only instructions in the initial prompt
    - Persists the session type for reopening

    Args:
        issue_type: Type of JIRA issue (epic, story, task, bug)
        parent: Optional parent issue key (epic for story/task/bug, story for subtask)
        goal: Goal/description for the ticket
        name: Optional session name (auto-generated if not provided)
        path: Optional project path (bypasses interactive selection)
        branch: Optional git branch name
        workspace: Optional workspace name
        affects_versions: Optional affected version for bugs
        projects: Optional comma-separated list of project names for multi-project mode
        temp_clone: Whether to clone to temp directory (None = prompt, True = clone, False = no clone)
        name: Optional session name (auto-generated from goal if not provided)
        path: Optional project path (bypasses interactive selection if provided)
        branch: Optional git branch name
        workspace: Optional workspace name (overrides session default and config default)
        affects_versions: Optional affected version (required for bugs)
    """
    from devflow.session.manager import SessionManager
    from devflow.config.loader import ConfigLoader

    config_loader = ConfigLoader()
    config = config_loader.load_config()

    if not config:
        console_print("[red]✗[/red] No configuration found. Run [cyan]daf init[/cyan] first.")
        if is_json_mode():
            output_json(success=False, error={"message": "No configuration found", "code": "NO_CONFIG"})
        return

    session_manager = SessionManager(config_loader=config_loader)

    # Validate parent ticket if provided
    # Skip validation in mock mode to allow tests to run
    from devflow.utils import is_mock_mode
    if parent and not is_mock_mode():
        console_print(f"[dim]Validating parent ticket: {parent}[/dim]")
        from devflow.jira.utils import validate_jira_ticket
        from devflow.jira import JiraClient

        try:
            jira_client = JiraClient()
            parent_ticket = validate_jira_ticket(parent, client=jira_client)

            if not parent_ticket:
                # Error already displayed by validate_jira_ticket
                console_print(f"[red]✗[/red] Cannot proceed with invalid parent ticket")
                if is_json_mode():
                    output_json(
                        success=False,
                        error={
                            "code": "INVALID_PARENT",
                            "message": f"Parent ticket {parent} not found or validation failed"
                        }
                    )
                return
        except Exception as e:
            console_print(f"[red]✗[/red] Failed to validate parent ticket: {e}")
            if is_json_mode():
                output_json(success=False, error={"message": f"Parent validation failed: {e}", "code": "VALIDATION_ERROR"})
            return

        console_print(f"[green]✓[/green] Parent ticket validated: {parent}")

    # Auto-generate session name from goal if not provided
    if not name:
        name = slugify_goal(goal, session_manager=session_manager)
        console_print(f"[dim]Auto-generated session name: {name}[/dim]")

    # Determine project path
    selected_workspace_name = None
    if projects and workspace:
        # Multi-project mode via --projects flag
        # Parse project names
        project_names = [p.strip() for p in projects.split(',')]

        # Get workspace path
    
        workspace_path = get_workspace_path(config, workspace)
        if not workspace_path:
            console_print(f"[red]✗[/red] Workspace '{workspace}' not found")
            if is_json_mode():
                output_json(success=False, error={"message": f"Workspace '{workspace}' not found", "code": "INVALID_WORKSPACE"})
            return

        # Build full paths for each project
        project_paths = []
        workspace_path_obj = Path(workspace_path)
        for proj_name in project_names:
            proj_path = workspace_path_obj / proj_name
            if not proj_path.exists():
                console_print(f"[red]✗[/red] Project not found: {proj_path}")
                if is_json_mode():
                    output_json(success=False, error={"message": f"Project not found: {proj_path}", "code": "INVALID_PROJECT"})
                return
            project_paths.append(str(proj_path))

        console_print(f"[dim]Using {len(project_paths)} projects from workspace: {workspace}[/dim]")
        selected_workspace_name = workspace

        # Multi-project ticket creation session
        return _create_multi_project_jira_session(
            config=config,
            config_loader=config_loader,
            name=name,
            goal=goal,
            issue_type=issue_type,
            parent=parent,
            project_paths=project_paths,
            workspace=workspace,
            selected_workspace_name=selected_workspace_name,
            affects_versions=affects_versions,
            agent=agent,
            model_profile=model_profile,
            model=model,
            reasoning_effort=reasoning_effort,
            headless=headless,
            auto_approve=auto_approve,
        )
    elif path is not None:
        # Use provided path
        project_path = str(Path(path).absolute())
        # Validate path exists
        if not Path(project_path).exists():
            console_print(f"[red]✗[/red] Directory does not exist: {project_path}")
            if is_json_mode():
                output_json(success=False, error={"message": f"Directory does not exist: {project_path}", "code": "INVALID_PATH"})
            return
        console_print(f"[dim]Using specified path: {project_path}[/dim]")
    else:
        # Unified project selection (matches daf open UX)
        selected_workspace_name = select_workspace(
            config,
            workspace_flag=workspace,
            session=None,
            skip_prompt=is_json_mode(),
        )

        if not selected_workspace_name:
            console_print(f"[yellow]⚠[/yellow] No workspace selected")
            return

        ws_path = get_workspace_path(config, selected_workspace_name)
        if not ws_path:
            console_print(f"[yellow]⚠[/yellow] Could not find workspace path for: {selected_workspace_name}")
            return

        try:
            repo_options = scan_workspace_repositories(ws_path)
        except (ValueError, RuntimeError) as e:
            console_print(f"[yellow]Warning: {e}[/yellow]")
            repo_options = []

        if not repo_options:
            console_print(f"[yellow]⚠[/yellow] No git repositories found in workspace")
            return

        project_paths_result, is_multi = unified_project_selection(
            workspace_path=ws_path,
            repo_options=repo_options,
            allow_multi_project=True,
            config_loader=config_loader,
            workspace_name=selected_workspace_name,
        )
        if not project_paths_result:
            return

        if is_multi:
            return _create_multi_project_jira_session(
                config=config,
                config_loader=config_loader,
                name=name,
                goal=goal,
                issue_type=issue_type,
                parent=parent,
                project_paths=project_paths_result,
                workspace=workspace,
                selected_workspace_name=selected_workspace_name,
                affects_versions=affects_versions,
                agent=agent,
                model_profile=model_profile,
                model=model,
                reasoning_effort=reasoning_effort,
                headless=headless,
                auto_approve=auto_approve,
            )

        project_path = project_paths_result[0]

    working_directory = Path(project_path).name

    # Prompt to clone project in temporary directory for clean analysis
    # Skip in mock mode or JSON mode to avoid interactive prompts in tests/automation
    temp_directory = None
    original_project_path = None
    from devflow.utils import is_mock_mode
    mock_mode = is_mock_mode()
    is_json = is_json_mode()

    # Handle temp_clone parameter
    if temp_clone is False:
        # --no-temp-clone flag: explicitly skip temp cloning
        console_print(f"[dim]Skipping temp directory clone (--no-temp-clone flag set)[/dim]")
    elif temp_clone is True:
        # --temp-clone flag: explicitly request temp cloning
        from devflow.utils.temp_directory import should_clone_to_temp, clone_to_temp_directory
        if should_clone_to_temp(Path(project_path)):
            console_print(f"[dim]Cloning to temp directory (--temp-clone flag set)[/dim]")
            temp_dir_result = clone_to_temp_directory(Path(project_path), config=config)
            if temp_dir_result:
                temp_directory, original_project_path = temp_dir_result
                # Use temp directory as project_path for this session
                project_path = temp_directory
                # Use the original repository name for working_directory
                # This ensures exports/imports show the actual repo name, not the temp directory name
                working_directory = Path(original_project_path).name
                console_print(f"[green]✓[/green] Using temporary clone: {temp_directory}")
            else:
                console_print(f"[red]✗[/red] Failed to clone to temp directory - using current directory[/dim]")
        else:
            console_print(f"[dim]Skipping temp clone (not a git repository)[/dim]")
    elif mock_mode or is_json:
        # Non-interactive mode: skip temp directory prompt
        console_print(f"[dim]Non-interactive mode - skipping temp directory clone prompt[/dim]")
    else:
        # No flag provided: prompt user
        from devflow.utils.temp_directory import should_clone_to_temp, prompt_and_clone_to_temp
        if should_clone_to_temp(Path(project_path)):
            temp_dir_result = prompt_and_clone_to_temp(Path(project_path), config=config)
            if temp_dir_result:
                temp_directory, original_project_path = temp_dir_result
                # Use temp directory as project_path for this session
                project_path = temp_directory
                # Use the original repository name for working_directory
                # This ensures exports/imports show the actual repo name, not the temp directory name
                working_directory = Path(original_project_path).name
                console_print(f"[green]✓[/green] Using temporary clone: {temp_directory}")
            else:
                console_print(f"[dim]User declined temp clone or cloning failed - using current directory[/dim]")

    # Build the goal string that includes the ticket creation task
    if parent:
        full_goal = f"Create JIRA {issue_type} under {parent}: {goal}"
    else:
        full_goal = f"Create JIRA {issue_type}: {goal}"

    # Create session with session_type="ticket_creation"
    _agent_backend = resolve_agent_backend(
        cli_override=agent, config=config, model_profile=model_profile
    )
    from devflow.utils.model_provider import get_active_profile_name, get_model_for_command
    _effective_profile_name = get_active_profile_name(
        config,
        override_profile_name=model_profile,
        agent_backend=_agent_backend,
    )
    _model_id = get_model_for_command(
        config, _agent_backend, "jira_new", profile_name=_effective_profile_name, cli_model=model,
    )
    session = session_manager.create_session(
        name=name,
        goal=full_goal,
        working_directory=working_directory,
        project_path=project_path,
        branch=branch,  # Use provided branch or None for no branch
        agent_backend=_agent_backend,
        model_profile=_effective_profile_name,
        model_id=_model_id,
    )

    # Set session_type to "ticket_creation"
    session.session_type = "ticket_creation"

    # AAP-64296: Store selected workspace in session
    if selected_workspace_name:
        session.workspace_name = selected_workspace_name

    session_manager.update_session(session)

    console_print(f"\n[green]✓[/green] Created session [cyan]{name}[/cyan] (session_type: [yellow]ticket_creation[/yellow])")
    console_print(f"[dim]Goal: {full_goal}[/dim]")
    if parent:
        console_print(f"[dim]Parent: {parent}[/dim]")
    console_print(f"[dim]Working directory: {working_directory}[/dim]")
    console_print(f"[dim]No branch will be created (analysis-only mode)[/dim]\n")

    # In mock mode, create mock ticket instead of launching Claude
    if is_mock_mode():
        ticket_key = _create_mock_jira_ticket(
            session=session,
            session_manager=session_manager,
            name=name,
            issue_type=issue_type,
            parent=parent,
            goal=goal,
            config=config,
            project_path=project_path,
            affects_versions=affects_versions
        )

        # Output JSON if in JSON mode
        if is_json_mode():
            from devflow.cli.utils import serialize_session
            # After PROJ-60665, session is renamed to creation-<ticket_key>
            renamed_session_name = f"creation-{ticket_key}"
            # Get the renamed session for serialization
            renamed_session = session_manager.get_session(renamed_session_name)
            if renamed_session is None:
                # Fallback if rename failed
                renamed_session = session
                renamed_session_name = name
            output_json(
                success=True,
                data={
                    "ticket_key": ticket_key,
                    "session_name": renamed_session_name,
                    "session": serialize_session(renamed_session),
                    "issue_type": issue_type,
                    "parent": parent,
                    "goal": goal
                }
            )
        return

    # Check if we should launch Claude Code
    _agent_backend_for_id = resolve_agent_backend(
        cli_override=agent, config=config, model_profile=session.model_profile
    )
    agent_name = get_agent_display_name(_agent_backend_for_id)
    if not should_launch_claude_code(
        config=config, mock_mode=False, agent_backend=_agent_backend_for_id
    ):
        console_print(f"[yellow]⚠[/yellow] Session created but {agent_name} not launched.")
        console_print(f"  Run [cyan]daf open {name}[/cyan] to start working on it.")
        return

    # Generate a new agent session ID (agent-aware: placeholder for self-ID backends)
    from devflow.agent.factory import generate_agent_session_id
    ai_agent_session_id = generate_agent_session_id(_agent_backend_for_id)

    # Update session with Claude session ID
    # Get current branch from temp directory (or None if not a git repo)
    current_branch = GitUtils.get_current_branch(Path(temp_directory)) if temp_directory and GitUtils.is_git_repository(Path(temp_directory)) else None

    session.add_conversation(
        working_dir=working_directory,
        ai_agent_session_id=ai_agent_session_id,
        project_path=project_path,
        branch=current_branch,  # Current branch from temp directory
        temp_directory=temp_directory,
        original_project_path=original_project_path,
    )
    session.working_directory = working_directory  # Set working_directory for active_conversation lookup

    # Start time tracking
    session_manager.start_work_session(name)

    # Install cleanup before any further fallible setup work.
    setup_signal_handlers(session, session_manager, name, config)

    session_manager.update_session(session)

    # Build initial prompt with analysis-only constraints and session metadata
    # AAP-64886: Get workspace path from session instead of using default

    workspace_path = None
    if session.workspace_name and config and config.repos:
        workspace_path = get_workspace_path(config, session.workspace_name)
    elif config and config.repos and config.repos.workspaces:
        # Fallback to default if session doesn't have workspace
        workspace_path = config.repos.get_default_workspace_path()
    if headless:
        initial_prompt = _build_ticket_creation_prompt(issue_type, parent, goal, config, name, project_path=project_path, workspace=workspace_path, affects_versions=affects_versions)
    else:
        initial_prompt = "Read your daf-workflow skill and follow the Session Initialization instructions."

    # Note: daf-workflow skill is auto-loaded, no validation needed
    if not validate_daf_agents_md(session, config_loader):
        session_manager.end_work_session(name, status="paused")
        return

    # Set CS_SESSION_NAME environment variable so daf jira create can find the active session
    # This is more reliable than depending on AI_AGENT_SESSION_ID which may not be exported
    env = os.environ.copy()
    env["CS_SESSION_NAME"] = name
    env["DAF_SESSION_NAME"] = name
    env["DAF_COMMAND"] = "jira-new"
    env["DEVAIFLOW_IN_SESSION"] = "1"

    # Set GCP Vertex AI region if configured
    if config and config.gcp_vertex_region:
        env["CLOUD_ML_REGION"] = config.gcp_vertex_region

    # Launch agent with the session ID and initial prompt
    try:
        # Get agent backend from config
        from devflow.agent import create_agent_client

        agent_backend = resolve_agent_backend(
            cli_override=agent, config=config, model_profile=session.model_profile
        )
        agent_name = get_agent_display_name(agent_backend)
        agent_client = create_agent_client(agent_backend)

        # Get model provider profile if configured
        from devflow.utils.model_provider import (
            get_active_profile as get_model_profile,
            apply_model_override,
            build_env_from_profile,
        )
        model_profile = None
        if config and config.model_provider:
            model_profile = get_model_profile(
                config,
                override_profile_name=session.model_profile,
                agent_backend=agent_backend,
                command="jira_new",
            )
        model_profile = apply_model_override(model_profile, model)
        env.update(build_env_from_profile(model_profile, env))

        # AAP-64886: Get workspace path from session instead of using default
        workspace_path_for_skills = None
        if session.workspace_name and config and config.repos:
            workspace_path_for_skills = get_workspace_path(config, session.workspace_name)
        elif config and config.repos and config.repos.workspaces:
            # Fallback to default if session doesn't have workspace
            workspace_path_for_skills = config.repos.get_default_workspace_path()

        # Warn if agent does not support permission prompts
        if not agent_client.supports_permission_prompts():
            console_print(
                "\n[bold yellow]⚠  Warning:[/bold yellow] [yellow]"
                f"{agent_client.get_agent_name()} does not support permission prompts. "
                "This is a ticket-creation (analysis-only) session, but the agent "
                "may still modify files without confirmation.[/yellow]"
            )
            initial_prompt += (
                "\n\n⚠️  CRITICAL SAFETY NOTICE: Your agent backend does NOT have a "
                "permission system. All file edits and shell commands execute immediately "
                "without user confirmation. You MUST NOT write, edit, or delete any files. "
                "You MUST NOT run destructive shell commands. Only use read-only operations "
                "(read files, grep, find, git log, git diff). Violations risk unintended "
                "changes to the user's codebase."
            )

        # Debug: Print agent being executed
        console_print(f"\n[dim]Debug - Agent launch:[/dim]")
        console_print(f"[dim]  Agent backend: {agent_backend}[/dim]")
        console_print(f"[dim]  Session ID: {ai_agent_session_id}[/dim]")
        console_print(f"[dim]  Workspace path: {workspace_path_for_skills}[/dim]")
        console_print(f"[dim]  Prompt (first 100 chars): {initial_prompt[:100]}...[/dim]")
        console_print(f"[dim]  Working directory: {project_path}[/dim]")
        console_print()

        # Launch agent with snapshot/capture lifecycle
        from devflow.agent.factory import launch_and_capture
        launch_and_capture(
            agent_client, agent_backend, project_path,
            session.active_conversation,
            initial_prompt=initial_prompt,
            session_id=ai_agent_session_id,
            model_provider_profile=model_profile,
            workspace_path=workspace_path_for_skills,
            config=config,
            env=env,
            headless=headless,
            auto_approve=auto_approve,
            reasoning_effort=reasoning_effort,
            model_override=model,
            display_name=session.name,
            session=session,
        )
    finally:
        # The child agent may have captured its own ID and renamed the
        # ticket-creation session.  Reload and merge that capture before the
        # cleanup guard so signal-triggered cleanup cannot lose it.
        session_manager.index = session_manager.config_loader.load_sessions()
        current_session = sync_captured_agent_session(
            session_manager,
            session,
            name,
            _agent_backend_for_id,
        )
        if current_session is None:
            current_session = session_manager.get_session(name)
        actual_name = current_session.name if current_session else name

        if not is_cleanup_done():
            console_print(f"\n[green]✓[/green] {agent_name} session completed")

            # Check if session was renamed during execution
            # This happens when daf jira create renames from temp name to creation-PROJ-*
            if not current_session:
                # Session not found with original name - it was likely renamed
                # Find the renamed session by searching for ticket_creation sessions
                # with creation-* pattern that have the same Claude session ID
                console_print(f"[dim]Detecting renamed session...[/dim]")
                all_sessions = session_manager.list_sessions()
                # Match by Claude session ID which doesn't change during rename
                session_claude_id = (session.active_conversation.ai_agent_session_id
                                    if session.active_conversation else None)
                for s in all_sessions:
                    s_claude_id = s.active_conversation.ai_agent_session_id if s.active_conversation else None
                    if (s_claude_id and session_claude_id and
                        s_claude_id == session_claude_id and
                        s.session_type == "ticket_creation" and
                        s.name.startswith("creation-")):
                        actual_name = s.name
                        current_session = s
                        console_print(f"[dim]Session was renamed to: {actual_name}[/dim]")
                        break

            # Auto-pause: End work session when Claude Code closes
            # Catch only specific exceptions that are expected from rename failures
            try:
                session_manager.end_work_session(actual_name, status="paused")
            except ValueError as e:
                # Session name or ID mismatch - log but continue cleanup
                console_print(f"[yellow]⚠[/yellow] Could not end work session: {e}")

            console_print(f"[dim]Resume anytime with: daf open {actual_name}[/dim]")

            # Save conversation file to stable location before cleaning up temp directory
            # This is needed when temp_directory was used (stored in session metadata)
            if current_session and current_session.active_conversation and current_session.active_conversation.temp_directory:
                from devflow.cli.commands.open_command import _copy_conversation_from_temp
                _copy_conversation_from_temp(current_session, current_session.active_conversation.temp_directory)

            # Check if we should run 'daf complete' on exit
            # Import here to avoid circular dependency
            # IMPORTANT: Do NOT wrap this in a broad exception handler
            # KeyboardInterrupt and EOFError should propagate to allow proper cleanup
            # Any exceptions from _prompt_for_complete_on_exit are already handled inside that function
            from devflow.cli.commands.open_command import _prompt_for_complete_on_exit
            # Use the current session (which may be renamed) and actual name
            if current_session:
                _prompt_for_complete_on_exit(current_session, config)
            else:
                # Fallback if we couldn't find the session
                _prompt_for_complete_on_exit(session, config)




def _build_ticket_creation_prompt(
    issue_type: str,
    parent: Optional[str],
    goal: str,
    config,
    session_name: str,
    project_path: Optional[str] = None,
    workspace: Optional[str] = None,
    affects_versions: Optional[str] = None,
) -> str:
    """Build the initial prompt for ticket creation sessions.

    Args:
        issue_type: Type of JIRA issue (epic, story, task, bug)
        parent: Parent issue key (optional)
        goal: Goal/description for the ticket
        config: Configuration object
        session_name: Name of the session (unused, kept for backward compatibility)
        project_path: Unused, kept for backward compatibility
        workspace: Workspace path for skill discovery
        affects_versions: Affected version for bugs (optional)

    Returns:
        Initial prompt string with analysis-only instructions
    """
    # Get JIRA project and field defaults from config
    project = config.jira.project if config.jira.project else "PROJ"

    # Load field mappings to check if version field is required for this issue type
    field_mapper = None
    if config and config.jira and config.jira.field_mappings:
        from devflow.jira.field_mapper import JiraFieldMapper
        from devflow.jira import JiraClient
        try:
            jira_client = JiraClient()
            field_mapper = JiraFieldMapper(jira_client, config.jira.field_mappings)
        except Exception:
            # If field mapper fails, continue without it
            pass
    # Get field defaults, but filter to only REQUIRED fields for this issue type
    # This ensures optional fields (like labels) don't appear in session prompts
    all_custom_fields = config.jira.custom_field_defaults if config.jira.custom_field_defaults else {}
    all_system_fields = config.jira.system_field_defaults if config.jira.system_field_defaults else {}

    # Filter to only required fields for this issue type
    custom_fields = {}
    system_fields = {}

    if field_mapper and field_mapper.field_mappings:
        # Filter custom field defaults to only required fields
        for field_name, field_value in all_custom_fields.items():
            field_info = field_mapper.field_mappings.get(field_name)
            if field_info:
                required_for = field_info.get("required_for", [])
                if isinstance(required_for, list) and issue_type.capitalize() in required_for:
                    custom_fields[field_name] = field_value

        # Filter system field defaults to only required fields
        for field_name, field_value in all_system_fields.items():
            field_info = field_mapper.field_mappings.get(field_name)
            if field_info:
                required_for = field_info.get("required_for", [])
                if isinstance(required_for, list) and issue_type.capitalize() in required_for:
                    system_fields[field_name] = field_value
    else:
        # If no field mappings, use all defaults (fallback)
        custom_fields = all_custom_fields
        system_fields = all_system_fields

    # Build the "Work on" line based on whether parent is provided
    if parent:
        work_on_line = f"Work on: Create JIRA {issue_type} under {parent} for: {goal}"
    else:
        work_on_line = f"Work on: Create JIRA {issue_type} for: {goal}"

    prompt_parts = [
        work_on_line,
        "",
    ]

    # Load configured context files from config (non-skill files only)
    configured_files = []
    if config and config.context_files:
        configured_files = [(f.path, f.description) for f in config.context_files.files if not f.hidden]

    # Load hierarchical context files (only those that exist)
    hierarchical_files = load_hierarchical_context_files(config)

    # Discover only hierarchical + project-level skills for prompt
    # User-level and workspace-level skills are already auto-discovered by Claude Code via --add-dir
    skill_files = discover_skills(
        project_path=project_path, workspace=workspace,
        include_levels={"hierarchical", "project"},
    )

    # Combine context files (AGENTS.md/CLAUDE.md auto-read by Claude Code)
    regular_files = hierarchical_files + configured_files

    if regular_files:
        prompt_parts.append("Please start by reading the following context files if they exist:")
        for path, description in regular_files:
            prompt_parts.append(f"- {path} ({description})")

    # Add explicit skill loading section if skills are present
    if skill_files:
        prompt_parts.append("")
        prompt_parts.append("⚠️  CRITICAL: Read ALL of the following skill files before proceeding:")
        for path, description in skill_files:
            prompt_parts.append(f"- {path}")
        prompt_parts.append("")
        prompt_parts.append("These skills contain essential tool usage information and must be read completely.")

    prompt_parts.append("")

    # Build example command with all configured defaults
    example_cmd_parts = [f"daf jira create {issue_type}"]
    example_cmd_parts.append('--summary "..."')

    if parent:
        example_cmd_parts.append(f'--parent {parent}')

    # If affects_versions is required for this issue type, add to example command
    # Check field_mappings['affects_version/s']['required_for'] to see if issue_type is listed
    from devflow.jira.utils import is_version_field_required
    if is_version_field_required(field_mapper, issue_type=issue_type.capitalize()):
        # Use the provided affects_versions or show placeholder
        affected_ver = affects_versions if affects_versions else "VERSION"
        example_cmd_parts.append(f'--affects-versions "{affected_ver}"')

    # Add system field defaults (components, labels, etc.)
    if system_fields:
        if "components" in system_fields and system_fields["components"]:
            # components can be a list
            components = system_fields["components"]
            if isinstance(components, list):
                example_cmd_parts.append(f'--components {" ".join(components)}')
            else:
                example_cmd_parts.append(f'--components {components}')

        if "labels" in system_fields and system_fields["labels"]:
            labels = system_fields["labels"]
            if isinstance(labels, list):
                example_cmd_parts.append(f'--labels {" ".join(labels)}')
            else:
                example_cmd_parts.append(f'--labels {labels}')

    # Add description and acceptance criteria
    example_cmd_parts.append('--description "<your analysis here>"')
    example_cmd_parts.append('--field acceptance_criteria="..."')

    # Add custom field defaults (workstream, etc.)
    for key, value in custom_fields.items():
        example_cmd_parts.append(f'--field {key}="{value}"')

    example_command = " \\\n  ".join(example_cmd_parts)

    # Build instruction strings
    parent_instruction = f"4. IMPORTANT: Link to parent using --parent {parent}" if parent else "4. (Optional) Link to a parent epic using --parent EPIC-KEY if desired"

    # Add affects_versions note if required for this issue type
    # Check field_mappings['affects_version/s']['required_for'] to see if issue_type is listed
    if is_version_field_required(field_mapper, issue_type=issue_type.capitalize()):
        affected_version_note = f"IMPORTANT: For {issue_type}s, you MUST specify --affects-versions with the version affected."
    else:
        affected_version_note = None

    parent_note = "Note: The --parent parameter automatically maps to the appropriate JIRA parent field based on your configuration."

    # Build defaults summary for instruction line
    defaults_parts = []
    if custom_fields:
        custom_parts = [f"{k}={v}" for k, v in custom_fields.items()]
        defaults_parts.append(f"custom fields: {', '.join(custom_parts)}")
    if system_fields:
        system_parts = [f"{k}={v}" for k, v in system_fields.items() if v]
        if system_parts:
            defaults_parts.append(f"system fields: {', '.join(system_parts)}")
    defaults_str = "; ".join(defaults_parts) if defaults_parts else "no defaults configured"

    prompt_parts.extend([
        "⚠️  IMPORTANT CONSTRAINTS:",
        "   • This is an ANALYSIS-ONLY session for issue tracker ticket creation",
        "   • DO NOT modify any code or create/checkout git branches",
        "   • DO NOT make any file changes - only READ and ANALYZE",
        "   • Focus on understanding the codebase to write a good issue tracker ticket",
        "",
        "Your task:",
        f"1. Analyze the codebase to understand how to implement: {goal}",
        "2. Read relevant files, search for patterns, understand the architecture",
        f"3. Create the JIRA {issue_type} using 'daf jira create' (this session uses JIRA backend)",
        parent_instruction,
        f"5. Use project: {project}; configured defaults: {defaults_str}",
        "6. Include detailed description and acceptance criteria based on your analysis",
        "",
    ])

    prompt_parts.extend([
        "⚠️  CRITICAL: Read the daf-jira skill to understand the correct command syntax for creating JIRA issues.",
        "",
        parent_note,
    ])

    if affected_version_note:
        prompt_parts.append(affected_version_note)

    prompt_parts.extend([
        "",
        "After you create the ticket, the session will be automatically renamed to 'creation-<ticket_key>'",
        "for easy identification. Users can reopen with: daf open creation-<ticket_key>",
        "",
        "Remember: This is READ-ONLY analysis. Do not modify any files.",
    ])

    return "\n".join(prompt_parts)


def _build_multiproject_ticket_creation_prompt(
    issue_type: str,
    goal: str,
    config,
    name: str,
    project_paths: list[str],
    workspace: str,
    parent: Optional[str] = None,
    affects_versions: Optional[str] = None,
) -> str:
    """Build initial prompt for multi-project JIRA ticket creation (Issue #179).

    Similar to _build_ticket_creation_prompt but for multiple projects.

    Args:
        issue_type: JIRA issue type (bug, story, etc.)
        goal: Goal/description
        config: Configuration object
        name: Session name
        project_paths: List of full project paths
        workspace: Workspace path
        parent: Optional parent issue key
        affects_versions: Optional affected versions

    Returns:
        Initial prompt string for Claude
    """
    project_names = [Path(p).name for p in project_paths]
    projects_list = "\n".join([f"  • {name}" for name in project_names])

    # Get JIRA configuration
    project = config.jira.project if config.jira else "UNKNOWN"

    # Build defaults string
    defaults = []
    if config.jira and config.jira.custom_field_defaults:
        for field, value in config.jira.custom_field_defaults.items():
            if value:
                defaults.append(f"{field}={value}")
    defaults_str = ", ".join(defaults) if defaults else "none configured"

    # Build parent note
    parent_note = f"Use parent epic: {parent}" if parent else "Parent epic will be specified by you based on project structure"

    # Build affected version note
    affected_version_note = ""
    if affects_versions:
        affected_version_note = f"Use affected version: {affects_versions}"

    # Build example command
    example_command = f'daf jira create {issue_type} --summary "..." --parent {parent or "PROJ-XXX"} --description "..." --field acceptance_criteria="..."'

    prompt_parts = [
        f"Work on daf session: {name}",
        "",
        f"This is a MULTI-PROJECT ticket creation session for analyzing {len(project_paths)} repositories:",
        projects_list,
        "",
        "⚠️  CRITICAL CONSTRAINTS:",
        "• This is a READ-ONLY analysis session",
        "• Do NOT modify any code or files in any project",
        "• Do NOT create git commits or checkout branches",
        "• ONLY analyze the codebases to inform ticket creation",
        "",
        f"Your task: Analyze all {len(project_paths)} projects and create a comprehensive JIRA {issue_type}",
        "",
        f"User's goal: {goal}",
        "",
        "Steps to complete this task:",
        f"1. Analyze ALL {len(project_paths)} projects to understand:",
        "   • Current architecture and implementation across projects",
        "   • How the projects interact (APIs, shared code, dependencies)",
        "   • Relevant code patterns and conventions",
        "   • Potential impact areas in each project",
        "2. Identify what needs to be implemented/fixed across all projects",
        "3. Determine clear, testable acceptance criteria considering all projects",
        "4. Create the JIRA ticket with your analysis",
        f"5. Use project: {project}; configured defaults: {defaults_str}",
        "6. Include detailed description and acceptance criteria based on cross-project analysis",
        "",
        "⚠️  CRITICAL: Read the daf-jira skill to understand the correct command syntax for creating JIRA issues.",
        "",
        parent_note,
    ]

    if affected_version_note:
        prompt_parts.append(affected_version_note)

    prompt_parts.extend([
        "",
        "After you create the ticket, the session will be automatically renamed to 'creation-<ticket_key>'",
        "for easy identification. Users can reopen with: daf open creation-<ticket_key>",
        "",
        f"Remember: This is READ-ONLY analysis across {len(project_paths)} projects. Do not modify any files.",
    ])

    return "\n".join(prompt_parts)


def _create_multi_project_jira_session(
    config,
    config_loader,
    name: str,
    goal: str,
    issue_type: str,
    parent: Optional[str],
    project_paths: list[str],
    workspace: Optional[str],
    selected_workspace_name: str,
    affects_versions: Optional[str] = None,
    agent: Optional[str] = None,
    model_profile: Optional[str] = None,
    model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    headless: bool = False,
    auto_approve: bool = False,
) -> None:
    """Create a multi-project ticket creation session for JIRA (Issue #179).

    Args:
        config: Configuration object
        config_loader: ConfigLoader instance
        name: Session name
        goal: Session goal
        issue_type: JIRA issue type (bug, story, etc.)
        parent: Parent issue key
        project_paths: List of full paths to selected projects
        workspace: Workspace flag
        selected_workspace_name: Selected workspace name
        affects_versions: Optional affected versions
        agent: AI agent backend override
        model_profile: Model provider profile override
        model: Session model override
        reasoning_effort: Agent reasoning effort override
        headless: Run the agent non-interactively
        auto_approve: Skip agent permission prompts
    """
    from devflow.cli.commands.ticket_creation_multiproject import create_multi_project_ticket_creation_session

    from devflow.session.manager import SessionManager

    # Build the goal string that includes the ticket creation task
    if parent:
        full_goal = f"Create JIRA {issue_type} under {parent}: {goal}"
    else:
        full_goal = f"Create JIRA {issue_type}: {goal}"

    # Get workspace path
    workspace_path = get_workspace_path(config, selected_workspace_name)
    if not workspace_path:
        console_print(f"[red]✗[/red] Could not find workspace path")
        return

    # Create session manager
    session_manager = SessionManager(config_loader=config_loader)

    # Create multi-project ticket creation session
    session, ai_agent_session_id = create_multi_project_ticket_creation_session(
        session_manager=session_manager,
        config=config,
        name=name,
        goal=full_goal,
        project_paths=project_paths,
        workspace_path=workspace_path,
        selected_workspace_name=selected_workspace_name,
        session_type="ticket_creation",
        issue_type=issue_type,
        agent=agent,
        model_profile=model_profile,
        model=model,
        command="jira_new",
    )

    # The multi-project helper starts tracking when auto_start is enabled.
    # Install cleanup before any agent work so normal and signal exits close
    # that interval just like the single-project path.
    setup_signal_handlers(session, session_manager, name, config)

    # Check if we should launch Claude Code
    _agent_backend_for_id = resolve_agent_backend(config=config, session=session)
    agent_name = get_agent_display_name(_agent_backend_for_id)
    if not should_launch_claude_code(
        config=config, mock_mode=False, agent_backend=_agent_backend_for_id
    ):
        console_print(f"[yellow]⚠[/yellow] Session created but {agent_name} not launched.")
        console_print(f"  Run [cyan]daf open {name}[/cyan] to start working on it.")
        return

    # Build initial prompt for multi-project ticket creation
    project_names = [Path(p).name for p in project_paths]
    project_paths_str = "\n".join([f"  • {Path(p).name}: {p}" for p in project_paths])

    # Generate multi-project ticket creation prompt
    initial_prompt = _build_multiproject_ticket_creation_prompt(
        issue_type=issue_type,
        goal=goal,
        config=config,
        name=name,
        project_paths=project_paths,
        workspace=workspace_path,
        parent=parent,
        affects_versions=affects_versions,
    )

    # Use the first project as the primary working directory for the selected agent
    primary_project_path = project_paths[0]

    agent_backend = resolve_agent_backend(config=config, session=session)
    launch_error = None
    try:
        from devflow.agent import create_agent_client
        from devflow.agent.factory import launch_and_capture
        from devflow.utils.model_provider import (
            apply_model_override,
            build_env_from_profile,
            get_active_profile,
        )

        agent_client = create_agent_client(agent_backend)
        resolved_profile = get_active_profile(
            config,
            override_profile_name=session.model_profile,
            agent_backend=agent_backend,
            command="jira_new",
        )
        resolved_profile = apply_model_override(resolved_profile, model)
        env = build_env_from_profile(resolved_profile)
        env.update({
            "CS_SESSION_NAME": name,
            "DAF_SESSION_NAME": name,
            "DAF_COMMAND": "jira-new",
            "DEVAIFLOW_IN_SESSION": "1",
        })
        launch_and_capture(
            agent_client,
            agent_backend,
            primary_project_path,
            session.active_conversation,
            initial_prompt=initial_prompt,
            session_id=ai_agent_session_id,
            model_provider_profile=resolved_profile,
            workspace_path=workspace_path,
            config=config,
            env=env,
            headless=headless,
            auto_approve=auto_approve,
            reasoning_effort=reasoning_effort,
            model_override=model,
            display_name=session.name,
            session=session,
        )
    except Exception as error:
        launch_error = error
        console_print(f"\n[red]Error launching {agent_name}:[/red] {error}")
    finally:
        session_manager.index = session_manager.config_loader.load_sessions()
        current_session = sync_captured_agent_session(
            session_manager,
            session,
            name,
            agent_backend,
        )
        if launch_error is not None:
            if current_session is None:
                current_session = session_manager.get_session(name) or session
        if current_session is None:
            current_session = session_manager.get_session(name) or session
        session_manager.end_work_session(current_session.name, status="paused")
