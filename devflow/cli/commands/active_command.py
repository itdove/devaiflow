"""Implementation of 'daf active' command."""

from datetime import datetime
from typing import Dict, Any, Optional
from rich.console import Console
from rich.panel import Panel

from devflow.agent import create_agent_client, get_agent_display_name
from devflow.agent.factory import resolve_agent_backend
from devflow.cli.utils import get_active_conversation, output_json as json_output, serialize_session
from devflow.config.loader import ConfigLoader
from devflow.session.manager import SessionManager

console = Console()


def _get_token_usage(
    session_id: str,
    project_path: str,
    agent_backend: str
) -> Optional[Dict[str, Any]]:
    """Get token usage statistics for a conversation.

    Args:
        session_id: AI agent session ID
        project_path: Project path
        agent_backend: Agent backend name

    Returns:
        Token usage dict or None if not available
    """
    try:
        agent = create_agent_client(agent_backend)
        return agent.extract_token_usage(session_id, project_path)
    except Exception:
        return None


def show_active(output_json: bool = False) -> None:
    """Show currently active AI agent conversation.

    Detects the active conversation via AI_AGENT_SESSION_ID environment variable
    and displays session and conversation details.

    Args:
        output_json: Output in JSON format (default: False)
    """
    config_loader = ConfigLoader()
    config = config_loader.load_config()
    session_manager = SessionManager(config_loader)

    # Get active conversation
    active_result = get_active_conversation(session_manager)

    if active_result is None:
        if output_json:
            # Get recent conversations for JSON output
            recent_data = _get_recent_conversations_data(session_manager)
            json_output(
                success=True,
                data={
                    "active_conversation": None,
                    "recent_conversations": recent_data
                }
            )
        else:
            # No active conversation - show recent conversations
            console.print("\n[yellow]No active conversation[/yellow]\n")
            _show_recent_conversations(session_manager)
        return

    session, conversation, working_dir = active_result

    # Calculate current work session time
    current_work_seconds = 0
    if session.time_tracking_state in {"running", "active"} and session.work_sessions:
        last_work_session = session.work_sessions[-1]
        if last_work_session.end is None:
            current_work_seconds = (datetime.now() - last_work_session.start).total_seconds()

    hours = int(current_work_seconds // 3600)
    minutes = int((current_work_seconds % 3600) // 60)
    current_work_time = f"{hours}h {minutes}m"

    # Format project path display (only for single-project conversations)
    workspace = config.repos.get_default_workspace_path() if config else None
    project_path = None
    if not conversation.is_multi_project:
        try:
            project_path = conversation.get_project_path(workspace)
        except ValueError:
            # Handle missing project path gracefully
            project_path = None

    # JSON output mode
    if output_json:
        other_conversations = []
        if len(session.conversations) > 1:
            for wd, conv in session.conversations.items():
                if wd != working_dir:
                    # Access active_session
                    active = conv.active_session
                    other_conversations.append({
                        "working_directory": wd,
                        "branch": active.branch,
                        "project_path": active.project_path,
                        "ai_agent_session_id": active.ai_agent_session_id
                    })

        # Get token usage if available
        token_usage = None
        if conversation.project_path and conversation.ai_agent_session_id:
            agent_backend = resolve_agent_backend(config=config)
            token_usage = _get_token_usage(
                conversation.ai_agent_session_id,
                conversation.project_path,
                agent_backend
            )

        # Build active conversation data
        active_data = {
            "session_name": session.name,
            "issue_key": session.issue_key,
            "working_directory": working_dir,
            "goal": session.goal,
            "status": session.status,
            "ai_agent_session_id": conversation.ai_agent_session_id,
            "current_work_time_seconds": int(current_work_seconds),
            "current_work_time_hours": hours,
            "current_work_time_minutes": minutes,
            "time_tracking_state": session.time_tracking_state,
            "other_conversations": other_conversations,
            "token_usage": token_usage
        }

        # Add multi-project or single-project specific fields
        if conversation.is_multi_project and conversation.projects:
            active_data["is_multi_project"] = True
            active_data["workspace_path"] = conversation.workspace_path
            active_data["projects"] = [
                {
                    "name": proj_name,
                    "path": proj_info.project_path,
                    "branch": proj_info.branch
                }
                for proj_name, proj_info in conversation.projects.items()
            ]
        else:
            active_data["is_multi_project"] = False
            active_data["project_path"] = project_path
            active_data["branch"] = conversation.branch

        json_output(
            success=True,
            data={
                "active_conversation": active_data
            }
        )
        return

    # Rich formatted output
    # Get token usage for display
    token_usage_display = None
    if conversation.project_path and conversation.ai_agent_session_id:
        agent_backend = resolve_agent_backend(config=config)
        token_usage_display = _get_token_usage(
            conversation.ai_agent_session_id,
            conversation.project_path,
            agent_backend
        )

    # Build the active conversation display
    lines = [
        f"[bold]DAF Session:[/bold] {session.name}",
    ]

    # Add issue key if present
    if session.issue_key:
        lines.append(f"[bold]JIRA:[/bold] {session.issue_key}")

    # Handle multi-project sessions differently
    if conversation.is_multi_project and conversation.projects:
        lines.append(f"[bold]Type:[/bold] Multi-project ({len(conversation.projects)} projects)")
        lines.append(f"[bold]Workspace:[/bold] {conversation.workspace_path}")
        lines.append(f"[bold]Goal:[/bold] {session.goal or 'N/A'}")
        lines.append(f"[bold]Time (this work session):[/bold] {current_work_time}")
        lines.append(f"[bold]Status:[/bold] {session.status}")

        # Add token usage if available
        if token_usage_display:
            total_tokens = token_usage_display["total_tokens"]
            lines.append(f"[bold]Tokens:[/bold] {total_tokens:,}")

        lines.append("")
        lines.append(f"[bold]Projects in this session:[/bold]")
        for proj_name, proj_info in conversation.projects.items():
            lines.append(f"  • [cyan]{proj_name}[/cyan] (branch: {proj_info.branch})")
    else:
        # Single-project conversation
        lines.append(f"[bold]Conversation:[/bold] ({working_dir})")
        if project_path:
            lines.append(f"[bold]Project:[/bold] {project_path}")
        lines.append(f"[bold]Goal:[/bold] {session.goal or 'N/A'}")
        lines.append(f"[bold]Branch:[/bold] {conversation.branch}")
        lines.append(f"[bold]Time (this work session):[/bold] {current_work_time}")
        lines.append(f"[bold]Status:[/bold] {session.status}")

        # Add token usage if available
        if token_usage_display:
            total_tokens = token_usage_display["total_tokens"]
            lines.append(f"[bold]Tokens:[/bold] {total_tokens:,}")

        # Show other conversations if this session has multiple conversations
        if len(session.conversations) > 1:
            other_convos = [
                (wd, conv) for wd, conv in session.conversations.items()
                if wd != working_dir
            ]
            lines.append("")
            lines.append(f"[bold]Other conversations in this session:[/bold]")
            for other_wd, other_conv in other_convos:
                lines.append(f"  • {other_wd} (branch: {other_conv.active_session.branch})")

    panel_content = "\n".join(lines)
    panel = Panel(
        panel_content,
        title="▶ Currently Active Conversation",
        border_style="green",
        padding=(1, 2),
    )

    agent_backend = resolve_agent_backend(config=config)
    agent_name = get_agent_display_name(agent_backend)

    console.print()
    console.print(panel)
    console.print()
    console.print(f"[dim]To pause: Exit {agent_name}[/dim]")
    console.print(f"[dim]To switch: daf open {session.name} (and select different conversation)[/dim]")
    console.print()


def _get_recent_conversations_data(session_manager: SessionManager) -> list:
    """Get recent conversations data for JSON output.

    Args:
        session_manager: SessionManager instance

    Returns:
        List of recent conversation dictionaries
    """
    all_sessions = session_manager.list_sessions()
    recent_conversations = []
    for session in all_sessions[:5]:
        for working_dir, conversation in session.conversations.items():
            recent_conversations.append((session, conversation, working_dir))

    recent_conversations.sort(key=lambda x: x[1].active_session.last_active, reverse=True)

    result = []
    for session, conversation, working_dir in recent_conversations[:5]:
        time_diff = datetime.now() - conversation.active_session.last_active
        seconds_ago = int(time_diff.total_seconds())

        result.append({
            "session_name": session.name,
            "issue_key": session.issue_key,
            "working_directory": working_dir,
            "branch": conversation.active_session.branch,
            "last_active": conversation.active_session.last_active.isoformat(),
            "seconds_ago": seconds_ago
        })

    return result


def _show_recent_conversations(session_manager: SessionManager) -> None:
    """Show recent conversations when no active conversation.

    Args:
        session_manager: SessionManager instance
    """
    # Get all sessions sorted by last_active
    all_sessions = session_manager.list_sessions()

    # Get recent conversations from last 3 sessions
    recent_conversations = []
    for session in all_sessions[:5]:  # Check last 5 sessions
        for working_dir, conversation in session.conversations.items():
            recent_conversations.append((session, conversation, working_dir))

    # Sort by conversation.active_session.last_active
    recent_conversations.sort(key=lambda x: x[1].active_session.last_active, reverse=True)

    if not recent_conversations:
        console.print("[dim]No recent conversations[/dim]")
        console.print("[dim]Use 'daf new' or 'daf open' to start a session[/dim]")
        return

    console.print("[bold]Recent conversations:[/bold]\n")

    # Show up to 5 recent conversations
    for session, conversation, working_dir in recent_conversations[:5]:
        # Calculate time since last active
        time_diff = datetime.now() - conversation.active_session.last_active
        hours_ago = int(time_diff.total_seconds() // 3600)
        minutes_ago = int((time_diff.total_seconds() % 3600) // 60)

        if hours_ago > 0:
            time_ago = f"{hours_ago}h ago"
        elif minutes_ago > 0:
            time_ago = f"{minutes_ago}m ago"
        else:
            time_ago = "just now"

        issue_display = f" ({session.issue_key})" if session.issue_key else ""
        console.print(
            f"  {session.name}{issue_display} ({working_dir}) - paused {time_ago}"
        )

    console.print()
    console.print("[dim]To resume: daf open <name>[/dim]")
