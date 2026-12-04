"""Session management for Claude Code sessions."""

from datetime import datetime
from typing import Dict, List, Optional

from devflow.config.loader import ConfigLoader
from devflow.config.models import Session, SessionIndex, WorkSession
from devflow.storage import FileBackend, SessionFilters, StorageBackend
from devflow.utils import get_current_user


class SessionManager:
    """Manage Claude Code sessions."""

    def __init__(
        self,
        config_loader: Optional[ConfigLoader] = None,
        storage: Optional[StorageBackend] = None,
    ):
        """Initialize the session manager.

        Args:
            config_loader: ConfigLoader instance. Defaults to new instance.
            storage: StorageBackend instance. Defaults to FileBackend.
        """
        self.config_loader = config_loader or ConfigLoader()

        # Initialize storage backend
        self.storage: StorageBackend
        if storage is None:
            # Default to FileBackend
            self.storage = FileBackend(
                sessions_dir=self.config_loader.sessions_dir,
                sessions_file=self.config_loader.sessions_file,
            )
        else:
            self.storage = storage

        # Load sessions from storage
        self.index = self.storage.load_index()

        # Track which sessions have been modified in this instance
        # This includes creates, updates, and deletes
        # Format: {session_name: True}
        self._modified_sessions: Dict[str, bool] = {}

    def create_session(
        self,
        name: str,
        goal: str,
        working_directory: Optional[str] = None,
        project_path: Optional[str] = None,
        branch: Optional[str] = None,
        ai_agent_session_id: Optional[str] = None,
        issue_key: Optional[str] = None,
        model_profile: Optional[str] = None,
        agent_backend: Optional[str] = None,
        model_id: Optional[str] = None,
    ) -> Session:
        """Create a new session.

        Args:
            name: Session name (primary identifier)
            goal: Session goal/description
            working_directory: Working directory name
            project_path: Full path to project
            branch: Git branch name
            ai_agent_session_id: Claude Code session UUID
            issue_key: Optional issue tracker key
            model_profile: Optional model provider profile override (e.g., "vertex", "llama-cpp")
            agent_backend: Optional AI agent backend used for this session (e.g., "claude", "opencode")
            model_id: Optional actual model ID (e.g., "claude-opus-4-6", "claude-sonnet-5")

        Returns:
            Created Session object
        """
        session = Session(
            name=name,
            issue_key=issue_key,
            goal=goal,
            working_directory=working_directory,
            status="created",
            model_profile=model_profile,
            agent_backend=agent_backend,
            model_id=model_id,
        )

        # Create initial conversation if we have the required info (NEW in PROJ-59791)
        if working_directory and project_path and ai_agent_session_id:
            config = self.config_loader.load_config()
            workspace = config.repos.get_default_workspace_path() if config and config.repos else None

            session.add_conversation(
                working_dir=working_directory,
                ai_agent_session_id=ai_agent_session_id,
                project_path=project_path,
                branch=branch or "main",
                workspace=workspace,
            )

        # Auto-start time tracking if configured
        config = self.config_loader.load_config()
        if config and hasattr(config, 'time_tracking') and config.time_tracking and hasattr(config.time_tracking, 'auto_start') and config.time_tracking.auto_start:
            from devflow.config.models import WorkSession
            session.work_sessions.append(WorkSession(start=datetime.now()))
            session.time_tracking_state = "running"

        # Audit log: Track model provider usage for compliance
        self._audit_log_session_creation(session)

        self.index.add_session(session)
        self._mark_modified(session)
        self._save_index()
        self._save_session_metadata(session)

        return session

    def get_session(self, identifier: str) -> Optional[Session]:
        """Get a session by name or issue key.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key

        Returns:
            Session object if found, None otherwise
        """
        return self.index.get_session(identifier)

    def update_session(self, session: Session) -> None:
        """Update an existing session.

        Args:
            session: Session object to update
        """
        session.last_active = datetime.now()

        # Find and update the session
        # IMPORTANT: We search by name first, then across all sessions because
        # the session.name might be stale (if session was renamed but caller still
        # has old session object). We must use the ACTUAL name from the index.
        actual_name = None

        # First, try to find by exact name match (fastest path)
        if session.name in self.index.sessions:
            self.index.sessions[session.name] = session
            actual_name = session.name
        else:
            # If not found by name, search all sessions by conversations or issue_key
            for session_name, s in self.index.sessions.items():
                # Use conversations to match - they're unique per session
                conv_match = (
                    set(s.conversations.keys()) == set(session.conversations.keys())
                    if s.conversations and session.conversations
                    else False
                )
                # Also check issue key if both have it
                issue_match = (s.issue_key == session.issue_key) if (s.issue_key and session.issue_key) else False

                # Match requires: same conversations OR same issue_key
                if conv_match or issue_match:
                    self.index.sessions[session_name] = session
                    actual_name = session_name
                    break

        if actual_name:
            # Use the actual name from index, not session.name which might be stale
            self._mark_session_modified_by_name(actual_name)
            self._save_index()
            # Get the updated session from index to ensure we have the correct name
            updated_session = self.index.sessions[actual_name]
            self._save_session_metadata(updated_session)

    def save_session(self, session: Session) -> None:
        """Save an existing session.

        This compatibility alias preserves the session-manager API used by the
        session editor and older integrations while routing all updates through
        the canonical update path.

        Args:
            session: Session object to save.
        """
        self.update_session(session)

    def delete_session(self, identifier: str) -> None:
        """Delete a session.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key
        """
        # Find the session name that will be affected
        session_name = self._find_session_name(identifier)

        self.index.remove_session(identifier)

        # Mark the session as modified if deletion occurred
        if session_name:
            self._mark_session_modified_by_name(session_name)

        self._save_index()

    def _find_session_name(self, identifier: str) -> Optional[str]:
        """Find the session name for an identifier.

        Args:
            identifier: Session name or issue tracker key

        Returns:
            Session name if found, None otherwise
        """
        # Check if identifier is directly a session name
        if identifier in self.index.sessions:
            return identifier

        # Search for issue key match
        for name, session in self.index.sessions.items():
            if session.issue_key == identifier:
                return name

        return None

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
            List of Session objects
        """
        filters = SessionFilters(
            status=status,
            working_directory=working_directory,
            issue_metadata_filters=issue_metadata_filters or {},
            issue_status=issue_status,
            since=since,
            before=before,
        )
        return self.storage.list_sessions(self.index, filters)

    def get_active_session_for_project(
        self,
        project_path: str,
        workspace_name: Optional[str] = None
    ) -> Optional[Session]:
        """Check if there's an active session for the given project and workspace.

        AAP-63377: Updated to support workspace-aware concurrent session checking.
        This allows concurrent sessions on the same project in different workspaces
        while preventing conflicts within the same workspace.

        Args:
            project_path: Full path to the project directory
            workspace_name: Optional workspace name to check (AAP-63377)

        Returns:
            Active Session object if found, None otherwise

        Examples:
            >>> # Check for any active session in project (workspace-agnostic)
            >>> mgr.get_active_session_for_project("/path/to/repo")
            <Session name='session-a' workspace_name=None>

            >>> # Check for active session in specific workspace
            >>> mgr.get_active_session_for_project("/path/to/repo", "feat-caching")
            <Session name='session-a' workspace_name='feat-caching'>

            >>> # Different workspace - returns None (no conflict)
            >>> mgr.get_active_session_for_project("/path/to/repo", "product-a")
            None
        """
        # Iterate through all sessions to find active ones with matching criteria
        for session in self.index.sessions.values():
            if session.status == "in_progress":
                # AAP-63377: Check workspace match (if workspace_name is provided)
                if workspace_name is not None and session.workspace_name != workspace_name:
                    # Different workspace - skip this session (no conflict)
                    continue

                # Check if any conversation in this session matches the project_path
                for conversation in session.conversations.values():
                    # Check all sessions (active + archived) in this Conversation
                    for conv_ctx in conversation.get_all_sessions():
                        if conv_ctx.project_path == project_path:
                            return session
        return None

    def start_work_session(self, identifier: str) -> None:
        """Start a new work session for time tracking.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key
        """
        session = self.get_session(identifier)
        if not session:
            raise ValueError(f"Session {identifier} not found")

        # End any existing active work session
        if session.work_sessions and session.work_sessions[-1].end is None:
            self.end_work_session(identifier)

        # Start new work session with current user
        work_session = WorkSession(
            start=datetime.now(),
            user=get_current_user()
        )
        session.work_sessions.append(work_session)
        session.time_tracking_state = "active"

        # Update session status to in_progress when starting work
        if session.status == "created":
            session.status = "in_progress"

        if session.started is None:
            session.started = datetime.now()

        self.update_session(session)

    def end_work_session(self, identifier: str, status: Optional[str] = None) -> Optional[Session]:
        """End open work intervals and persist their duration.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key
            status: Optional session status to persist atomically with the
                tracking update. Agent exit paths use ``"paused"`` so a
                status write cannot succeed while the work interval remains
                open.

        Returns:
            The updated session, or ``None`` when no interval was open and no
            status update was requested.
        """
        session = self.get_session(identifier)
        if not session:
            raise ValueError(f"Session {identifier} not found")

        had_open_interval = False
        for work_session in session.work_sessions:
            if work_session.end is None:
                work_session.close()
                had_open_interval = True

        status_changed = status is not None and session.status != status
        if status is not None:
            session.status = status

        state_changed = session.time_tracking_state != "paused"
        if had_open_interval or status_changed or state_changed:
            session.time_tracking_state = "paused"
            self.update_session(session)

        return session if had_open_interval or status_changed or state_changed else None

    def add_note(self, identifier: str, note: str) -> None:
        """Add a note to a session.

        Smart lookup: tries session name first, then issue key.

        Args:
            identifier: Session name or issue tracker key
            note: Note text
        """
        session = self.get_session(identifier)
        if not session:
            raise ValueError(f"Session {identifier} not found")

        # Delegate to storage backend
        self.storage.add_note(session, note)

        self.update_session(session)

    def _mark_modified(self, session: Session) -> None:
        """Mark a session's group as modified for read-modify-write tracking.

        Args:
            session: Session that was modified
        """
        self._modified_sessions[session.name] = True

    def _mark_session_modified_by_name(self, session_name: str) -> None:
        """Mark a session as modified by name (for deletions or bulk operations).

        Args:
            session_name: Name of the session that was modified
        """
        self._modified_sessions[session_name] = True

    def _save_index(self) -> None:
        """Save the session index to disk using read-modify-write pattern.

        This method implements a read-modify-write pattern to prevent data loss
        from concurrent updates:

        1. Re-read current sessions.json from disk
        2. Merge only modified sessions into fresh state
        3. Write merged result atomically

        This ensures concurrent processes don't overwrite each other's changes.
        Only sessions that were modified in this SessionManager instance
        are updated; all other sessions are preserved from disk.
        """
        # If no groups were modified, no need to save
        if not self._modified_sessions:
            return

        # STEP 1: Re-read current state from disk
        fresh_index = self.storage.load_index()

        # STEP 2: Merge our modified sessions into fresh state
        for session_name in self._modified_sessions.keys():
            # Replace session with our version
            if session_name in self.index.sessions:
                # Session exists in our index - copy it to fresh index
                fresh_index.sessions[session_name] = self.index.sessions[session_name]
            else:
                # Session was deleted in our index - remove from fresh index
                if session_name in fresh_index.sessions:
                    del fresh_index.sessions[session_name]

        # STEP 3: Write merged result to disk (delegate to storage - PROJ-61112)
        self.storage.save_index(fresh_index)

        # Update our in-memory index: preserve modified sessions, update unmodified ones
        for session_name, session in fresh_index.sessions.items():
            if session_name not in self._modified_sessions:
                # This session wasn't modified by us - update from disk
                self.index.sessions[session_name] = session

        # Remove sessions that were deleted on disk but we didn't modify
        sessions_to_remove = []
        for session_name in self.index.sessions.keys():
            if session_name not in fresh_index.sessions and session_name not in self._modified_sessions:
                sessions_to_remove.append(session_name)
        for session_name in sessions_to_remove:
            del self.index.sessions[session_name]

        # Clear modified sessions tracker after successful save
        self._modified_sessions.clear()

    def _audit_log_session_creation(self, session: Session) -> None:
        """Audit log session creation with model provider details.

        Args:
            session: Session object being created
        """
        from devflow.utils.audit_log import log_model_provider_usage
        from devflow.utils.model_provider import get_active_profile, get_profile_display_name

        # Load configuration to determine model provider usage
        config = self.config_loader.load_config()
        if not config:
            return

        # Get active model provider profile (respects session.model_profile override)
        profile = get_active_profile(config, override_profile_name=session.model_profile)

        # Determine enforcement source
        enforcement_source = None
        enterprise_config = self.config_loader._load_enterprise_config()
        team_config = self.config_loader._load_team_config()

        if enterprise_config and enterprise_config.model_provider:
            enforcement_source = "enterprise"
        elif team_config and team_config.model_provider:
            enforcement_source = "team"

        # Extract profile details for logging
        profile_name = session.model_profile or (config.model_provider.default_profile if config.model_provider else None) or "anthropic"
        model_name = profile.get("model_name") if profile else None
        base_url = profile.get("base_url") if profile else None
        use_vertex = profile.get("use_vertex", False) if profile else False
        vertex_region = profile.get("vertex_region") if profile else None

        # Extract cost tracking details
        cost_per_million_input_tokens = profile.get("cost_per_million_input_tokens") if profile else None
        cost_per_million_output_tokens = profile.get("cost_per_million_output_tokens") if profile else None
        cost_center = profile.get("cost_center") if profile else None

        # Log the event
        log_model_provider_usage(
            event_type="session_created",
            session_name=session.name,
            profile_name=profile_name,
            enforcement_source=enforcement_source,
            model_name=model_name,
            base_url=base_url,
            use_vertex=use_vertex,
            vertex_region=vertex_region,
            cost_per_million_input_tokens=cost_per_million_input_tokens,
            cost_per_million_output_tokens=cost_per_million_output_tokens,
            cost_center=cost_center,
            additional_data={
                "issue_key": session.issue_key,
                "goal": session.goal,
                "working_directory": session.working_directory,
            }
        )

    def _save_session_metadata(self, session: Session) -> None:
        """Save session metadata to session directory.

        Args:
            session: Session object to save
        """
        # Delegate to storage backend
        self.storage.save_session_metadata(session)

    def rename_session(self, old_name: str, new_name: str) -> None:
        """Rename a session and its directory.

        Args:
            old_name: Current session name
            new_name: New session name

        Raises:
            ValueError: If old session doesn't exist or new name already exists
        """
        # Validate old session exists
        if old_name not in self.index.sessions:
            raise ValueError(f"Session '{old_name}' not found")

        # Validate new name is available
        if new_name in self.index.sessions:
            raise ValueError(f"Session '{new_name}' already exists")

        # Get session
        session = self.index.sessions[old_name]

        # Update name in session
        session.name = new_name

        # Update index (move to new key)
        self.index.sessions[new_name] = session
        del self.index.sessions[old_name]

        # Mark both sessions as modified 
        # We MUST mark old_name as modified so _save_index() deletes it from fresh_index
        # We MUST mark new_name as modified so _save_index() adds it to fresh_index
        self._mark_session_modified_by_name(old_name)
        self._mark_session_modified_by_name(new_name)

        # Delegate directory rename to storage backend
        self.storage.rename_session(old_name, new_name, session)

        # Save changes
        self._save_index()

        # Update metadata.json in new location
        self._save_session_metadata(session)
