"""Text User Interface for DevAIFlow configuration.

This module provides an interactive TUI for managing all daf configuration settings
using the Textual framework.

Features:
- Tabbed interface for different configuration sections
- Input validation for URLs, paths, and required fields
- Save/cancel with backup functionality
- Keyboard navigation and vim-style bindings (optional)
- Help screen with keyboard shortcuts
- Preview mode before saving
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import json
import os

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, ScrollableContainer, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import Screen, ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Label,
    Select,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)
from textual.validation import ValidationResult, Validator, Integer, Number
from textual.message import Message
from rich.console import Console
from rich.markup import escape
from rich.text import Text

from devflow.config.loader import ConfigLoader
from devflow.config.models import (
    Config,
    ContextFile,
    JiraTransitionConfig,
    ModelProviderProfile,
    WorkspaceDefinition,
)
from devflow.config.templates.model_providers import (
    get_template_registry,
    detect_template_from_profile,
    FormField,
    ProviderTemplate,
)
from devflow.jira.client import JiraClient
from devflow.jira.utils import get_field_with_alias
from devflow.utils.model_provider import (
    ModelProviderValidationResult,
    get_default_profile_name,
    validate_model_provider_profile,
)


console = Console()

# These assignments are part of every provider profile. The provider credentials
# remain in the template-specific form above; these fields make command routing
# visible and editable in the same screen.
PROFILE_MODEL_FIELDS = (
    ("new", "Model for daf new"),
    ("open", "Model for daf open"),
    ("git_new", "Model for daf git new"),
    ("jira_new", "Model for daf jira new"),
    ("investigation", "Model for daf investigation"),
    ("commit_message", "Model for commit messages"),
    ("pr_template", "Model for PR/MR templates"),
)


def _profile_value(profile: Any, key: str, default: Any = None) -> Any:
    """Read a value from either a Pydantic profile or a dictionary."""
    if isinstance(profile, dict):
        return profile.get(key, default)
    return getattr(profile, key, default)


def _sanitize_widget_id(config_key: str) -> str:
    """Sanitize a config key to create a valid Textual widget ID.

    Textual widget IDs must match: [a-zA-Z][a-zA-Z0-9_-]*
    This means only letters, numbers, underscores, and hyphens are allowed.

    Args:
        config_key: Configuration key (e.g., "jira.custom_field_defaults.ack'd_status")

    Returns:
        Sanitized string with only valid characters (dots, apostrophes, etc. replaced with underscores)

    Examples:
        "jira.url" -> "jira_url"
        "ack'd_status" -> "ack_d_status"
        "should've_been" -> "should_ve_been"
    """
    import re
    # Replace any character that's not alphanumeric, underscore, or hyphen with underscore
    return re.sub(r'[^a-zA-Z0-9_-]', '_', config_key)


def _is_vertex_ai_available() -> bool:
    """Check if GCP Vertex AI is being used for Claude.

    Returns:
        True if CLAUDE_CODE_USE_VERTEX environment variable is set, False otherwise
    """
    return os.environ.get("CLAUDE_CODE_USE_VERTEX", "").lower() in ("1", "true", "yes")


def _get_vertex_ai_regions() -> List[tuple[str, str]]:
    """Get available GCP Vertex AI regions for Claude models.

    Returns a static list of regions where Claude models are supported on Vertex AI.

    HOW TO UPDATE THIS LIST:
    1. Check the official Claude on Vertex AI documentation:
       https://docs.cloud.google.com/vertex-ai/generative-ai/docs/partner-models/claude/use-claude

    2. Look for the "Before you begin" section and regional endpoint examples
       - Endpoint URLs will show region IDs (e.g., us-east5-aiplatform.googleapis.com)

    3. Verify in the Vertex AI Model Garden console:
       https://console.cloud.google.com/vertex-ai/model-garden
       - Search for "Claude"
       - Check which regions show model availability

    4. Cross-reference with Claude Code documentation:
       https://code.claude.com/docs/en/google-vertex-ai
       - Look for recommended regional configurations

    5. Update the list below with any new regions
       - Format: (Display Name, region_id)
       - Keep alphabetical order within geographic areas
       - Include location names in parentheses for clarity

    Last updated: 2025-01-XX (update this date when you refresh the list)
    Source: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/partner-models/claude/use-claude

    Returns:
        List of (display_name, region_id) tuples
    """
    # Static list of GCP Vertex AI regions that support Claude models
    # As of 2025-01, Claude is available in only 4 specific regions + global endpoint
    return [
        ("Global (dynamic routing)", "global"),
        ("US East 5 (Columbus, Ohio)", "us-east5"),
        ("Europe West 1 (Belgium)", "europe-west1"),
        ("Asia East 1 (Taiwan)", "asia-east1"),
        ("Asia Southeast 1 (Singapore)", "asia-southeast1"),
    ]


def _bool_to_choice(value: Optional[bool]) -> str:
    """Convert Optional[bool] to tri-state choice string.

    Args:
        value: Optional boolean value

    Returns:
        "true" for True, "false" for False, "prompt" for None
    """
    if value is True:
        return "true"
    elif value is False:
        return "false"
    else:  # None
        return "prompt"


def _choice_to_bool(choice: object) -> Optional[bool]:
    """Convert tri-state choice string to Optional[bool].

    Args:
        choice: One of "true", "false", or "prompt"

    Returns:
        True for "true", False for "false", None for "prompt"
    """
    if choice == "true":
        return True
    elif choice == "false":
        return False
    else:  # "prompt"
        return None


# ============================================================================
# Validators
# ============================================================================


class URLValidator(Validator):
    """Validator for URL fields."""

    def validate(self, value: str) -> ValidationResult:
        """Validate that value is a valid URL."""
        if not value or not value.strip():
            return self.success()  # Allow empty for optional fields
        if not (value.startswith("http://") or value.startswith("https://")):
            return self.failure("URL must start with http:// or https://")
        return self.success()


class PathValidator(Validator):
    """Validator for file path fields."""

    def validate(self, value: str) -> ValidationResult:
        """Validate that value is a valid path."""
        if not value or not value.strip():
            return self.success()  # Allow empty for optional fields
        # Expand user directory
        try:
            path = Path(value).expanduser()
            # Don't fail on non-existent paths during typing
            return self.success()
        except Exception as e:
            return self.failure(f"Invalid path: {e}")


class NonEmptyValidator(Validator):
    """Validator for required non-empty fields."""

    def validate(self, value: str) -> ValidationResult:
        """Validate that value is not empty."""
        if not value or not value.strip():
            return self.failure("This field is required")
        return self.success()


# ============================================================================
# Custom Widgets
# ============================================================================


class ConfigInput(Container):
    """A labeled input field for configuration."""

    DEFAULT_CSS = """
    ConfigInput {
        height: auto;
        margin: 0 0 1 0;
    }

    ConfigInput > Label {
        width: 100%;
        padding: 0 0;
    }

    ConfigInput > Input {
        width: 100%;
        margin: 0 0 0 0;
        min-height: 3;
    }

    ConfigInput > .help-text {
        color: $text-muted;
        width: 100%;
        padding: 0 0;
    }
    """

    def __init__(
        self,
        label: str,
        config_key: str,
        value: str = "",
        help_text: str = "",
        required: bool = False,
        validator: Optional[Validator] = None,
        **kwargs,
    ):
        """Initialize config input.

        Args:
            label: Field label
            config_key: Config key for this field
            value: Initial value
            help_text: Help text
            required: Whether field is required
            validator: Input validator
        """
        super().__init__(**kwargs)
        self.config_key = config_key
        self._label = label
        self._value = value
        self._help_text = help_text
        self._required = required
        self._validator = validator

    def compose(self) -> ComposeResult:
        """Compose the input widgets."""
        label_text = self._label
        if self._required:
            label_text += " *"
        yield Label(label_text)

        validators = [self._validator] if self._validator else []
        if self._required and not self._validator:
            validators = [NonEmptyValidator()]

        yield Input(
            value=self._value,
            placeholder=self._help_text if not self._value else "",
            validators=validators,
            id=f"input_{_sanitize_widget_id(self.config_key)}",
        )

        if self._help_text:
            yield Label(self._help_text, classes="help-text")

    def get_value(self) -> str:
        """Get current input value."""
        input_widget = self.query_one(f"#input_{_sanitize_widget_id(self.config_key)}", Input)
        return input_widget.value.strip()


class ConfigCheckbox(Container):
    """A labeled checkbox for configuration."""

    DEFAULT_CSS = """
    ConfigCheckbox {
        height: auto;
        margin: 0 0 1 0;
    }

    ConfigCheckbox > Label {
        width: 100%;
        padding: 0 0;
    }

    ConfigCheckbox > Horizontal {
        width: 100%;
        height: auto;
    }

    ConfigCheckbox Checkbox {
        width: auto;
    }

    ConfigCheckbox > .help-text {
        color: $text-muted;
        width: 100%;
        padding: 0 0;
    }
    """

    def __init__(
        self,
        label: str,
        config_key: str,
        value: Optional[bool] = None,
        help_text: str = "",
        **kwargs,
    ):
        """Initialize config checkbox.

        Args:
            label: Field label
            config_key: Config key for this field
            value: Initial value (None = unset, True/False = set)
            help_text: Help text
        """
        super().__init__(**kwargs)
        self.config_key = config_key
        self._label = label
        self._value = value
        self._help_text = help_text

    def compose(self) -> ComposeResult:
        """Compose the checkbox widgets."""
        yield Label(self._label)
        with Horizontal():
            checkbox_value = self._value if self._value is not None else False
            yield Checkbox(value=checkbox_value, id=f"checkbox_{_sanitize_widget_id(self.config_key)}")
            if self._value is None:
                yield Label("[dim](not set - will prompt)[/dim]")

        if self._help_text:
            yield Label(self._help_text, classes="help-text")

    def get_value(self) -> bool:
        """Get current checkbox value."""
        checkbox = self.query_one(f"#checkbox_{_sanitize_widget_id(self.config_key)}", Checkbox)
        return checkbox.value


class ConfigSelect(Container):
    """A labeled select dropdown for configuration."""

    DEFAULT_CSS = """
    ConfigSelect {
        height: auto;
        margin: 0 0 1 0;
    }

    ConfigSelect > Label {
        width: 100%;
        padding: 0 0;
    }

    ConfigSelect > Select {
        width: 100%;
        margin: 0 0 0 0;
    }

    ConfigSelect > .help-text {
        color: $text-muted;
        width: 100%;
        padding: 0 0;
    }
    """

    def __init__(
        self,
        label: str,
        config_key: str,
        choices: List[tuple],
        value: Optional[str] = None,
        help_text: str = "",
        allow_blank: bool = True,
        **kwargs,
    ):
        """Initialize config select.

        Args:
            label: Field label
            config_key: Config key for this field
            choices: List of (value, label) tuples
            value: Initial value
            help_text: Help text
            allow_blank: Whether to allow blank/None selection
        """
        super().__init__(**kwargs)
        self.config_key = config_key
        self._label = label
        self._choices = choices
        self._value = value
        self._help_text = help_text
        self._allow_blank = allow_blank

    def compose(self) -> ComposeResult:
        """Compose the select widgets."""
        yield Label(self._label)

        select_id = f"select_{_sanitize_widget_id(self.config_key)}"
        if self._value and self._value in {v for _, v in self._choices}:
            yield Select(
                self._choices,
                value=self._value,
                allow_blank=self._allow_blank,
                id=select_id,
            )
        else:
            yield Select(self._choices, allow_blank=self._allow_blank, id=select_id)

        if self._help_text:
            yield Label(self._help_text, classes="help-text")

    def get_value(self) -> Optional[str]:
        """Get current select value."""
        select = self.query_one(f"#select_{_sanitize_widget_id(self.config_key)}", Select)
        return select.value if isinstance(select.value, str) else None


class ContextFileEntry(Container):
    """Widget for displaying a single context file entry with edit/remove buttons."""

    DEFAULT_CSS = """
    ContextFileEntry {
        height: auto;
        margin: 0 0 1 0;
        border: solid $primary;
        padding: 1;
    }

    ContextFileEntry .ctx-path {
        width: 100%;
        color: $accent;
    }

    ContextFileEntry .ctx-description {
        width: 100%;
        color: $text-muted;
        margin: 0 0 1 0;
    }

    ContextFileEntry .button-row {
        width: 100%;
        height: auto;
        align: right middle;
    }

    ContextFileEntry Button {
        margin: 0 0 0 1;
    }
    """

    class EditPressed(Message):
        """Message sent when edit button is pressed."""

        def __init__(self, index: int, context_file: ContextFile):
            super().__init__()
            self.index = index
            self.context_file = context_file

    class RemovePressed(Message):
        """Message sent when remove button is pressed."""

        def __init__(self, index: int):
            super().__init__()
            self.index = index

    def __init__(self, index: int, context_file: ContextFile, **kwargs):
        """Initialize context file entry.

        Args:
            index: Index of this context file in the list
            context_file: The context file to display
        """
        super().__init__(**kwargs)
        self.index = index
        self.context_file = context_file

    def compose(self) -> ComposeResult:
        """Compose the context file entry widgets."""
        yield Static(f"[bold]{self.context_file.path}[/bold]", classes="ctx-path")
        yield Static(self.context_file.description, classes="ctx-description")
        with Horizontal(classes="button-row"):
            yield Button("Edit", variant="primary", id=f"edit_{self.index}", classes="compact")
            yield Button("Remove", variant="error", id=f"remove_{self.index}", classes="compact")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        event.stop()  # Prevent event bubbling
        if (event.button.id or "").startswith("edit_"):
            self.post_message(self.EditPressed(self.index, self.context_file))
        elif (event.button.id or "").startswith("remove_"):
            self.post_message(self.RemovePressed(self.index))


class WorkspaceEntry(Container):
    """Widget for displaying a single workspace entry with edit/remove/set-as-last-used buttons."""

    DEFAULT_CSS = """
    WorkspaceEntry {
        height: auto;
        margin: 0 0 1 0;
        border: solid $primary;
        padding: 1;
    }

    WorkspaceEntry .ws-header {
        width: 100%;
        margin: 0 0 1 0;
    }

    WorkspaceEntry .ws-name {
        color: $accent;
    }

    WorkspaceEntry .ws-badge {
        color: $warning;
        margin: 0 0 0 1;
    }

    WorkspaceEntry .ws-path {
        width: 100%;
        color: $text-muted;
        margin: 0 0 1 0;
    }

    WorkspaceEntry .button-row {
        width: 100%;
        height: auto;
        align: right middle;
    }

    WorkspaceEntry Button {
        margin: 0 0 0 1;
    }
    """

    class EditPressed(Message):
        """Message sent when edit button is pressed."""

        def __init__(self, index: int, workspace: WorkspaceDefinition):
            super().__init__()
            self.index = index
            self.workspace = workspace

    class RemovePressed(Message):
        """Message sent when remove button is pressed."""

        def __init__(self, index: int):
            super().__init__()
            self.index = index

    class SetAsLastUsedPressed(Message):
        """Message sent when set as last used button is pressed."""

        def __init__(self, workspace_name: str):
            super().__init__()
            self.workspace_name = workspace_name

    def __init__(self, index: int, workspace: WorkspaceDefinition, is_last_used: bool = False, **kwargs):
        """Initialize workspace entry.

        Args:
            index: Index of this workspace in the list
            workspace: The workspace to display
            is_last_used: Whether this is the last used workspace
        """
        super().__init__(**kwargs)
        self.index = index
        self.workspace = workspace
        self.is_last_used = is_last_used

    def compose(self) -> ComposeResult:
        """Compose the workspace entry widgets."""
        # Header with name and badge
        name_text = f"[bold]{self.workspace.name}[/bold]"
        if self.is_last_used:
            name_text += " [yellow]⭐ Last Used[/yellow]"
        yield Static(name_text, classes="ws-header")

        # Path
        yield Static(f"Path: {self.workspace.path}", classes="ws-path")

        # Buttons - use workspace name in ID to ensure uniqueness
        btn_id_base = f"ws_{self.workspace.name.replace(' ', '_')}_{self.index}"
        with Horizontal(classes="button-row"):
            if not self.is_last_used:
                yield Button("Use This", variant="success", id=f"use_{btn_id_base}", classes="compact")
            yield Button("Edit", variant="primary", id=f"edit_{btn_id_base}", classes="compact")
            yield Button("Remove", variant="error", id=f"remove_{btn_id_base}", classes="compact")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        event.stop()  # Prevent event bubbling
        if (event.button.id or "").startswith("edit_"):
            self.post_message(self.EditPressed(self.index, self.workspace))
        elif (event.button.id or "").startswith("remove_"):
            self.post_message(self.RemovePressed(self.index))
        elif (event.button.id or "").startswith("use_"):
            self.post_message(self.SetAsLastUsedPressed(self.workspace.name))


# ============================================================================
# Modal Screens
# ============================================================================


class HelpScreen(ModalScreen):
    """Modal screen showing keyboard shortcuts and help."""

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }

    HelpScreen > Container {
        width: 80;
        height: auto;
        max-height: 90%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    HelpScreen Static {
        width: 100%;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Close"),
    ]

    def compose(self) -> ComposeResult:
        """Compose help screen."""
        with Container():
            yield Static("[bold cyan]DevAIFlow - Configuration TUI Help[/bold cyan]\n")
            yield Static(
                "[bold]Keyboard Shortcuts:[/bold]\n\n"
                "  Tab / Shift+Tab     - Navigate between fields\n"
                "  Arrow Keys          - Navigate tabs and fields\n"
                "  Enter               - Activate button/checkbox\n"
                "  Escape              - Cancel/close\n"
                "  Ctrl+S              - Save configuration\n"
                "  Ctrl+T              - Toggle Simple/Advanced Mode\n"
                "  ?                   - Show this help\n"
                "  Q / Ctrl+C          - Quit\n\n"
                "[bold]Modes:[/bold]\n\n"
                "  Simple Mode         - Topic-based tabs (JIRA, Repository, etc.)\n"
                "  Advanced Mode       - File-based tabs (Enterprise, Organization, Team, User)\n\n"
                "[bold]Field Types:[/bold]\n\n"
                "  * (asterisk)        - Required field\n"
                "  Checkbox            - Toggle with Enter/Space\n"
                "  Select              - Arrow keys to choose\n"
                "  Input               - Type value directly\n\n"
                "[bold]Saving Changes:[/bold]\n\n"
                "  - Changes are validated before saving\n"
                "  - A backup is created automatically\n"
                "  - You can preview changes before saving\n"
            )
            yield Button("Close", variant="primary", id="close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        self.dismiss()


class AddContextFileScreen(ModalScreen):
    """Modal screen for adding a new context file."""

    DEFAULT_CSS = """
    AddContextFileScreen {
        align: center middle;
    }

    AddContextFileScreen > Container {
        width: 80;
        height: auto;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    AddContextFileScreen Input {
        width: 100%;
        margin: 0 0 1 0;
    }

    AddContextFileScreen .button-row {
        width: 100%;
        height: auto;
        margin: 1 0 0 0;
        align: center middle;
    }

    AddContextFileScreen Button {
        margin: 0 1;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Cancel"),
    ]

    def __init__(self, existing_file: Optional[ContextFile] = None, index: Optional[int] = None):
        """Initialize add/edit context file screen.

        Args:
            existing_file: If provided, edit mode (otherwise add mode)
            index: Index of file being edited
        """
        super().__init__()
        self.existing_file = existing_file
        self.index = index
        self.is_edit_mode = existing_file is not None

    def compose(self) -> ComposeResult:
        """Compose add context file screen."""
        with Container():
            title = "Edit Context File" if self.is_edit_mode else "Add Context File"
            yield Static(f"[bold cyan]{title}[/bold cyan]\n")

            yield Label("File Path or URL *")
            yield Input(
                value=self.existing_file.path if self.existing_file else "",
                placeholder="e.g., ARCHITECTURE.md or https://github.com/org/repo/blob/main/DESIGN.md",
                id="ctx_path",
            )

            yield Label("Description *")
            yield Input(
                value=self.existing_file.description if self.existing_file else "",
                placeholder="Brief description of what this file contains",
                id="ctx_description",
            )

            with Horizontal(classes="button-row"):
                save_label = "Update" if self.is_edit_mode else "Add"
                yield Button(save_label, variant="success", id="save")
                yield Button("Cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        if event.button.id == "save":
            path_input = self.query_one("#ctx_path", Input)
            desc_input = self.query_one("#ctx_description", Input)

            path = path_input.value.strip()
            description = desc_input.value.strip()

            # Validation
            if not path:
                self.app.notify("Path is required", severity="error")
                return

            if not description:
                self.app.notify("Description is required", severity="error")
                return

            # For local files, validate they exist
            if not (path.startswith("http://") or path.startswith("https://")):
                try:
                    file_path = Path(path).expanduser()
                    if not file_path.exists():
                        self.app.notify(f"File does not exist: {path}", severity="warning")
                        # Don't block - user might be planning to create it
                except Exception as e:
                    self.app.notify(f"Invalid path: {e}", severity="error")
                    return

            # Return the new/updated context file
            ctx_file = ContextFile(path=path, description=description)
            self.dismiss((ctx_file, self.index))
        else:
            self.dismiss(None)


class AddEditWorkspaceScreen(ModalScreen):
    """Modal screen for adding/editing a workspace."""

    DEFAULT_CSS = """
    AddEditWorkspaceScreen {
        align: center middle;
    }

    AddEditWorkspaceScreen > Container {
        width: 80;
        height: auto;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    AddEditWorkspaceScreen Input {
        width: 100%;
        margin: 0 0 1 0;
    }

    AddEditWorkspaceScreen .button-row {
        width: 100%;
        height: auto;
        margin: 1 0 0 0;
        align: center middle;
    }

    AddEditWorkspaceScreen Button {
        margin: 0 1;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Cancel"),
    ]

    def __init__(self, existing_workspace: Optional[WorkspaceDefinition] = None, index: Optional[int] = None):
        """Initialize add/edit workspace screen.

        Args:
            existing_workspace: If provided, edit mode (otherwise add mode)
            index: Index of workspace being edited
        """
        super().__init__()
        self.existing_workspace = existing_workspace
        self.index = index
        self.is_edit_mode = existing_workspace is not None

    def compose(self) -> ComposeResult:
        """Compose add/edit workspace screen."""
        with Container():
            title = "Edit Workspace" if self.is_edit_mode else "Add Workspace"
            yield Static(f"[bold cyan]{title}[/bold cyan]\n")

            yield Label("Workspace Name *")
            yield Input(
                value=self.existing_workspace.name if self.existing_workspace else "",
                placeholder="e.g., primary, product-a, feat-caching",
                id="ws_name",
            )

            yield Label("Workspace Path *")
            yield Input(
                value=self.existing_workspace.path if self.existing_workspace else "",
                placeholder="e.g., ~/development/project or /path/to/workspace",
                id="ws_path",
            )

            with Horizontal(classes="button-row"):
                save_label = "Update" if self.is_edit_mode else "Add"
                yield Button(save_label, variant="success", id="save")
                yield Button("Cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        if event.button.id == "save":
            name_input = self.query_one("#ws_name", Input)
            path_input = self.query_one("#ws_path", Input)

            name = name_input.value.strip()
            path = path_input.value.strip()

            # Validation
            if not name:
                self.app.notify("Workspace name is required", severity="error")
                return

            if not path:
                self.app.notify("Workspace path is required", severity="error")
                return

            # Validate path exists
            try:
                expanded_path = Path(path).expanduser()
                if not expanded_path.exists():
                    self.app.notify(f"Path does not exist: {path}", severity="error")
                    return
                if not expanded_path.is_dir():
                    self.app.notify(f"Path is not a directory: {path}", severity="error")
                    return
            except Exception as e:
                self.app.notify(f"Invalid path: {e}", severity="error")
                return

            # Validate workspace contains git repositories (warning only)
            from devflow.git.utils import GitUtils
            if not GitUtils.is_git_repository(expanded_path):
                # Check if workspace contains any git repositories
                has_git_repos = False
                try:
                    for item in expanded_path.iterdir():
                        if item.is_dir() and (item / ".git").exists():
                            has_git_repos = True
                            break
                except PermissionError:
                    pass  # Can't check, skip validation

                if not has_git_repos:
                    self.app.notify(f"⚠ Warning: Workspace does not appear to contain git repositories", severity="warning", timeout=5)

            # Return the new/updated workspace
            workspace = WorkspaceDefinition(name=name, path=path)
            self.dismiss((workspace, self.index))
        else:
            self.dismiss(None)


class ModelProviderProfileEntry(Container):
    """Widget for displaying a profile with validation and management buttons."""

    DEFAULT_CSS = """
    ModelProviderProfileEntry {
        height: auto;
        margin: 0 0 1 0;
        border: solid $primary;
        padding: 1;
        layout: vertical;
    }

    ModelProviderProfileEntry .profile-text {
        width: 100%;
        height: auto;
        content-align: left middle;
    }

    ModelProviderProfileEntry .button-row {
        width: 100%;
        height: auto;
        layout: horizontal;
        align: right middle;
        margin: 1 0 0 0;
    }

    ModelProviderProfileEntry Button {
        height: 3;
        margin: 0 0 0 1;
    }
    """

    class EditPressed(Message):
        """Message sent when edit button is pressed."""

        def __init__(self, profile_name: str, profile_data: Dict[str, Any]):
            super().__init__()
            self.profile_name = profile_name
            self.profile_data = profile_data

    class RemovePressed(Message):
        """Message sent when remove button is pressed."""

        def __init__(self, profile_name: str):
            super().__init__()
            self.profile_name = profile_name

    class SetAsDefaultPressed(Message):
        """Message sent when set as default button is pressed."""

        def __init__(self, profile_name: str):
            super().__init__()
            self.profile_name = profile_name

    class ValidatePressed(Message):
        """Message sent when the validate button is pressed."""

        def __init__(self, profile_name: str, profile_data: Dict[str, Any]):
            super().__init__()
            self.profile_name = profile_name
            self.profile_data = profile_data

    def __init__(self, profile_name: str, profile_data: Dict[str, Any], is_default: bool = False, enforced: bool = False, **kwargs):
        """Initialize profile entry.

        Args:
            profile_name: Name of the profile
            profile_data: Profile configuration data
            is_default: Whether this is the default profile
            enforced: Whether model provider is enforced by enterprise/team
        """
        super().__init__(**kwargs)
        self.profile_name = profile_name
        self.profile_data = profile_data
        self.is_default = is_default
        self.enforced = enforced

    @staticmethod
    def _button_id_base(profile_name: str) -> str:
        """Build a valid widget ID prefix from an arbitrary profile name."""
        return f"profile_{_sanitize_widget_id(profile_name)}"

    def compose(self) -> ComposeResult:
        """Compose the profile entry widgets."""
        # Build compact text with name and badge
        name_text = f"{self.profile_name}"
        if self.is_default:
            name_text += " [yellow]⭐[/yellow]"

        # Add provider, endpoint, and configured model hints. Profile data may be
        # either a Pydantic object or a dict depending on where this widget is used.
        provider = _profile_value(self.profile_data, "provider")
        if not provider and _profile_value(self.profile_data, "use_vertex"):
            provider = "vertex"
        provider = provider or "anthropic"
        agent_backend = _profile_value(self.profile_data, "agent_backend") or {
            "codex": "codex",
            "openai": "codex",
            "ollama": "ollama",
        }.get(provider, "claude")
        api_url = _profile_value(self.profile_data, "api_url") or _profile_value(self.profile_data, "base_url")
        models = _profile_value(self.profile_data, "models", {}) or {}
        session_models = [
            f"{key}={value}"
            for key, value in models.items()
            if key not in {"commit_message", "pr_template"} and value
        ]
        utility_models = [
            f"{key}={value}"
            for key, value in models.items()
            if key in {"commit_message", "pr_template"} and value
        ]
        reasoning_efforts = _profile_value(self.profile_data, "reasoning_efforts", {}) or {}
        if _profile_value(self.profile_data, "commit_message_model"):
            utility_models.append(f"commit_message={_profile_value(self.profile_data, 'commit_message_model')}")
        if _profile_value(self.profile_data, "pr_template_model"):
            utility_models.append(f"pr_template={_profile_value(self.profile_data, 'pr_template_model')}")

        if _profile_value(self.profile_data, "use_vertex"):
            region = _profile_value(self.profile_data, "vertex_region", "N/A")
            # Shorten region names
            if region == 'us-east5':
                region = 'us-e5'
            elif region == 'europe-west1':
                region = 'eu-w1'
            details_text = f"[bold]{name_text}[/bold] [dim]{provider} · {agent_backend} · {region}[/dim]"
        else:
            details_text = f"[bold]{name_text}[/bold] [dim]{provider} · {agent_backend}[/dim]"

        if api_url:
            details_text += f" [dim]· {api_url}[/dim]"
        default_model = _profile_value(self.profile_data, "model_name")
        if default_model:
            details_text += f"\n[dim]default={default_model}[/dim]"
        if session_models:
            details_text += f"\n[dim]commands: {', '.join(session_models)}[/dim]"
        if utility_models:
            details_text += f"\n[dim]utilities: {', '.join(utility_models)}[/dim]"
        if reasoning_efforts:
            details_text += f"\n[dim]strength: {', '.join(f'{key}={value}' for key, value in reasoning_efforts.items() if value)}[/dim]"
        profile_arguments = _profile_value(self.profile_data, "arguments", []) or []
        if profile_arguments:
            details_text += f"\n[dim]arguments: {len(profile_arguments)} configured[/dim]"

        # Profile info on top, buttons on bottom
        btn_id_base = self._button_id_base(self.profile_name)

        yield Static(details_text, classes="profile-text")

        # Buttons in a horizontal row at the bottom
        with Horizontal(classes="button-row"):
            if not self.is_default:
                yield Button("Set Default", variant="success", id=f"default_{btn_id_base}", disabled=self.enforced)
            # Validation is read-only, so it remains available even when an
            # enterprise/team policy prevents editing the profile.
            yield Button("Validate", variant="primary", id=f"validate_{btn_id_base}")
            yield Button("Edit", variant="primary", id=f"edit_{btn_id_base}", disabled=self.enforced)
            # Don't allow removing default profile or anthropic profile
            if not self.is_default and self.profile_name != "anthropic":
                yield Button("Delete", variant="error", id=f"remove_{btn_id_base}", disabled=self.enforced)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        event.stop()  # Prevent event bubbling
        if (event.button.id or "").startswith("edit_"):
            self.post_message(self.EditPressed(self.profile_name, self.profile_data))
        elif (event.button.id or "").startswith("remove_"):
            self.post_message(self.RemovePressed(self.profile_name))
        elif (event.button.id or "").startswith("default_"):
            self.post_message(self.SetAsDefaultPressed(self.profile_name))
        elif (event.button.id or "").startswith("validate_"):
            self.post_message(self.ValidatePressed(self.profile_name, self.profile_data))


class TemplateSelectionScreen(ModalScreen):
    """Modal screen for selecting a provider template."""

    DEFAULT_CSS = """
    TemplateSelectionScreen {
        align: center middle;
    }

    TemplateSelectionScreen > VerticalScroll {
        width: 80;
        height: 80%;
        max-height: 80%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        scrollbar-size: 1 1;
    }

    TemplateSelectionScreen > VerticalScroll > Container {
        width: 100%;
        height: auto;
    }

    TemplateSelectionScreen > Container {
        width: 80;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    TemplateSelectionScreen .template-option {
        height: auto;
        margin: 1 0;
        padding: 1;
        border: solid $primary;
    }

    TemplateSelectionScreen .template-option:hover {
        background: $primary 20%;
    }

    TemplateSelectionScreen .template-option Static {
        width: 100%;
    }

    TemplateSelectionScreen Button {
        margin: 0 1;
    }

    TemplateSelectionScreen .button-row {
        width: 100%;
        margin: 1 0 0 0;
        align: center middle;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Cancel"),
    ]

    @staticmethod
    def _widget_id(template_id: str) -> str:
        """Return a valid Textual suffix while preserving the template key."""
        return _sanitize_widget_id(template_id)

    def compose(self) -> ComposeResult:
        """Compose template selection screen."""
        with VerticalScroll():
            with Container():
                yield Static("[bold cyan]Select Provider Type[/bold cyan]\n")
                yield Static(
                    "Choose the type of model provider you want to configure.\n"
                    "Each template provides a customized form for that provider.\n",
                    classes="section-help"
                )

                # Get templates from registry
                templates = get_template_registry()

                # Display template options
                for template_id, template in templates.items():
                    widget_id = self._widget_id(template_id)
                    with Container(classes="template-option", id=f"template_{widget_id}"):
                        yield Static(f"[bold]{template.get_name()}[/bold]")
                        yield Static(f"[dim]{template.get_description()}[/dim]")
                        yield Button("Select", variant="primary", id=f"select_{widget_id}")

                with Horizontal(classes="button-row"):
                    yield Button("Cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        if event.button.id == "cancel":
            self.dismiss(None)
        elif (event.button.id or "").startswith("select_"):
            widget_id = (event.button.id or "").replace("select_", "", 1)
            template_id = next(
                (
                    candidate
                    for candidate in get_template_registry()
                    if self._widget_id(candidate) == widget_id
                ),
                widget_id,
            )
            self.dismiss(template_id)


class AddEditProfileScreen(ModalScreen):
    """Modal screen for adding/editing a model provider profile using templates."""

    DEFAULT_CSS = """
    AddEditProfileScreen {
        align: center middle;
    }

    AddEditProfileScreen > VerticalScroll {
        width: 90%;
        height: 90%;
        max-height: 90%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        scrollbar-size: 1 1;
    }

    AddEditProfileScreen > VerticalScroll > Container {
        width: 100%;
        height: auto;
    }

    AddEditProfileScreen > Container {
        width: 90;
        height: auto;
        max-height: 90%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    AddEditProfileScreen Input {
        width: 100%;
        margin: 0 0 1 0;
    }

    AddEditProfileScreen Select {
        width: 100%;
        margin: 0 0 1 0;
    }

    AddEditProfileScreen .button-row {
        width: 100%;
        height: auto;
        margin: 1 0 0 0;
        align: center middle;
    }

    AddEditProfileScreen Button {
        margin: 0 1;
    }

    AddEditProfileScreen .section {
        margin: 1 0;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Cancel"),
    ]

    def __init__(
        self,
        template_id: Optional[str] = None,
        existing_name: Optional[str] = None,
        existing_profile: Optional[Union[Dict[str, Any], ModelProviderProfile]] = None,
    ):
        """Initialize add/edit profile screen.

        Args:
            template_id: Template to use for new profiles
            existing_name: If provided, edit mode (profile name)
            existing_profile: Profile data being edited
        """
        super().__init__()
        self.existing_name = existing_name
        if isinstance(existing_profile, ModelProviderProfile):
            self.existing_profile: Dict[str, Any] = existing_profile.model_dump()
        else:
            self.existing_profile = existing_profile or {}
        self.is_edit_mode = existing_name is not None

        # Detect template from existing profile or use provided template
        if self.is_edit_mode:
            self.template_id = detect_template_from_profile(self.existing_profile)
        else:
            self.template_id = template_id or "anthropic"

        # Get the template instance
        templates = get_template_registry()
        template = templates.get(self.template_id)
        if template is None:
            raise ValueError(f"Unknown model provider template: {self.template_id}")
        self.template: ProviderTemplate = template

    def compose(self) -> ComposeResult:
        """Compose add/edit profile screen using template fields."""
        with VerticalScroll():
            with Container():
                # Title
                if self.is_edit_mode:
                    title = f"Edit Profile: {self.existing_name}"
                else:
                    title = f"Add {self.template.get_name()} Profile"
                yield Static(f"[bold cyan]{title}[/bold cyan]\n")

                # Show provider type info
                yield Static(f"[dim]Provider: {self.template.get_name()}[/dim]")
                yield Static(f"[dim]{self.template.get_description()}[/dim]\n")

                # Dynamically render fields from template
                for field in self.template.get_fields():
                    # Get existing value if in edit mode
                    existing_value = ""
                    if self.is_edit_mode:
                        # Map field_id to existing profile data
                        if field.field_id == "profile_name":
                            existing_value = self.existing_name or ""
                        else:
                            existing_value = self.existing_profile.get(field.field_id, field.default_value or "")

                    # Render label with required indicator
                    label_text = field.label
                    if field.required:
                        label_text += " *"
                    yield Label(label_text)

                    # Render field based on type
                    if field.field_type == "input":
                        # Special handling for profile_name - disable in edit mode
                        disabled = self.is_edit_mode and field.field_id == "profile_name"
                        yield Input(
                            value=str(existing_value) if existing_value else "",
                            placeholder=field.placeholder,
                            id=field.field_id,
                            disabled=disabled,
                        )
                    elif field.field_type == "select":
                        # Select field
                        value = existing_value if existing_value else field.default_value
                        yield Select(
                            options=field.options or [],
                            value=value,
                            allow_blank=not field.required,
                            id=field.field_id,
                        )
                    elif field.field_type == "checkbox":
                        # Checkbox field
                        yield Checkbox(
                            field.label,
                            value=bool(existing_value),
                            id=field.field_id,
                        )

                    # Add help text if provided
                    if field.help_text:
                        yield Static(f"[dim italic]{field.help_text}[/dim italic]")

                # The adapter is part of the profile. It is displayed here so
                # selecting a profile is sufficient to determine both the
                # provider and the agent/IDE used to launch it.
                from devflow.agent.factory import AGENT_DISPLAY_NAMES, AGENT_REGISTRY
                default_agent_backend = self.existing_profile.get("agent_backend")
                if not default_agent_backend:
                    default_agent_backend = getattr(self.template, "default_agent_backend", None)
                if not default_agent_backend:
                    default_agent_backend = {
                        "codex": "codex",
                        "ollama": "ollama",
                    }.get(self.template_id, "claude")
                yield Label("Agent / IDE adapter *")
                yield Select(
                    options=[
                        (AGENT_DISPLAY_NAMES.get(name, name), name)
                        for name in AGENT_REGISTRY
                    ],
                    value=default_agent_backend,
                    allow_blank=False,
                    id="agent_backend",
                )
                yield Static(
                    "[dim italic]This adapter is saved in the profile and determines how DevAIFlow launches the model.[/dim italic]"
                )
                existing_arguments = self.existing_profile.get("arguments", []) or []
                yield Label("Adapter arguments (one argv token per line)")
                yield TextArea(
                    text="\n".join(str(argument) for argument in existing_arguments),
                    id="arguments",
                    soft_wrap=False,
                )
                yield Static(
                    "[dim italic]Arguments are passed directly to the adapter without shell parsing. "
                    "Generated DevAIFlow flags are added afterward.[/dim italic]"
                )

                yield Static(
                    "\n[bold]Command models[/bold]\n"
                    "Choose the model for each session command. Utility models are used for "
                    "commit messages and PR/MR templates and ignore --model.",
                    classes="section-help",
                )
                existing_models = self.existing_profile.get("models", {}) or {}
                existing_reasoning = self.existing_profile.get("reasoning_efforts", {}) or {}
                for command, label in PROFILE_MODEL_FIELDS:
                    existing_value = existing_models.get(command, "")
                    if command == "commit_message":
                        existing_value = existing_value or self.existing_profile.get("commit_message_model", "")
                    elif command == "pr_template":
                        existing_value = existing_value or self.existing_profile.get("pr_template_model", "")
                    yield Label(label)
                    yield Input(
                        value=str(existing_value) if existing_value else "",
                        placeholder="Leave empty to use the profile default model",
                        id=f"model_{command}",
                    )
                    yield Label(f"{label} reasoning strength")
                    yield Input(
                        value=str(existing_reasoning.get(command, "")) if existing_reasoning.get(command) else "",
                        placeholder="Optional: low, medium, high, max",
                        id=f"reasoning_{command}",
                    )

                # Buttons
                with Horizontal(classes="button-row"):
                    save_label = "Update" if self.is_edit_mode else "Add"
                    yield Button(save_label, variant="success", id="save")
                    yield Button("Cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press using template-based validation and config generation."""
        if event.button.id == "save":
            # Collect form data from all template fields
            form_data: Dict[str, Any] = {}
            for field in self.template.get_fields():
                try:
                    if field.field_type == "input":
                        input_widget = self.query_one(f"#{field.field_id}", Input)
                        form_data[field.field_id] = input_widget.value.strip()
                    elif field.field_type == "select":
                        select_widget = self.query_one(f"#{field.field_id}", Select)
                        form_data[field.field_id] = select_widget.value
                    elif field.field_type == "checkbox":
                        checkbox_widget = self.query_one(f"#{field.field_id}", Checkbox)
                        form_data[field.field_id] = checkbox_widget.value
                except NoMatches:
                    # Field not found - use default if available
                    if field.default_value is not None:
                        form_data[field.field_id] = field.default_value

            command_models = {}
            reasoning_efforts = {}
            for command, _label in PROFILE_MODEL_FIELDS:
                try:
                    value = self.query_one(f"#model_{command}", Input).value.strip()
                except NoMatches:
                    value = ""
                if value:
                    command_models[command] = value
                try:
                    strength = self.query_one(f"#reasoning_{command}", Input).value.strip()
                except NoMatches:
                    strength = ""
                if strength:
                    reasoning_efforts[command] = strength

            try:
                agent_backend = self.query_one("#agent_backend", Select).value
            except NoMatches:
                agent_backend = None
            if not isinstance(agent_backend, str) or not agent_backend:
                self.app.notify("Agent / IDE adapter is required", severity="error", timeout=10)
                return

            try:
                arguments = self.query_one("#arguments", TextArea).text.splitlines()
            except NoMatches:
                arguments = list(self.existing_profile.get("arguments", []) or [])

            # Validate form data using template
            validation_errors = self.template.validate(form_data)
            if validation_errors:
                error_msg = "Validation errors:\n" + "\n".join(f"  • {err}" for err in validation_errors)
                self.app.notify(error_msg, severity="error", timeout=10)
                return

            # Generate profile configuration from template
            try:
                profile_data = self.template.generate_config(form_data)
                profile_data["agent_backend"] = agent_backend
                profile_data["arguments"] = arguments
                profile_data["models"] = command_models
                profile_data["reasoning_efforts"] = reasoning_efforts
                profile_data.setdefault("provider", self.template_id)
                profile_name = form_data.get("profile_name", "")
                self.dismiss((profile_name, profile_data))
            except Exception as e:
                self.app.notify(f"Error generating profile: {str(e)}", severity="error")
                return
        else:
            self.dismiss(None)


class ProfileValidationScreen(ModalScreen):
    """Modal screen showing the result of an explicit profile validation."""

    DEFAULT_CSS = """
    ProfileValidationScreen {
        align: center middle;
    }

    ProfileValidationScreen > VerticalScroll {
        width: 90%;
        height: 85%;
        max-height: 85%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        scrollbar-size: 1 1;
    }

    ProfileValidationScreen > VerticalScroll > Container {
        width: 100%;
        height: auto;
    }

    ProfileValidationScreen .validation-section {
        margin: 1 0 0 0;
    }

    ProfileValidationScreen .validation-footer {
        margin: 1 0 0 0;
        color: $text-muted;
    }

    ProfileValidationScreen .button-row {
        width: 100%;
        height: auto;
        align: center middle;
        margin: 1 0 0 0;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Close"),
    ]

    def __init__(self, profile_name: str, result: ModelProviderValidationResult):
        """Initialize the validation result screen.

        Args:
            profile_name: Name of the profile that was validated.
            result: Secret-free validation result.
        """
        super().__init__()
        self.profile_name = profile_name
        self.result = result

    def compose(self) -> ComposeResult:
        """Compose the validation result screen."""
        result = self.result
        safe_name = escape(self.profile_name)

        if result.issues:
            status = "[bold red]✗ Validation failed[/bold red]"
        elif result.warnings:
            status = "[bold yellow]⚠ Validation completed with warnings[/bold yellow]"
        else:
            status = "[bold green]✓ Profile configuration is valid[/bold green]"

        with VerticalScroll():
            with Container():
                yield Static(f"[bold cyan]Validate Profile: {safe_name}[/bold cyan]")
                yield Static(status)

                if result.checks:
                    yield Static("[bold]Checks[/bold]", classes="validation-section")
                    for check in result.checks:
                        yield Static(f"[green]✓[/green] {escape(check)}")

                if result.issues:
                    yield Static("[bold red]Errors[/bold red]", classes="validation-section")
                    for issue in result.issues:
                        yield Static(f"[red]•[/red] {escape(issue)}")

                if result.warnings:
                    yield Static("[bold yellow]Warnings[/bold yellow]", classes="validation-section")
                    for warning in result.warnings:
                        yield Static(f"[yellow]•[/yellow] {escape(warning)}")

                yield Static(
                    "No profile values were changed. Credential values are never displayed.",
                    classes="validation-footer",
                )
                with Horizontal(classes="button-row"):
                    yield Button("Close", variant="default", id="close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Close the validation result screen."""
        if event.button.id == "close":
            self.dismiss(None)


class PreviewScreen(ModalScreen):
    """Modal screen showing configuration preview before saving."""

    DEFAULT_CSS = """
    PreviewScreen {
        align: center middle;
    }

    PreviewScreen > Container {
        width: 90;
        height: 90%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    PreviewScreen TextArea {
        height: 1fr;
        margin: 1 0;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Cancel"),
    ]

    def __init__(self, config: Config):
        """Initialize preview screen.

        Args:
            config: Configuration to preview
        """
        super().__init__()
        self.config = config

    def compose(self) -> ComposeResult:
        """Compose preview screen."""
        with Container():
            yield Static("[bold cyan]Configuration Preview[/bold cyan]\n")
            yield Static("Review the configuration changes below:\n")

            # Convert config to JSON for preview
            config_json = json.dumps(
                self.config.model_dump(by_alias=True, exclude_none=False),
                indent=2,
                default=str,
            )

            yield TextArea(config_json, read_only=True, language="json")

            with Horizontal():
                yield Button("Confirm & Save", variant="success", id="confirm")
                yield Button("Cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press."""
        if event.button.id == "confirm":
            self.dismiss(True)
        else:
            self.dismiss(False)


# ============================================================================
# Main TUI Application
# ============================================================================


class ConfigTUI(App):
    """Text User Interface for DevAIFlow configuration."""

    CSS_PATH = None  # Use inline CSS for now

    DEFAULT_CSS = """
    Screen {
        background: $surface;
    }

    Header {
        background: $primary;
        color: $text;
    }

    Footer {
        background: $panel;
    }

    TabbedContent {
        height: 1fr;
    }

    TabPane {
        padding: 1 2;
        height: 1fr;
    }

    .section-title {
        margin: 0 0 1 0;
        text-align: center;
    }

    .section-help {
        color: $text-muted;
        margin: 0 0 1 0;
    }

    .subsection-title {
        margin: 1 0 0 0;
    }

    .button-bar {
        height: auto;
        width: 100%;
        margin: 2 0 0 0;
        align: center middle;
    }

    .button-bar Button {
        margin: 0 1;
    }

    VerticalScroll {
        height: 1fr;
        min-height: 0;
        scrollbar-size: 1 1;
    }

    #tab_model_providers > VerticalScroll {
        height: 1fr;
        overflow-y: scroll;
    }

    #tab_model_providers > VerticalScroll > #profiles_list {
        height: auto;
    }

    .mode-indicator {
        height: 1;
        padding: 0 2;
        background: $panel;
        text-align: center;
        border-bottom: solid $primary;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", "Quit"),
        Binding("?", "help", "Help"),
        Binding("ctrl+s", "save", "Save"),
        Binding("ctrl+p", "preview", "Preview"),
        Binding("ctrl+t", "toggle_mode", "Toggle Mode"),
    ]

    TITLE = "DevAIFlow - Configuration"

    def __init__(self, advanced_mode: bool = False):
        """Initialize the TUI application.

        Args:
            advanced_mode: If True, start in Advanced Mode (file-based tabs)
        """
        super().__init__()
        self.config_loader = ConfigLoader()
        loaded_config = self.config_loader.load_config()
        if loaded_config is None:
            console.print("[red]Error: Could not load configuration[/red]")
            raise RuntimeError("Failed to load configuration")
        self.config: Config = loaded_config
        self.original_config = self.config.model_copy(deep=True)
        self._pending_config_files: Dict[Path, Any] = {}
        self.modified = False
        self.advanced_mode = advanced_mode

    def _get_model_provider_enforcement_source(self) -> Optional[str]:
        """Check if model_provider is enforced by enterprise, organization, or team config.

        Returns:
            "enterprise" if enforced by enterprise config
            "organization" if enforced by organization config
            "team" if enforced by team config
            None if user can choose
        """
        # Load enterprise, organization, and team configs to check if they enforce model_provider
        enterprise_config = self.config_loader._load_enterprise_config()
        organization_config = self.config_loader._load_organization_config()
        team_config = self.config_loader._load_team_config()

        if enterprise_config and enterprise_config.model_provider:
            return "enterprise"
        elif organization_config and organization_config.model_provider:
            return "organization"
        elif team_config and team_config.model_provider:
            return "team"
        else:
            return None

    def _get_profile_agent_backend(self) -> Optional[str]:
        """Return the adapter inferred from the selected/default model profile."""
        from devflow.utils.model_provider import get_profile_agent_backend

        return get_profile_agent_backend(self.config)

    def _get_effective_agent_backend(self) -> str:
        """Return the adapter selected by the active model profile."""
        return self._get_profile_agent_backend() or "claude"

    def compose(self) -> ComposeResult:
        """Compose the main TUI layout."""
        yield Header()

        # Mode indicator
        mode_text = "[bold cyan]Advanced Mode[/bold cyan] (Ctrl+T to switch to Simple)" if self.advanced_mode else "[bold green]Simple Mode[/bold green] (Ctrl+T to switch to Advanced)"
        yield Static(mode_text, id="mode_indicator", classes="mode-indicator")

        with TabbedContent(id="main_tabs"):
            if self.advanced_mode:
                # Advanced Mode: File-based tabs
                with TabPane("Enterprise", id="tab_enterprise"):
                    yield from self._compose_enterprise_tab()

                with TabPane("Organization", id="tab_organization"):
                    yield from self._compose_organization_tab()

                with TabPane("Team", id="tab_team"):
                    yield from self._compose_team_tab()

                with TabPane("User", id="tab_user"):
                    yield from self._compose_user_tab()
            else:
                # Simple Mode: Topic-based tabs (current)
                with TabPane("JIRA Integration", id="tab_jira"):
                    yield from self._compose_jira_tab()

                with TabPane("GitHub/GitLab", id="tab_github"):
                    yield from self._compose_github_tab()

                with TabPane("Repository & VCS", id="tab_repo"):
                    yield from self._compose_repo_tab()

                with TabPane("Workspaces", id="tab_workspaces"):
                    yield from self._compose_workspaces_tab()

                with TabPane("AI", id="tab_claude"):
                    yield from self._compose_claude_tab()

                with TabPane("Model Providers", id="tab_model_providers"):
                    yield from self._compose_model_providers_tab()

                with TabPane("Session Workflow", id="tab_workflow"):
                    yield from self._compose_session_workflow_tab()

                with TabPane("Advanced", id="tab_advanced"):
                    yield from self._compose_advanced_tab()

        yield Footer()

    def on_mount(self) -> None:
        """Set initial visibility of Claude-specific sections after mount."""
        # A model profile is authoritative when one is configured.
        self._on_agent_backend_changed(self._get_effective_agent_backend())

        # Also explicitly update API key visibility after mount
        # This ensures the field is properly rendered before we hide it
        self.set_timer(0.1, self._update_api_key_visibility)

    def _compose_jira_tab(self) -> ComposeResult:
        """Compose JIRA configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]JIRA Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure JIRA integration settings for ticket management",
                classes="section-help",
            )

            yield ConfigInput(
                "JIRA URL",
                "jira.url",
                value=self.config.jira.url,
                help_text="JIRA instance URL (e.g., https://jira.example.com)",
                required=True,
                validator=URLValidator(),
            )

            yield ConfigInput(
                "Project Key",
                "jira.project",
                value=self.config.jira.project or "",
                help_text="JIRA project key (e.g., PROJ, TEAM)",
            )

            # Get components from system_field_defaults if it exists
            components_value = None
            if self.config.jira.system_field_defaults and "components" in self.config.jira.system_field_defaults:
                components_list = self.config.jira.system_field_defaults["components"]
                # For dropdown, just use the first component if multiple are set
                if isinstance(components_list, list) and components_list:
                    components_value = components_list[0]
                elif isinstance(components_list, str):
                    components_value = components_list

            # Get available components from field mappings
            component_choices = []
            if self.config.jira.field_mappings:
                # Check for either component/s (server) or components (cloud)
                component_field = get_field_with_alias(self.config.jira.field_mappings, "components")
                if component_field and "allowed_values" in component_field:
                    # Extract component names from allowed_values
                    # allowed_values can be simple strings, dicts, or JSON-serialized strings
                    import json
                    for comp in component_field["allowed_values"]:
                        try:
                            # If it's a simple string (direct value)
                            if isinstance(comp, str):
                                # Try to parse as JSON first (for dict-like strings)
                                try:
                                    comp_dict = json.loads(comp.replace("'", '"'))
                                    if isinstance(comp_dict, dict) and "name" in comp_dict:
                                        component_choices.append((comp_dict["name"], comp_dict["name"]))
                                    else:
                                        # Not a dict, use string directly
                                        component_choices.append((comp, comp))
                                except (json.JSONDecodeError, ValueError):
                                    # Not JSON, use string directly
                                    component_choices.append((comp, comp))
                            # If it's already a dict
                            elif isinstance(comp, dict) and "name" in comp:
                                component_choices.append((comp["name"], comp["name"]))
                        except (KeyError, TypeError, ValueError):
                            # If parsing fails, skip this component
                            pass

            # If we have component choices, use a dropdown; otherwise use text input
            if component_choices:
                yield ConfigSelect(
                    "Component",
                    "jira.components",
                    choices=component_choices,
                    value=components_value,
                    help_text="Select default JIRA component for new issues",
                    allow_blank=True,
                )
            else:
                # Fallback to text input if no choices available
                components_value_str = ""
                if self.config.jira.system_field_defaults and "components" in self.config.jira.system_field_defaults:
                    components_list = self.config.jira.system_field_defaults["components"]
                    if isinstance(components_list, list):
                        components_value_str = ",".join(components_list)
                    else:
                        components_value_str = str(components_list)

                yield ConfigInput(
                    "Components",
                    "jira.components",
                    value=components_value_str,
                    help_text="Comma-separated list of JIRA components (e.g., ansible-saas,backend)",
                )

            yield Static("[bold]Custom Field Defaults[/bold]", classes="subsection-title")
            yield Static(
                "[dim]Set default values for custom fields that will be automatically applied when creating issues[/dim]",
                classes="section-help",
            )

            # Get available custom fields from field_mappings
            custom_field_choices = []
            field_mappings = self.config.jira.field_mappings or {}
            if field_mappings:
                for field_key, field_info in field_mappings.items():
                    # Skip system fields (those without customfield_ id)
                    if isinstance(field_info, dict) and "id" in field_info:
                        field_id = field_info["id"]
                        if isinstance(field_id, str) and field_id.startswith("customfield_"):
                            # This is a custom field
                            field_name = field_info.get("name", field_key)
                            custom_field_choices.append((field_name, field_key))

            # If we have discovered custom fields, show inputs for them
            if custom_field_choices:
                # Get current custom field defaults
                current_defaults = self.config.jira.custom_field_defaults or {}

                # Show inputs for common custom fields (workstream, etc.)
                for field_name, field_key in sorted(custom_field_choices):
                    current_value = current_defaults.get(field_key, "")

                    # Get allowed values if they exist
                    field_info = field_mappings.get(field_key, {})
                    allowed_values = field_info.get("allowed_values", [])

                    # If field has allowed values, use dropdown; otherwise use text input
                    if allowed_values and len(allowed_values) > 0:
                        # Create choices from allowed values
                        choices = []
                        for val in allowed_values:
                            if isinstance(val, dict) and "value" in val:
                                choices.append((val["value"], val["value"]))
                            elif isinstance(val, str):
                                choices.append((val, val))

                        if choices:
                            yield ConfigSelect(
                                field_name,
                                f"jira.custom_field_defaults.{field_key}",
                                choices=choices,
                                value=str(current_value) if current_value else None,
                                help_text=f"Default value for {field_name} field",
                                allow_blank=True,
                            )
                        else:
                            # Fallback to text input if choices parsing failed
                            yield ConfigInput(
                                field_name,
                                f"jira.custom_field_defaults.{field_key}",
                                value=str(current_value) if current_value else "",
                                help_text=f"Default value for {field_name} field",
                            )
                    else:
                        # No allowed values, use text input
                        yield ConfigInput(
                            field_name,
                            f"jira.custom_field_defaults.{field_key}",
                            value=str(current_value) if current_value else "",
                            help_text=f"Default value for {field_name} field",
                        )
            else:
                # No custom fields discovered yet
                yield Static(
                    "[dim]No custom fields discovered yet. Run 'daf config show --fields' to discover fields from your JIRA instance.[/dim]",
                    classes="section-help",
                )

            yield Static("[bold]Comment Visibility[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Comment Visibility Type",
                "jira.comment_visibility_type",
                choices=[("Group", "group"), ("Role", "role")],
                value=self.config.jira.comment_visibility_type if self.config.jira.comment_visibility_type else None,
                help_text="Choose 'group' for group-based or 'role' for role-based visibility",
                allow_blank=True,
            )

            # Show current selection context
            if self.config.jira.comment_visibility_type:
                visibility_hint = (
                    "Group name example: 'jira-users', 'developers', 'project-team'"
                    if self.config.jira.comment_visibility_type == "group"
                    else "Role name example: 'Administrators', 'Developers', 'Users'"
                )
            else:
                visibility_hint = "Group example: 'jira-users' | Role example: 'Administrators'"

            yield ConfigInput(
                "Comment Visibility Value",
                "jira.comment_visibility_value",
                value=self.config.jira.comment_visibility_value or "",
                help_text=visibility_hint,
            )

            yield Static(
                f"\n[dim]Current: {self.config.jira.comment_visibility_type or 'not set'} = "
                f"'{self.config.jira.comment_visibility_value or 'not set'}'[/dim]"
            )

            yield Static("[bold]Issue Tracker Workflow Prompts[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Auto-add issue summary",
                "prompts.auto_add_issue_summary",
                choices=[
                    ("Always add summary", "true"),
                    ("Never add summary", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_add_issue_summary),
                help_text="Automatically add session summary to issue tracker when completing (JIRA, GitHub, GitLab)",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Auto-update issue with PR/MR URL",
                "prompts.auto_update_jira_pr_url",
                choices=[
                    ("Always update", "true"),
                    ("Never update", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_update_jira_pr_url),
                help_text="Automatically update issue tracker with PR/MR URL when created (JIRA, GitHub, GitLab)",
                allow_blank=False,
            )

    def _compose_github_tab(self) -> ComposeResult:
        """Compose GitHub/GitLab configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]GitHub/GitLab Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure GitHub Issues and GitLab Issues integration for git-based issue tracking",
                classes="section-help",
            )

            yield Static(
                "[dim]Note: Most settings are auto-detected from git remotes. "
                "Repository is optional (defaults to git remote detection).[/dim]",
                classes="section-help",
            )

            yield ConfigInput(
                "GitHub API URL",
                "github.api_url",
                value=self.config.github.api_url if self.config.github else "https://api.github.com",
                help_text="GitHub API URL (default: https://api.github.com, or GitHub Enterprise URL)",
                required=False,
            )

            yield ConfigInput(
                "Default Repository",
                "github.repository",
                value=self.config.github.repository if self.config.github and self.config.github.repository else "",
                help_text="Default repository in owner/repo format (optional, auto-detects from git remote)",
            )

            # Default labels as comma-separated string
            default_labels_value = ""
            if self.config.github and self.config.github.default_labels:
                default_labels_value = ",".join(self.config.github.default_labels)

            yield ConfigInput(
                "Default Labels",
                "github.default_labels",
                value=default_labels_value,
                help_text="Comma-separated labels to add to all created issues (e.g., backend,devaiflow)",
            )

            yield Static("[bold]GitHub Workflow Settings[/bold]", classes="subsection-title")

            yield ConfigCheckbox(
                "Auto-close issues on complete",
                "github.auto_close_on_complete",
                value=self.config.github.auto_close_on_complete if self.config.github else False,
                help_text="Automatically close GitHub issues when session completes",
            )

            yield ConfigCheckbox(
                "Add status labels",
                "github.add_status_labels",
                value=self.config.github.add_status_labels if self.config.github else False,
                help_text="Add status labels (status: in-progress, status: in-review) when starting/completing sessions",
            )

            yield ConfigInput(
                "Native Start Status",
                "github.start_status",
                value=(
                    self.config.github.start_status
                    if self.config.github and self.config.github.start_status is not None
                    else "In progress"
                ),
                help_text="Native GitHub Issue Status to apply when opening a session (blank disables it)",
            )

            yield ConfigInput(
                "Start Status Label",
                "github.start_label",
                value=(
                    self.config.github.start_label
                    if self.config.github and self.config.github.start_label is not None
                    else "status: in-progress"
                ),
                help_text="Compatibility label used when Add status labels is enabled (blank disables it)",
            )

            yield ConfigInput(
                "Completion Label",
                "github.completion_label",
                value=self.config.github.completion_label if self.config.github else "status: in-review",
                help_text="Label to add when completing a session (only if 'Add status labels' is enabled)",
            )

            yield Static("[bold]Label Conventions[/bold]", classes="subsection-title")
            yield Static(
                "[dim]GitHub uses convention-based labels (optional, manually add via --labels flag):\n"
                "  • Issue types: bug, enhancement, task\n"
                "  • Priority: priority: high, priority: critical, priority: medium, priority: low\n"
                "  • Story points: points: 1, points: 2, points: 3, points: 5, points: 8\n"
                "  • Status: status: in-progress, status: in-review, status: blocked[/dim]",
                classes="section-help",
            )

            yield Static("[bold]GitHub/GitLab Differences[/bold]", classes="subsection-title")
            yield Static(
                "[dim]Compared to JIRA:\n"
                "  • No custom fields - uses labels for metadata\n"
                "  • Binary state (open/closed) + native Issue Statuses + labels\n"
                "  • Milestones instead of sprints\n"
                "  • No native hierarchy - use labels for epic tracking\n"
                "  • Repository auto-detected from git remote (upstream → origin priority)[/dim]",
                classes="section-help",
            )

    def _compose_repo_tab(self) -> ComposeResult:
        """Compose repository configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]Repository Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure repository workspace and detection settings",
                classes="section-help",
            )

            # Note: Workspace configuration now uses the workspaces list editor below
            # The old single workspace field has been removed

            yield Static("[bold]Detection Settings[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Detection Method",
                "repos.detection.method",
                choices=[
                    ("Keyword Match", "keyword_match"),
                    ("Prompt", "prompt"),
                    ("Fuzzy Search", "fuzzy"),
                ],
                value=self.config.repos.detection.method,
                help_text="Method for detecting which repository to use",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Detection Fallback",
                "repos.detection.fallback",
                choices=[
                    ("Prompt User", "prompt"),
                    ("Abort", "abort"),
                ],
                value=self.config.repos.detection.fallback,
                help_text="Fallback behavior when detection fails",
                allow_blank=False,
            )

            yield Static("\n[dim]Note: Keyword mappings must be configured manually in config.json[/dim]")

            yield Static("[bold]Git Workflow Settings[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Auto-checkout branch",
                "prompts.auto_checkout_branch",
                choices=[
                    ("Always checkout", "true"),
                    ("Never checkout", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_checkout_branch),
                help_text="Automatically checkout session's branch when opening",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Auto-sync with base branch",
                "prompts.auto_sync_with_base",
                choices=[
                    ("Always sync", "always"),
                    ("Never sync", "never"),
                    ("Prompt each time", "prompt"),
                ],
                value=self.config.prompts.auto_sync_with_base,
                help_text="Sync behavior when opening sessions",
                allow_blank=True,
            )

            yield ConfigSelect(
                "Default branch strategy",
                "prompts.default_branch_strategy",
                choices=[
                    ("Create from default branch (main/master)", "from_default"),
                    ("Create from current branch", "from_current"),
                ],
                value=self.config.prompts.default_branch_strategy,
                help_text="Default strategy for creating new branches",
                allow_blank=True,
            )

            yield ConfigSelect(
                "Use issue key as branch name",
                "prompts.use_issue_key_as_branch",
                choices=[
                    ("Use issue key only (e.g., proj-123 or 123)", "true"),
                    ("Use issue key + goal slug (e.g., proj-123-fix-bug)", "false"),
                ],
                value="true" if self.config.prompts.use_issue_key_as_branch else "false",
                help_text="For JIRA: use lowercase key (proj-123). For GitHub/GitLab: use number only (123)",
                allow_blank=False,
            )

            yield Static("[bold]Commit Behavior[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Auto-commit on complete",
                "prompts.auto_commit_on_complete",
                choices=[
                    ("Always commit", "true"),
                    ("Never commit", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_commit_on_complete),
                help_text="Automatically commit uncommitted changes when completing",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Auto-accept AI commit message",
                "prompts.auto_accept_ai_commit_message",
                choices=[
                    ("Always accept", "true"),
                    ("Never accept (write my own)", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_accept_ai_commit_message),
                help_text="Accept AI-generated commit messages without prompting",
                allow_blank=False,
            )

            yield Static("[bold]PR/MR Settings[/bold]", classes="subsection-title")

            yield ConfigInput(
                "PR/MR Template URL",
                "pr_template_url",
                value=self.config.pr_template_url or "",
                help_text="Optional: URL to PR/MR template. Three options: (1) Provide URL - AI fills template, (2) Leave empty - AI generates automatically, (3) Add template guidance to AGENTS.md/ORGANIZATION.md/TEAM.md",
                validator=URLValidator(),
            )

            yield ConfigSelect(
                "Auto-create PR/MR on complete",
                "prompts.auto_create_pr_on_complete",
                choices=[
                    ("Always create PR/MR", "true"),
                    ("Never create PR/MR", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_create_pr_on_complete),
                help_text="Automatically create PR/MR when completing",
                allow_blank=False,
            )

            yield ConfigSelect(
                "PR/MR creation status",
                "prompts.auto_create_pr_status",
                choices=[
                    ("Always draft", "draft"),
                    ("Always ready for review", "ready"),
                    ("Prompt each time", "prompt"),
                ],
                value=self.config.prompts.auto_create_pr_status,
                help_text="Default status when creating PR/MR (draft or ready for review)",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Auto-push to remote",
                "prompts.auto_push_to_remote",
                choices=[
                    ("Always push to remote", "true"),
                    ("Never push to remote", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_push_to_remote),
                help_text="Automatically push branch to remote when completing session",
                allow_blank=False,
            )

            yield ConfigSelect(
                "Auto-select target branch",
                "prompts.auto_select_target_branch",
                choices=[
                    ("Always use default branch", "true"),
                    ("Never select target branch", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_select_target_branch),
                help_text="Select target branch (e.g., release/2.5) when creating PR/MR",
                allow_blank=False,
            )

    def _compose_claude_tab(self) -> ComposeResult:
        """Compose AI configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]AI Agent Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure your AI coding assistant and related features",
                classes="section-help",
            )

            profile_agent_backend = self._get_profile_agent_backend()
            effective_agent_backend = profile_agent_backend or "claude"

            if profile_agent_backend:
                agent_display_name = {
                    "claude": "Claude Code",
                    "ollama": "Ollama + Claude Code",
                    "codex": "Codex",
                    "opencode": "OpenCode",
                    "kilo": "Kilo Code",
                }.get(profile_agent_backend, profile_agent_backend)
                yield Static(
                    f"[bold]Profile-selected adapter:[/bold] {agent_display_name}\n"
                    "[dim]The active model profile determines this adapter. Select another profile to change it.[/dim]",
                    classes="section-help",
                )
            else:
                yield Static(
                    "[yellow]No model profile is configured. Add a profile in the Model Providers tab to select a provider and agent.[/yellow]",
                    classes="section-help",
                )

            # Claude-specific settings (only shown when Claude is selected)
            is_claude = effective_agent_backend == "claude"

            # GCP Vertex AI Section (Claude only)
            with Vertical(id="claude_vertex_ai_section"):
                yield Static("[bold]GCP Vertex AI (Claude only)[/bold]", classes="subsection-title")

                # Check if Vertex AI is available
                vertex_available = _is_vertex_ai_available()

                if vertex_available:
                    # Vertex AI is available - show region selector
                    vertex_regions = _get_vertex_ai_regions()
                    yield ConfigSelect(
                        "GCP Vertex AI Region",
                        "gcp_vertex_region",
                        choices=vertex_regions,
                        value=self.config.gcp_vertex_region if self.config.gcp_vertex_region else None,
                        help_text="Select the GCP region for Claude on Vertex AI (leave empty to use default)",
                        allow_blank=True,
                    )
                else:
                    # Vertex AI not available - show disabled field with explanation
                    yield Static(
                        "[dim]GCP Vertex AI Region: [italic]Not available[/italic][/dim]\n"
                        "[dim]This setting is only available when using Claude Code with GCP Vertex AI.[/dim]\n"
                        "[dim]Set CLAUDE_CODE_USE_VERTEX environment variable to enable this feature.[/dim]"
                    )

            # Ollama-specific settings (only shown when Ollama is selected)
            is_ollama = effective_agent_backend in ("ollama", "ollama-claude")

            with Vertical(id="ollama_section"):
                yield Static("[bold]Ollama Configuration (Ollama only)[/bold]", classes="subsection-title")

                if is_ollama:
                    # Ollama is selected - show configuration
                    yield ConfigInput(
                        "Default Model",
                        "ollama.default_model",
                        value=self.config.ollama.default_model if self.config.ollama and self.config.ollama.default_model else "",
                        help_text="Default Ollama model to use (e.g., 'qwen3-coder', 'llama3.3'). Leave empty to use Ollama's default.",
                    )
                    yield Static(
                        "[dim]Popular models: qwen3-coder, llama3.3, codellama, mistral[/dim]\n"
                        "[dim]Use 'ollama list' to see available models[/dim]\n"
                        "[dim]Install models with 'ollama pull <model-name>'[/dim]",
                        classes="section-help",
                    )
                else:
                    # Ollama not selected - show disabled field
                    yield Static(
                        "[dim]Ollama Configuration: [italic]Not available[/italic][/dim]\n"
                        "[dim]This setting is only available when Ollama is selected as the AI agent.[/dim]"
                    )

            yield Static("[bold]Session Summary[/bold]", classes="subsection-title")
            yield Static(
                "[dim]Note: AI-powered summaries only work with Claude Code. "
                "Other agents automatically use local mode (git-based).[/dim]",
                classes="section-help",
            )

            yield ConfigSelect(
                "Summary Mode",
                "session_summary.mode",
                choices=[
                    ("Local only", "local"),
                    ("AI-powered (Claude only)", "ai"),
                    ("Both local and AI (Claude only)", "both"),
                ],
                value=self.config.session_summary.mode,
                help_text="How to generate session summaries on completion",
                allow_blank=False,
            )

            # API Key field - always compose it, visibility controlled later
            # Must be composed first before we can hide it
            yield ConfigInput(
                "API Key Environment Variable",
                "session_summary.api_key_env",
                value=self.config.session_summary.api_key_env,
                help_text="Name of environment variable with Anthropic API key",
                id="session_summary_api_key_field",
            )

            # Claude-only sections
            with Vertical(id="claude_slash_commands_section"):
                yield Static("[bold]Claude Code Slash Commands (Claude only)[/bold]", classes="subsection-title")
                yield Static(
                    "Bundled slash commands provide helpful prompts for multi-conversation sessions. "
                    "Use Upgrade Skills to update the configured AI agents.",
                    classes="section-help",
                )

                with Horizontal(classes="button-bar"):
                    yield Button("Upgrade Skills", variant="primary", id="upgrade_commands")

            with Vertical(id="claude_multi_conversation_section"):
                yield Static("[bold]Multi-Conversation Sessions (Claude only)[/bold]", classes="subsection-title")

                yield ConfigSelect(
                    "Auto-load related conversations prompt",
                    "prompts.auto_load_related_conversations",
                    choices=[
                        ("Enable auto-load prompt", "true"),
                        ("Disable auto-load prompt", "false"),
                    ],
                    value="true" if self.config.prompts.auto_load_related_conversations else "false",
                    help_text="Prompt Claude to read conversations from other repositories in multi-project sessions",
                    allow_blank=False,
                )

            yield Static("[bold]AI Agent Behavior[/bold]", classes="subsection-title")

            # Use auto_launch_agent if set, otherwise fall back to auto_launch_claude for backward compatibility
            auto_launch_value = (
                self.config.prompts.auto_launch_agent
                if self.config.prompts.auto_launch_agent is not None
                else self.config.prompts.auto_launch_claude
            )

            yield ConfigSelect(
                "Auto-launch AI Agent",
                "prompts.auto_launch_agent",
                choices=[
                    ("Always launch", "true"),
                    ("Never launch", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(auto_launch_value),
                help_text="Automatically launch your selected AI agent when creating or opening sessions",
                allow_blank=False,
            )

            yield Static("[bold]Testing Preferences[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Show unit testing instructions",
                "prompts.show_prompt_unit_tests",
                choices=[
                    ("Show testing instructions", "true"),
                    ("Hide testing instructions", "false"),
                ],
                value="true" if self.config.prompts.show_prompt_unit_tests else "false",
                help_text="Show unit testing instructions in initial prompt for development sessions",
                allow_blank=False,
            )

            # Context Files section (placed last due to dynamic size)
            yield Static("[bold]Context Files[/bold]", classes="subsection-title")
            yield Static(
                "Configure additional context files to include in initial prompts. "
                "AGENTS.md and CLAUDE.md are always included if they exist.",
                classes="section-help",
            )

            # Container for context file entries (will be updated dynamically)
            # Only show non-hidden files (skills are auto-managed and marked as hidden)
            with Vertical(id="context_files_list"):
                visible_files = [f for f in self.config.context_files.files if not f.hidden]
                if visible_files:
                    for idx, ctx_file in enumerate(self.config.context_files.files):
                        if not ctx_file.hidden:
                            yield ContextFileEntry(idx, ctx_file)
                else:
                    yield Static("[dim]No additional context files configured[/dim]", id="empty_message")

            # Add button
            with Horizontal(classes="button-bar"):
                yield Button("Add Context File", variant="success", id="add_context_file")

    def _compose_model_providers_tab(self) -> ComposeResult:
        """Compose model providers configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]Model Provider Profiles[/bold cyan]", classes="section-title")
            yield Static(
                "A model profile selects the provider, model, and agent adapter. "
                "Choose a default profile here or override it per session with --model-profile. "
                "Local llama.cpp, Ollama, "
                "and MLX profiles require an API URL.",
                classes="section-help",
            )

            # Check if model_provider is enforced by enterprise or team
            provider_enforced_by = self._get_model_provider_enforcement_source()

            if provider_enforced_by:
                # Model provider is enforced - show as read-only
                yield Static(
                    f"[yellow]⚠ Model provider configuration is enforced by {provider_enforced_by} configuration[/yellow]\n"
                    f"[dim]Users cannot modify model provider profiles or default profile selection.[/dim]\n"
                    f"[dim]Contact your {provider_enforced_by} administrator to request changes.[/dim]",
                    classes="section-help",
                )

            yield Static("[bold]Available Profiles[/bold]", classes="subsection-title")

            # Container for profile entries (will be updated dynamically)
            with Vertical(id="profiles_list"):
                if hasattr(self.config, 'model_provider') and self.config.model_provider and self.config.model_provider.profiles:
                    default_profile = get_default_profile_name(self.config)
                    for profile_name, profile_data in self.config.model_provider.profiles.items():
                        is_default = (profile_name == default_profile)
                        yield ModelProviderProfileEntry(
                            profile_name,
                            profile_data.model_dump(),
                            is_default=is_default,
                            enforced=bool(provider_enforced_by),
                        )
                else:
                    yield Static(
                        "[dim]No profiles configured. Add your first profile below.[/dim]",
                        id="empty_profiles_message"
                    )

            # Add button (disabled if enforced)
            with Horizontal(classes="button-bar"):
                yield Button("Add Profile", variant="success", id="add_profile", disabled=bool(provider_enforced_by))

            # Help text
            help_text = "\n[dim]Tips:[/dim]\n"
            if not provider_enforced_by:
                help_text += (
                    "[dim]• Default profile (marked with ⭐) is used unless overridden[/dim]\n"
                    "[dim]• Override per session: daf open NAME --model-profile profile-name[/dim]\n"
                    "[dim]• Each profile contains its provider and agent/IDE adapter[/dim]\n"
                    "[dim]• Click 'Validate' to run checks and optional provider model verification[/dim]\n"
                    "[dim]• --model changes only the session model; utility models below are unaffected[/dim]\n"
                    "[dim]• The 'anthropic' profile is the base fallback and cannot be deleted[/dim]\n"
                    "[dim]• See docs/alternative-model-providers.md for setup guides[/dim]"
                )
            else:
                help_text += (
                    f"[dim]• Model provider configuration is managed by {provider_enforced_by} administrators[/dim]\n"
                    f"[dim]• View-only access - changes must be made in {provider_enforced_by} configuration files[/dim]"
                )

            yield Static(help_text, classes="section-help")

    def _compose_workspaces_tab(self) -> ComposeResult:
        """Compose workspaces configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]Workspace Management[/bold cyan]", classes="section-title")
            yield Static(
                "Manage multiple workspace directories for concurrent multi-branch development. "
                "The last-used workspace (marked with ⭐) is automatically selected for new sessions.",
                classes="section-help",
            )

            # Container for workspace entries (will be updated dynamically)
            with Vertical(id="workspaces_list"):
                if self.config.repos.workspaces:
                    last_used = self.config.repos.last_used_workspace
                    for idx, workspace in enumerate(self.config.repos.workspaces):
                        is_last_used = (workspace.name == last_used)
                        yield WorkspaceEntry(idx, workspace, is_last_used=is_last_used)
                else:
                    yield Static(
                        "[dim]No workspaces configured. Add your first workspace to get started.[/dim]",
                        id="empty_workspaces_message"
                    )

            # Add button
            with Horizontal(classes="button-bar"):
                yield Button("Add Workspace", variant="success", id="add_workspace")

            # Help text
            yield Static(
                "\n[dim]Tips:[/dim]\n"
                "[dim]• Click 'Use This' to set a workspace as your default (last-used)[/dim]\n"
                "[dim]• The last-used workspace is automatically selected when creating new sessions[/dim]\n"
                "[dim]• Use the -w flag to override the last-used workspace per session[/dim]",
                classes="section-help"
            )

    def _compose_session_workflow_tab(self) -> ComposeResult:
        """Compose session workflow configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]Session Workflow Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure automation and behavior for session lifecycle",
                classes="section-help",
            )

            yield Static("[bold]Session Lifecycle[/bold]", classes="subsection-title")

            yield ConfigSelect(
                "Auto-complete on exit",
                "prompts.auto_complete_on_exit",
                choices=[
                    ("Always run daf complete", "true"),
                    ("Never run daf complete", "false"),
                    ("Prompt each time", "prompt"),
                ],
                value=_bool_to_choice(self.config.prompts.auto_complete_on_exit),
                help_text="Automatically run 'daf complete' when Claude Code session exits",
                allow_blank=False,
            )

            yield Static("[bold]Time Tracking[/bold]", classes="subsection-title")

            yield ConfigCheckbox(
                "Enable Time Tracking",
                "jira.time_tracking",
                value=self.config.jira.time_tracking,
                help_text="Track time spent on work sessions",
            )

            yield Static("[bold]Concurrent Sessions[/bold]", classes="subsection-title")
            yield Static(
                "Control behavior when another session is already active in the same project and workspace",
                classes="section-help",
            )

            yield ConfigSelect(
                "Conflict Detection Mode",
                "concurrency.mode",
                choices=[
                    ("Strict (block concurrent sessions)", "strict"),
                    ("Analyze (check file overlap, suggest clone)", "analyze"),
                    ("Permissive (always offer clone)", "permissive"),
                ],
                value=self.config.concurrency.mode,
                help_text="How to handle concurrent session conflicts. 'strict' blocks (current behavior), "
                          "'analyze' checks for file overlap before offering a clone, "
                          "'permissive' always offers to clone.",
                allow_blank=False,
            )

            yield ConfigInput(
                "Auto-Clone Path (optional)",
                "concurrency.auto_clone_path",
                value=self.config.concurrency.auto_clone_path or "",
                help_text="Override directory for auto-clones (default: ~/.cache/devaiflow/clones/)",
            )

            yield ConfigCheckbox(
                "Cleanup on Complete",
                "concurrency.cleanup_on_complete",
                value=self.config.concurrency.cleanup_on_complete,
                help_text="Automatically remove auto-cloned directories when session completes",
            )

    def _compose_advanced_tab(self) -> ComposeResult:
        """Compose advanced configuration tab content."""
        with VerticalScroll():
            yield Static("[bold cyan]Advanced Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Configure advanced settings",
                classes="section-help",
            )

            yield Static("[bold]Update Checker[/bold]", classes="subsection-title")
            yield Static(
                "Configure automatic version update checking from GitLab releases",
                classes="section-help",
            )

            yield ConfigInput(
                "Update Checker Timeout (seconds)",
                "update_checker_timeout",
                value=str(self.config.update_checker_timeout),
                help_text="Timeout in seconds for checking GitLab for new versions (default: 10)",
                validator=Integer(minimum=1, maximum=60),
            )

            # Note: Patches section removed - patch system deprecated
            # Configuration now uses the split format (backends/jira.json,
            # enterprise.json, organization.json, team.json, config.json)

    # Note: _compose_patches_tab() removed - patch system deprecated
    # Configuration now uses the split format (backends/jira.json,
    # enterprise.json, organization.json, team.json, config.json)

    def action_help(self) -> None:
        """Show help screen."""
        self.push_screen(HelpScreen())

    def action_preview(self) -> None:
        """Show configuration preview."""
        # Collect current values from all inputs
        self._collect_values()
        self.push_screen(PreviewScreen(self.config))

    def _save_config(self, success_message: str, failure_message: str) -> bool:
        """Persist the current configuration and update the dirty-state snapshot."""
        try:
            if self._pending_config_files:
                self.config_loader.save_config(
                    self.config,
                    additional_files=self._pending_config_files,
                )
            else:
                self.config_loader.save_config(self.config)
        except Exception as e:
            self.notify(f"{failure_message}: {e}", severity="error")
            self.modified = True
            return False

        self.notify(success_message, severity="information")
        self._pending_config_files.clear()
        self.modified = False
        self.original_config = self.config.model_copy(deep=True)
        return True

    def action_save(self) -> None:
        """Save configuration changes."""
        # Collect all values from inputs
        self._collect_values()

        # Validate
        validation_errors = self._validate_all()
        if validation_errors:
            error_msg = "Validation errors:\n" + "\n".join(f"- {err}" for err in validation_errors)
            self.notify(error_msg, severity="error", timeout=10)
            return

        self._save_config(
            "Configuration saved successfully!",
            "Failed to save configuration",
        )

    def action_toggle_mode(self) -> None:
        """Toggle between Simple and Advanced mode."""
        try:
            # Collect current values before exit
            self._collect_values()

            # Save current config if modified
            if self.modified and not self._save_config(
                "Configuration saved", "Failed to save before mode switch"
            ):
                return

            # Exit with return value to indicate mode to restart in
            new_mode = not self.advanced_mode
            mode_name = "Advanced" if new_mode else "Simple"
            self.notify(f"Switching to {mode_name} Mode...", severity="information")
            self.exit({"restart_mode": "advanced" if new_mode else "simple"})
        except Exception as e:
            self.notify(f"Toggle mode failed: {e}", severity="error")

    async def action_quit(self) -> None:
        """Quit the application."""
        if self.modified:
            # TODO: Add confirmation dialog
            self.notify("Unsaved changes will be lost!", severity="warning")
        self.exit()

    def on_context_file_entry_edit_pressed(self, message: ContextFileEntry.EditPressed) -> None:
        """Handle edit button press on context file entry.

        Args:
            message: The edit pressed message containing index and context file
        """
        def handle_edit_result(result):
            """Handle the result from the edit screen."""
            if result:
                ctx_file, index = result
                # Update the context file in config
                if 0 <= index < len(self.config.context_files.files):
                    self.config.context_files.files[index] = ctx_file
                    self._refresh_context_files_list()
                    self.notify(f"Updated context file: {ctx_file.path}", severity="information")
                    self.modified = True

        self.push_screen(
            AddContextFileScreen(existing_file=message.context_file, index=message.index),
            handle_edit_result
        )

    def on_context_file_entry_remove_pressed(self, message: ContextFileEntry.RemovePressed) -> None:
        """Handle remove button press on context file entry.

        Args:
            message: The remove pressed message containing index
        """
        # Remove the context file from config
        if 0 <= message.index < len(self.config.context_files.files):
            removed_file = self.config.context_files.files.pop(message.index)
            self._refresh_context_files_list()
            self.notify(f"Removed context file: {removed_file.path}", severity="information")
            self.modified = True

    def on_workspace_entry_edit_pressed(self, message: WorkspaceEntry.EditPressed) -> None:
        """Handle edit button press on workspace entry.

        Args:
            message: The edit pressed message containing index and workspace
        """
        def handle_edit_result(result):
            """Handle the result from the edit screen."""
            if result:
                workspace, index = result
                # Update the workspace in config
                if 0 <= index < len(self.config.repos.workspaces):
                    # Check if name changed and it's the last_used workspace
                    old_workspace = self.config.repos.workspaces[index]
                    if (old_workspace.name == self.config.repos.last_used_workspace and
                        old_workspace.name != workspace.name):
                        # Update last_used_workspace to new name
                        self.config.repos.last_used_workspace = workspace.name

                    self.config.repos.workspaces[index] = workspace
                    self._refresh_workspaces_list()
                    self.notify(f"Updated workspace: {workspace.name}", severity="information")
                    self.modified = True

        self.push_screen(
            AddEditWorkspaceScreen(existing_workspace=message.workspace, index=message.index),
            handle_edit_result
        )

    def on_workspace_entry_remove_pressed(self, message: WorkspaceEntry.RemovePressed) -> None:
        """Handle remove button press on workspace entry.

        Args:
            message: The remove pressed message containing index
        """
        # Remove the workspace from config
        if 0 <= message.index < len(self.config.repos.workspaces):
            removed_workspace = self.config.repos.workspaces.pop(message.index)

            # If this was the last_used workspace, update to first remaining workspace
            if removed_workspace.name == self.config.repos.last_used_workspace:
                if self.config.repos.workspaces:
                    self.config.repos.last_used_workspace = self.config.repos.workspaces[0].name
                else:
                    self.config.repos.last_used_workspace = None

            self._refresh_workspaces_list()
            self.notify(f"Removed workspace: {removed_workspace.name}", severity="information")
            self.modified = True

    def on_workspace_entry_set_as_last_used_pressed(self, message: WorkspaceEntry.SetAsLastUsedPressed) -> None:
        """Handle set as last used button press on workspace entry.

        Args:
            message: The set as last used message containing workspace name
        """
        self.config.repos.last_used_workspace = message.workspace_name
        self._refresh_workspaces_list()
        self.notify(f"Set '{message.workspace_name}' as last-used workspace", severity="information")
        self.modified = True

    def on_model_provider_profile_entry_edit_pressed(self, message: ModelProviderProfileEntry.EditPressed) -> None:
        """Handle edit button press on profile entry.

        Args:
            message: The edit pressed message containing profile name and data
        """
        # Check if model_provider is enforced
        enforcement_source = self._get_model_provider_enforcement_source()
        if enforcement_source:
            self.notify(
                f"Cannot edit profile: Model provider is enforced by {enforcement_source} configuration",
                severity="error",
                timeout=5
            )
            return

        def handle_edit_result(result):
            """Handle the result from the edit screen."""
            if result:
                profile_name, profile_data = result

                # Convert dict to ModelProviderProfile object
                from devflow.config.models import ModelProviderProfile
                profile_obj = ModelProviderProfile(**profile_data)

                # Update the profile in config
                if self.config.model_provider and profile_name in self.config.model_provider.profiles:
                    # Check if name changed and it's the default profile
                    if (message.profile_name == self.config.model_provider.default_profile and
                        message.profile_name != profile_name):
                        # Update default_profile to new name
                        self.config.model_provider.default_profile = profile_name

                    # Remove old profile if name changed
                    if message.profile_name != profile_name:
                        del self.config.model_provider.profiles[message.profile_name]

                    self.config.model_provider.profiles[profile_name] = profile_obj
                    self._refresh_profiles_list()
                    self.notify(f"Updated profile: {profile_name}", severity="information")
                    self.modified = True

        # Convert ModelProviderProfile object to dict for the edit screen
        profile_dict = message.profile_data.model_dump() if hasattr(message.profile_data, 'model_dump') else message.profile_data

        self.push_screen(
            AddEditProfileScreen(existing_name=message.profile_name, existing_profile=profile_dict),
            handle_edit_result
        )

    def on_model_provider_profile_entry_validate_pressed(
        self, message: ModelProviderProfileEntry.ValidatePressed
    ) -> None:
        """Validate a profile after an explicit click without changing it.

        The profile is copied by the shared validator before any checks run.
        Remote verification is therefore limited to this button action and
        cannot be triggered by opening, editing, or saving a profile.

        Args:
            message: The validate pressed message containing profile name/data.
        """
        profile: Optional[Union[ModelProviderProfile, Dict[str, Any]]] = None
        if self.config.model_provider:
            profile = self.config.model_provider.profiles.get(message.profile_name)
        profile = profile or message.profile_data
        if profile is None:
            self.notify(f"Profile not found: {message.profile_name}", severity="error")
            return

        self.notify(f"Validating profile '{message.profile_name}'...", severity="information")
        try:
            result = validate_model_provider_profile(profile, verify_remote=True)
        except Exception:
            # Do not echo an unexpected exception: a provider library may
            # include request details or credential material in its message.
            result = ModelProviderValidationResult(
                profile_name=message.profile_name,
                issues=["Profile validation could not be completed safely."],
            )

        self.push_screen(ProfileValidationScreen(message.profile_name, result))

    def on_model_provider_profile_entry_remove_pressed(self, message: ModelProviderProfileEntry.RemovePressed) -> None:
        """Handle remove button press on profile entry.

        Args:
            message: The remove pressed message containing profile name
        """
        # Check if model_provider is enforced
        enforcement_source = self._get_model_provider_enforcement_source()
        if enforcement_source:
            self.notify(
                f"Cannot remove profile: Model provider is enforced by {enforcement_source} configuration",
                severity="error",
                timeout=5
            )
            return

        # Remove the profile from config
        if self.config.model_provider and message.profile_name in self.config.model_provider.profiles:
            del self.config.model_provider.profiles[message.profile_name]

            # If this was the default profile, select another configured profile.
            if message.profile_name == self.config.model_provider.default_profile:
                self.config.model_provider.default_profile = (
                    next(iter(self.config.model_provider.profiles), "")
                )

            self._refresh_profiles_list()
            self.notify(f"Removed profile: {message.profile_name}", severity="information")
            self.modified = True

    def on_model_provider_profile_entry_set_as_default_pressed(self, message: ModelProviderProfileEntry.SetAsDefaultPressed) -> None:
        """Handle set as default button press on profile entry.

        Args:
            message: The set as default message containing profile name
        """
        # Check if model_provider is enforced
        enforcement_source = self._get_model_provider_enforcement_source()
        if enforcement_source:
            self.notify(
                f"Cannot change default profile: Model provider is enforced by {enforcement_source} configuration",
                severity="error",
                timeout=5
            )
            return

        if self.config.model_provider:
            self.config.model_provider.default_profile = message.profile_name
            self._refresh_profiles_list()
            self.notify(f"Set '{message.profile_name}' as default profile", severity="information")
            self.modified = True
            self._save_config(
                "Model provider default saved",
                "Failed to save model provider default",
            )

    def on_input_changed(self, event: Input.Changed) -> None:
        """Handle input change events.

        Args:
            event: The input changed event
        """
        # Check if it's the workspace input
        if event.input.id == "input_repos_workspace":
            self._on_workspace_changed(event.value)

    def on_select_changed(self, event: Select.Changed) -> None:
        """Handle select dropdown changes.

        Args:
            event: The select changed event
        """
        # Check if it's the summary mode select
        if event.select.id == "select_session_summary_mode":
            if isinstance(event.value, str):
                self._on_summary_mode_changed(event.value)

    def _on_agent_backend_changed(self, agent_backend: str) -> None:
        """Handle agent backend selection changes.

        Shows/hides Claude-specific and Ollama-specific sections based on selected agent.

        Args:
            agent_backend: The selected agent backend value
        """
        is_claude = agent_backend == "claude"
        is_ollama = agent_backend in ("ollama", "ollama-claude")

        # Toggle visibility of Claude-specific sections
        try:
            # GCP Vertex AI section
            vertex_section = self.query_one("#claude_vertex_ai_section", Vertical)
            vertex_section.display = is_claude

            # Slash Commands section
            slash_commands_section = self.query_one("#claude_slash_commands_section", Vertical)
            slash_commands_section.display = is_claude

            # Multi-Conversation Sessions section
            multi_conv_section = self.query_one("#claude_multi_conversation_section", Vertical)
            multi_conv_section.display = is_claude

            # Ollama Configuration section
            ollama_section = self.query_one("#ollama_section", Vertical)
            ollama_section.display = is_ollama

            # Update API key visibility (depends on both agent and summary mode)
            self._update_api_key_visibility()

        except NoMatches:
            # Sections might not exist yet during initial composition
            pass

    def _on_summary_mode_changed(self, summary_mode: str) -> None:
        """Handle summary mode selection changes.

        Shows/hides API key field based on summary mode (only for AI modes).

        Args:
            summary_mode: The selected summary mode value
        """
        # Update API key visibility (depends on both agent and summary mode)
        self._update_api_key_visibility()

    def _update_api_key_visibility(self) -> None:
        """Update API key field visibility based on agent backend and summary mode.

        API key should only be visible when:
        - Agent is Claude Code AND
        - Summary mode is "ai" or "both"
        """
        try:
            # Get current values
            agent_backend = self._get_effective_agent_backend()

            # Try to get summary mode from select widget
            try:
                summary_mode_select = self.query_one("#select_session_summary_mode", Select)
                summary_mode = summary_mode_select.value if isinstance(summary_mode_select.value, str) else "local"
            except NoMatches:
                # Fallback to config value if widget not found
                summary_mode = self.config.session_summary.mode

            # Show API key only if Claude + AI mode
            is_claude = agent_backend == "claude"
            needs_api_key = summary_mode in ("ai", "both")
            should_show = is_claude and needs_api_key

            api_key_field = self.query_one("#session_summary_api_key_field", ConfigInput)
            api_key_field.display = should_show

        except NoMatches:
            # Field might not exist yet during initial composition
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button press events.

        Args:
            event: The button pressed event
        """
        if event.button.id == "add_context_file":
            def handle_add_result(result):
                """Handle the result from the add screen."""
                if result:
                    ctx_file, _ = result
                    # Add the new context file to config
                    self.config.context_files.files.append(ctx_file)
                    self._refresh_context_files_list()
                    self.notify(f"Added context file: {ctx_file.path}", severity="information")
                    self.modified = True

            self.push_screen(AddContextFileScreen(), handle_add_result)

        elif event.button.id == "add_workspace":
            def handle_add_workspace_result(result):
                """Handle the result from the add workspace screen."""
                if result:
                    workspace, _ = result
                    # Check if workspace name already exists
                    if any(w.name == workspace.name for w in self.config.repos.workspaces):
                        self.notify(f"Workspace '{workspace.name}' already exists", severity="error")
                        return

                    # Add the new workspace to config
                    self.config.repos.workspaces.append(workspace)

                    # If this is the first workspace, set it as last_used
                    if len(self.config.repos.workspaces) == 1:
                        self.config.repos.last_used_workspace = workspace.name

                    self._refresh_workspaces_list()
                    self.notify(f"Added workspace: {workspace.name}", severity="information")
                    self.modified = True

            self.push_screen(AddEditWorkspaceScreen(), handle_add_workspace_result)

        elif event.button.id == "add_profile":
            # Check if model_provider is enforced
            enforcement_source = self._get_model_provider_enforcement_source()
            if enforcement_source:
                self.notify(
                    f"Cannot add profile: Model provider is enforced by {enforcement_source} configuration",
                    severity="error",
                    timeout=5
                )
                return

            def handle_template_selection(template_id):
                """Handle template selection - show profile form with selected template."""
                if template_id:
                    def handle_add_profile_result(result):
                        """Handle the result from the add profile screen."""
                        if result:
                            profile_name, profile_data = result

                            # Initialize model_provider if it doesn't exist
                            if not self.config.model_provider:
                                from devflow.config.models import ModelProviderConfig
                                self.config.model_provider = ModelProviderConfig(
                                    default_profile=profile_name,
                                    profiles={}
                                )

                            # Check if profile name already exists
                            if profile_name in self.config.model_provider.profiles:
                                self.notify(f"Profile '{profile_name}' already exists", severity="error")
                                return

                            # Convert dict to ModelProviderProfile object
                            from devflow.config.models import ModelProviderProfile
                            profile_obj = ModelProviderProfile(**profile_data)

                            # Add the new profile
                            self.config.model_provider.profiles[profile_name] = profile_obj
                            if len(self.config.model_provider.profiles) == 1:
                                self.config.model_provider.default_profile = profile_name

                            self._refresh_profiles_list()
                            self.notify(f"Added profile: {profile_name}", severity="information")
                            self.modified = True
                            self._save_config(
                                "Model provider profile saved",
                                "Failed to save model provider profile",
                            )

                    # Show profile form with selected template
                    self.push_screen(AddEditProfileScreen(template_id=template_id), handle_add_profile_result)

            # First show template selection screen
            self.push_screen(TemplateSelectionScreen(), handle_template_selection)

        elif event.button.id == "upgrade_commands":
            self._handle_upgrade_commands()

    def _handle_upgrade_commands(self) -> None:
        """Handle the upgrade skills button press.

        Upgrades bundled skills for the configured or detected AI agents.
        """
        from devflow.agent.skill_directories import detect_configured_agents
        from devflow.utils.claude_commands import install_skills_to_agents

        agents = detect_configured_agents(config=self.config)
        agent_config = getattr(self.config, "agent", None)
        install_level = getattr(agent_config, "install_level", "global") or "global"
        if install_level not in ("global", "project", "both"):
            install_level = "global"

        project_path = None
        if install_level in ("project", "both"):
            repos = getattr(self.config, "repos", None)
            workspace_path = (
                repos.get_default_workspace_path()
                if repos and hasattr(repos, "get_default_workspace_path")
                else None
            )
            if not workspace_path:
                self.notify(
                    "Error upgrading skills: project-level installation requires a configured workspace",
                    severity="error",
                )
                return
            project_path = Path(workspace_path).expanduser().resolve()

        self.notify(
            f"Upgrading skills for {', '.join(agents)}...",
            severity="information",
        )

        all_changed = []
        all_up_to_date = []
        all_failed = []

        try:
            results = install_skills_to_agents(
                agents=agents,
                level=install_level,
                project_path=project_path,
                skip_confirmation=True,
                quiet=True,
            )
            for changed, up_to_date, failed in results.values():
                all_changed.extend(changed)
                all_up_to_date.extend(up_to_date)
                all_failed.extend(failed)

            # Provide summary feedback
            if all_changed:
                self.notify(
                    f"✓ Upgraded {len(all_changed)} skill(s) for {', '.join(agents)}",
                    severity="information",
                )
            elif all_up_to_date:
                self.notify("✓ All skills are up-to-date", severity="information")

            if all_failed:
                self.notify(f"✗ Failed to upgrade {len(all_failed)} skill(s)", severity="error")

        except Exception as e:
            self.notify(f"Error upgrading skills: {e}", severity="error")

    def _refresh_context_files_list(self) -> None:
        """Refresh the context files list display after add/edit/remove.

        Only shows non-hidden files. Hidden files are auto-managed (like skills)
        and should not be shown in the TUI.
        """
        # Get the context files list container
        try:
            list_container = self.query_one("#context_files_list", Vertical)

            # Remove all existing children
            list_container.remove_children()

            # Re-add only non-hidden context file entries
            visible_files = [f for f in self.config.context_files.files if not f.hidden]
            if visible_files:
                for idx, ctx_file in enumerate(self.config.context_files.files):
                    if not ctx_file.hidden:
                        list_container.mount(ContextFileEntry(idx, ctx_file))
            else:
                list_container.mount(Static("[dim]No additional context files configured[/dim]", id="empty_message"))

        except Exception as e:
            self.notify(f"Error refreshing context files list: {e}", severity="error")

    def _refresh_workspaces_list(self) -> None:
        """Refresh the workspaces list display after add/edit/remove/set-as-last-used."""
        # Get the workspaces list container
        try:
            list_container = self.query_one("#workspaces_list", Vertical)

            # Remove all existing children
            list_container.remove_children()

            # Re-add workspace entries
            if self.config.repos.workspaces:
                last_used = self.config.repos.last_used_workspace
                for idx, workspace in enumerate(self.config.repos.workspaces):
                    is_last_used = (workspace.name == last_used)
                    list_container.mount(WorkspaceEntry(idx, workspace, is_last_used=is_last_used))
            else:
                list_container.mount(
                    Static(
                        "[dim]No workspaces configured. Add your first workspace to get started.[/dim]",
                        id="empty_workspaces_message"
                    )
                )

        except Exception as e:
            self.notify(f"Error refreshing workspaces list: {e}", severity="error")

    def _refresh_profiles_list(self) -> None:
        """Refresh the profiles list display after add/edit/remove/set-as-default."""
        # Get the profiles list container
        try:
            list_container = self.query_one("#profiles_list", Vertical)

            # Remove all existing children
            list_container.remove_children()

            # Re-add profile entries
            if self.config.model_provider and self.config.model_provider.profiles:
                default_profile = get_default_profile_name(self.config)
                for profile_name, profile_data in self.config.model_provider.profiles.items():
                    is_default = (profile_name == default_profile)
                    list_container.mount(
                        ModelProviderProfileEntry(
                            profile_name,
                            profile_data.model_dump(),
                            is_default=is_default,
                        )
                    )
            else:
                list_container.mount(
                    Static(
                        "[dim]No profiles configured. Add your first profile to get started.[/dim]",
                        id="empty_profiles_message"
                    )
                )

        except Exception as e:
            self.notify(f"Error refreshing profiles list: {e}", severity="error")

    def _collect_values(self) -> None:
        """Collect all values from input widgets and update config."""
        # Helper to convert config key to valid ID
        def key_to_id(prefix: str, key: str) -> str:
            return f"#{prefix}_{_sanitize_widget_id(key)}"

        # JIRA settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                self.config.jira.url = self.query_one(key_to_id("input", "jira.url"), Input).value.strip()

                project_val = self.query_one(key_to_id("input", "jira.project"), Input).value.strip()
                self.config.jira.project = project_val if project_val else None

                # Components - try dropdown first, fallback to text input
                try:
                    # Try to get from dropdown (ConfigSelect)
                    components_val = self.query_one(key_to_id("select", "jira.components"), Select).value
                    if isinstance(components_val, str) and components_val:
                        # Single component from dropdown - store as list
                        if not self.config.jira.system_field_defaults:
                            self.config.jira.system_field_defaults = {}
                        self.config.jira.system_field_defaults["components"] = [components_val]
                    elif self.config.jira.system_field_defaults and "components" in self.config.jira.system_field_defaults:
                        # Clear components if blank selected
                        del self.config.jira.system_field_defaults["components"]
                except NoMatches:
                    # Fallback to text input (ConfigInput) if dropdown not found
                    try:
                        components_val = self.query_one(key_to_id("input", "jira.components"), Input).value.strip()
                        if components_val:
                            components_list = [c.strip() for c in components_val.split(",") if c.strip()]
                            if not self.config.jira.system_field_defaults:
                                self.config.jira.system_field_defaults = {}
                            self.config.jira.system_field_defaults["components"] = components_list
                        elif self.config.jira.system_field_defaults and "components" in self.config.jira.system_field_defaults:
                            # Clear components if empty
                            del self.config.jira.system_field_defaults["components"]
                    except NoMatches:
                        # Neither widget found - skip
                        pass

                # Collect custom field defaults
                if self.config.jira.field_mappings:
                    # Initialize custom_field_defaults dict if needed
                    if not self.config.jira.custom_field_defaults:
                        self.config.jira.custom_field_defaults = {}

                    # Collect each custom field
                    for field_key, field_info in self.config.jira.field_mappings.items():
                        if isinstance(field_info, dict) and "id" in field_info:
                            field_id = field_info["id"]
                            if isinstance(field_id, str) and field_id.startswith("customfield_"):
                                # This is a custom field - try to collect its value
                                config_key = f"jira.custom_field_defaults.{field_key}"

                                try:
                                    # Try dropdown first
                                    value = self.query_one(key_to_id("select", config_key), Select).value
                                    if isinstance(value, str) and value:
                                        self.config.jira.custom_field_defaults[field_key] = value
                                    elif field_key in self.config.jira.custom_field_defaults:
                                        # Clear if blank selected
                                        del self.config.jira.custom_field_defaults[field_key]
                                except NoMatches:
                                    # Try text input
                                    try:
                                        value = self.query_one(key_to_id("input", config_key), Input).value.strip()
                                        if value:
                                            self.config.jira.custom_field_defaults[field_key] = value
                                        elif field_key in self.config.jira.custom_field_defaults:
                                            # Clear if empty
                                            del self.config.jira.custom_field_defaults[field_key]
                                    except NoMatches:
                                        # Widget not found - skip this field
                                        pass

                self.config.jira.time_tracking = self.query_one(key_to_id("checkbox", "jira.time_tracking"), Checkbox).value

                comment_type = self.query_one(key_to_id("select", "jira.comment_visibility_type"), Select).value
                self.config.jira.comment_visibility_type = comment_type if isinstance(comment_type, str) else None

                comment_val = self.query_one(key_to_id("input", "jira.comment_visibility_value"), Input).value.strip()
                self.config.jira.comment_visibility_value = comment_val if comment_val else None

            except Exception as e:
                self.notify(f"Error collecting JIRA values: {e}", severity="error")

        # GitHub/GitLab settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                # Ensure github config exists
                if not hasattr(self.config, 'github') or self.config.github is None:
                    from devflow.config.models import GitHubConfig
                    self.config.github = GitHubConfig()

                # GitHub API URL
                api_url_val = self.query_one(key_to_id("input", "github.api_url"), Input).value.strip()
                if api_url_val:
                    self.config.github.api_url = api_url_val
                else:
                    self.config.github.api_url = "https://api.github.com"

                # Default repository
                repo_val = self.query_one(key_to_id("input", "github.repository"), Input).value.strip()
                self.config.github.repository = repo_val if repo_val else None

                # Default labels (comma-separated)
                labels_val = self.query_one(key_to_id("input", "github.default_labels"), Input).value.strip()
                if labels_val:
                    # Split by comma and strip whitespace
                    self.config.github.default_labels = [label.strip() for label in labels_val.split(",") if label.strip()]
                else:
                    self.config.github.default_labels = []

                # Auto-close on complete
                self.config.github.auto_close_on_complete = self.query_one(key_to_id("checkbox", "github.auto_close_on_complete"), Checkbox).value

                # Add status labels
                self.config.github.add_status_labels = self.query_one(key_to_id("checkbox", "github.add_status_labels"), Checkbox).value

                # Native start status
                start_status_val = self.query_one(key_to_id("input", "github.start_status"), Input).value.strip()
                self.config.github.start_status = start_status_val or None

                # Compatibility start label
                start_label_val = self.query_one(key_to_id("input", "github.start_label"), Input).value.strip()
                self.config.github.start_label = start_label_val or None

                # Completion label
                completion_label_val = self.query_one(key_to_id("input", "github.completion_label"), Input).value.strip()
                if completion_label_val:
                    self.config.github.completion_label = completion_label_val
                else:
                    self.config.github.completion_label = "status: in-review"

            except Exception as e:
                self.notify(f"Error collecting GitHub values: {e}", severity="error")

        # Repository settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                # Note: repos.workspace field removed - now using workspaces list

                detection_method = self.query_one(key_to_id("select", "repos.detection.method"), Select).value
                if isinstance(detection_method, str) and detection_method:
                    self.config.repos.detection.method = detection_method

                detection_fallback = self.query_one(key_to_id("select", "repos.detection.fallback"), Select).value
                if isinstance(detection_fallback, str) and detection_fallback:
                    self.config.repos.detection.fallback = detection_fallback

                # PR Template URL
                pr_template_val = self.query_one(key_to_id("input", "pr_template_url"), Input).value.strip()
                self.config.pr_template_url = pr_template_val if pr_template_val else None

            except Exception as e:
                self.notify(f"Error collecting repository values: {e}", severity="error")

        # Prompts settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                # Use _choice_to_bool to convert "true"/"false"/"prompt" to Optional[bool]
                self.config.prompts.auto_commit_on_complete = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_commit_on_complete"), Select).value
                )

                self.config.prompts.auto_accept_ai_commit_message = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_accept_ai_commit_message"), Select).value
                )

                self.config.prompts.auto_create_pr_on_complete = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_create_pr_on_complete"), Select).value
                )

                pr_status_val = self.query_one(key_to_id("select", "prompts.auto_create_pr_status"), Select).value
                self.config.prompts.auto_create_pr_status = pr_status_val if isinstance(pr_status_val, str) and pr_status_val else "prompt"

                self.config.prompts.auto_add_issue_summary = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_add_issue_summary"), Select).value
                )

                self.config.prompts.auto_update_jira_pr_url = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_update_jira_pr_url"), Select).value
                )

                self.config.prompts.auto_push_to_remote = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_push_to_remote"), Select).value
                )

                self.config.prompts.auto_select_target_branch = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_select_target_branch"), Select).value
                )

                # Use auto_launch_agent (new field) instead of auto_launch_claude (deprecated)
                self.config.prompts.auto_launch_agent = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_launch_agent"), Select).value
                )
                # Also update auto_launch_claude for backward compatibility
                self.config.prompts.auto_launch_claude = self.config.prompts.auto_launch_agent

                self.config.prompts.auto_checkout_branch = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_checkout_branch"), Select).value
                )

                sync_val = self.query_one(key_to_id("select", "prompts.auto_sync_with_base"), Select).value
                self.config.prompts.auto_sync_with_base = sync_val if isinstance(sync_val, str) else None

                self.config.prompts.auto_complete_on_exit = _choice_to_bool(
                    self.query_one(key_to_id("select", "prompts.auto_complete_on_exit"), Select).value
                )

                branch_strat = self.query_one(key_to_id("select", "prompts.default_branch_strategy"), Select).value
                self.config.prompts.default_branch_strategy = branch_strat if isinstance(branch_strat, str) else None

                # use_issue_key_as_branch is a boolean field (not tri-state)
                use_issue_key = self.query_one(key_to_id("select", "prompts.use_issue_key_as_branch"), Select).value
                self.config.prompts.use_issue_key_as_branch = (use_issue_key == "true")

                # show_prompt_unit_tests is a boolean field (not tri-state)
                show_unit_tests = self.query_one(key_to_id("select", "prompts.show_prompt_unit_tests"), Select).value
                self.config.prompts.show_prompt_unit_tests = (show_unit_tests == "true")

                # auto_load_related_conversations is a boolean field (not tri-state)
                auto_load_conv = self.query_one(key_to_id("select", "prompts.auto_load_related_conversations"), Select).value
                self.config.prompts.auto_load_related_conversations = (auto_load_conv == "true")

            except Exception as e:
                self.notify(f"Error collecting prompts values: {e}", severity="error")

        # Concurrency settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                concurrency_mode = self.query_one(key_to_id("select", "concurrency.mode"), Select).value
                if isinstance(concurrency_mode, str):
                    self.config.concurrency.mode = concurrency_mode

                clone_path = self.query_one(key_to_id("input", "concurrency.auto_clone_path"), Input).value.strip()
                self.config.concurrency.auto_clone_path = clone_path if clone_path else None

                self.config.concurrency.cleanup_on_complete = self.query_one(
                    key_to_id("checkbox", "concurrency.cleanup_on_complete"), Checkbox
                ).value
            except NoMatches:
                pass
            except Exception as e:
                self.notify(f"Error collecting concurrency values: {e}", severity="error")

        # AI Agent configuration settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                # Only collect region value if Vertex AI is available (field exists) and using Claude
                # Always preserve the value even when not using Claude
                if _is_vertex_ai_available() and self._get_effective_agent_backend() == "claude":
                    region_val = self.query_one(key_to_id("select", "gcp_vertex_region"), Select).value
                    self.config.gcp_vertex_region = region_val if isinstance(region_val, str) else None
                # If Vertex AI not available or not using Claude, keep existing value

                # Ollama configuration (only when Ollama is selected)
                if self._get_effective_agent_backend() in ("ollama", "ollama-claude"):
                    try:
                        # Ensure ollama config exists
                        if not hasattr(self.config, 'ollama') or self.config.ollama is None:
                            from devflow.config.models import OllamaConfig
                            self.config.ollama = OllamaConfig()

                        # Collect default model value
                        default_model_val = self.query_one(key_to_id("input", "ollama.default_model"), Input).value.strip()
                        self.config.ollama.default_model = default_model_val if default_model_val else None
                    except NoMatches:
                        # Field doesn't exist yet (initial composition) - keep existing value
                        pass

                # Session summary settings (works for all agents)
                summary_mode = self.query_one(key_to_id("select", "session_summary.mode"), Select).value
                if isinstance(summary_mode, str) and summary_mode:
                    self.config.session_summary.mode = summary_mode

                # API key env - query from ConfigInput widget (always exists, just might be hidden)
                try:
                    api_key_field = self.query_one("#session_summary_api_key_field", ConfigInput)
                    api_key_env_val = api_key_field.get_value()
                    if api_key_env_val:
                        self.config.session_summary.api_key_env = api_key_env_val
                except NoMatches:
                    # Keep existing value if field not found
                    pass

                # Auto-load related conversations (only for Claude, but preserve value)
                # Only query the field if Claude is selected (field only exists when is_claude=True)
                if self._get_effective_agent_backend() == "claude":
                    auto_load_conv = self.query_one(key_to_id("select", "prompts.auto_load_related_conversations"), Select).value
                    self.config.prompts.auto_load_related_conversations = (auto_load_conv == "true")
                # Otherwise keep existing value

            except Exception as e:
                self.notify(f"Error collecting AI agent configuration values: {e}", severity="error")

        # Update checker settings (only in Simple mode)
        if not self.advanced_mode:
            try:
                timeout_val = self.query_one("#input_update_checker_timeout", Input).value.strip()
                if timeout_val:
                    self.config.update_checker_timeout = int(timeout_val)
            except Exception as e:
                self.notify(f"Error collecting update checker values: {e}", severity="error")

        # Note: Patches settings removed - patch system deprecated
        # Configuration now uses the split format (backends/jira.json,
        # enterprise.json, organization.json, team.json, config.json)

        # Organization-level fields (Advanced Mode only)
        # These are saved directly to organization.json, not the merged Config
        if self.advanced_mode:
            try:
                # Read current organization.json
                org_file = self.config_loader.config_dir / "organization.json"
                if org_file.exists():
                    with open(org_file, 'r') as f:
                        org_data = json.load(f)
                else:
                    org_data = {}

                # Collect organization.jira_project
                try:
                    jira_project_val = self.query_one(key_to_id("input", "organization.jira_project"), Input).value.strip()
                    if jira_project_val:
                        org_data['jira_project'] = jira_project_val
                        # Also update the merged config for consistency
                        self.config.jira.project = jira_project_val
                except NoMatches:
                    pass  # Field not found, skip

                # DEPRECATED: hierarchical_config_source moved to User tab (repos.hierarchical_config_source)
                # Old field removed from Organization tab - no longer saved here

                # Collect organization.github_issue_types
                try:
                    github_issue_types_val = self.query_one(key_to_id("input", "organization.github_issue_types"), Input).value.strip()
                    if github_issue_types_val:
                        # Parse comma-separated list
                        issue_types = [t.strip() for t in github_issue_types_val.split(',') if t.strip()]
                        org_data['github_issue_types'] = issue_types if issue_types else None
                    else:
                        org_data['github_issue_types'] = None
                except NoMatches:
                    pass  # Field not found, skip

                # Stage organization.json so the final save writes it in the
                # same locked transaction as the merged Config files.
                self._pending_config_files[org_file] = org_data

            except Exception as e:
                self.notify(f"Error collecting organization values: {e}", severity="error")

        # User-level fields (Advanced Mode only)
        # These are saved to config.json
        if self.advanced_mode:
            try:
                # Collect repos.hierarchical_config_source (moved from organization.json in v3.0)
                try:
                    hierarchical_source_val = self.query_one(key_to_id("input", "repos.hierarchical_config_source"), Input).value.strip()
                    self.config.repos.hierarchical_config_source = hierarchical_source_val if hierarchical_source_val else None
                except NoMatches:
                    pass  # Field not found, skip

                # Collect repos.last_used_workspace (read-only, auto-updated)
                try:
                    last_used_val = self.query_one(key_to_id("input", "repos.last_used_workspace"), Input).value.strip()
                    self.config.repos.last_used_workspace = last_used_val if last_used_val else None
                except NoMatches:
                    pass  # Field not found, skip

            except Exception as e:
                self.notify(f"Error collecting user values: {e}", severity="error")

        # Mark as modified
        if self.config != self.original_config:
            self.modified = True


    def _validate_all(self) -> List[str]:
        """Validate all input fields.

        Returns:
            List of validation error messages
        """
        errors = []

        # Required fields
        if not self.config.jira.url:
            errors.append("JIRA URL is required")
        if not self.config.repos.workspaces or len(self.config.repos.workspaces) == 0:
            errors.append("At least one workspace is required")

        # Workspace path validation
        if self.config.repos.workspaces:
            for workspace in self.config.repos.workspaces:
                try:
                    workspace_path = Path(workspace.path).expanduser()
                    if not workspace_path.exists():
                        errors.append(f"Workspace '{workspace.name}' directory does not exist: {workspace.path}")
                    elif not workspace_path.is_dir():
                        errors.append(f"Workspace '{workspace.name}' path is not a directory: {workspace.path}")
                except Exception as e:
                    errors.append(f"Invalid workspace '{workspace.name}' path: {e}")

        # URL validation
        if not (self.config.jira.url.startswith("http://") or self.config.jira.url.startswith("https://")):
            errors.append("JIRA URL must start with http:// or https://")

        return errors

    def _on_workspace_changed(self, workspace_path: str) -> None:
        """Called when workspace value changes.

        Args:
            workspace_path: The new workspace path
        """
        if not workspace_path or not workspace_path.strip():
            return

        try:
            expanded_path = Path(workspace_path).expanduser()
            if expanded_path.exists() and expanded_path.is_dir():
                repos = [
                    d for d in expanded_path.iterdir()
                    if d.is_dir() and not d.name.startswith('.')
                ]
                self.notify(
                    f"Found {len(repos)} directories in workspace",
                    severity="information",
                    timeout=3
                )
        except (OSError, RuntimeError):
            # OSError: permission denied, file not found, etc.
            # RuntimeError: directory deleted during iteration
            # Ignore errors during live typing
            pass

    def _compose_enterprise_tab(self) -> ComposeResult:
        """Compose Enterprise configuration tab (Advanced Mode)."""
        with VerticalScroll():
            yield Static("[bold cyan]Enterprise Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Enterprise-wide settings enforced across all users (read-only)",
                classes="section-help",
            )

            # Load enterprise config to display
            enterprise_config = self.config_loader._load_enterprise_config()

            if not enterprise_config:
                yield Static(
                    "[dim]No enterprise.json file found at $DEVAIFLOW_HOME/enterprise.json[/dim]",
                    classes="section-help"
                )
                yield Static(
                    "[yellow]Enterprise configuration is optional and managed by administrators.[/yellow]",
                    classes="section-help"
                )
            else:
                if enterprise_config.backend_overrides:
                    yield Static("\n[bold]Backend Overrides:[/bold]")
                    yield Static(
                        "[dim]Enterprise has configured field metadata corrections[/dim]",
                        classes="section-help"
                    )

                if enterprise_config.github_issue_types:
                    yield Static("\n[bold]GitHub Issue Types:[/bold]")
                    yield Static(f"[dim]{', '.join(enterprise_config.github_issue_types)}[/dim]")
                    yield Static(
                        "[dim]Valid issue types enforced by your organization[/dim]",
                        classes="section-help"
                    )

                yield Static("\n[yellow]ℹ Enterprise settings are read-only and managed by administrators[/yellow]")

    def _compose_organization_tab(self) -> ComposeResult:
        """Compose Organization configuration tab (Advanced Mode)."""
        with VerticalScroll():
            yield Static("[bold cyan]Organization Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Project-specific settings (saved to organization.json)",
                classes="section-help",
            )

            # Load organization config
            org_config = self.config_loader._load_organization_config()

            yield ConfigInput(
                "JIRA Project Key",
                "organization.jira_project",
                value=org_config.jira_project if org_config and org_config.jira_project else "",
                help_text="Default JIRA project for this organization (e.g., AAP, PROJ)",
            )

            # Hierarchical Config Source moved to User tab (config.repos.hierarchical_config_source)
            hierarchical_source = self.config.repos.hierarchical_config_source if self.config.repos else ""
            if hierarchical_source:
                yield Static(f"[dim]Hierarchical Config Source: {hierarchical_source}[/dim]")
                yield Static("[dim]→ Configure in User Settings tab (repos.hierarchical_config_source)[/dim]")
            else:
                yield Static("[dim]Hierarchical Config Source: Not configured[/dim]")
                yield Static("[dim]→ Configure in User Settings tab (repos.hierarchical_config_source)[/dim]")

            # GitHub Issue Types configuration
            github_issue_types_value = ""
            if org_config and org_config.github_issue_types:
                github_issue_types_value = ",".join(org_config.github_issue_types)

            yield ConfigInput(
                "GitHub Issue Types",
                "organization.github_issue_types",
                value=github_issue_types_value,
                help_text="Valid issue types for GitHub/GitLab (comma-separated, e.g., bug,enhancement,task,spike,epic,story)",
            )

            yield Static("\n[dim]Advanced: Sync Filters[/dim]", classes="subsection-title")
            yield Static(
                "[dim]Configure which JIRA tickets to sync with 'daf sync'[/dim]",
                classes="section-help"
            )

            # Show current sync filter configuration
            if org_config and org_config.sync_filters and "sync" in org_config.sync_filters:
                sync_filter = org_config.sync_filters["sync"]
                if sync_filter.status:
                    yield Static(f"[dim]Sync Status:[/dim] {', '.join(sync_filter.status)}")
                if sync_filter.required_fields:
                    yield Static(f"[dim]Required Fields:[/dim] {', '.join(sync_filter.required_fields)}")
                if sync_filter.assignee:
                    yield Static(f"[dim]Assignee Filter:[/dim] {sync_filter.assignee}")

            yield Static("\n[dim]Advanced: Workflow Configuration[/dim]", classes="subsection-title")
            yield Static(
                "[dim]Transitions and parent field mapping are configured in organization.json[/dim]",
                classes="section-help"
            )

            # Show current transitions configuration
            if org_config and org_config.transitions:
                yield Static(f"[dim]Configured transitions:[/dim] {', '.join(org_config.transitions.keys())}")
            else:
                yield Static("[dim]No custom transitions configured (using defaults)[/dim]")

            # Show current parent field mapping
            if org_config and org_config.parent_field_mapping:
                yield Static(f"[dim]Parent field mapping:[/dim] {len(org_config.parent_field_mapping)} issue types configured")
            else:
                yield Static("[dim]No parent field mapping configured[/dim]")

            yield Static("[dim]To edit transitions or parent_field_mapping, edit organization.json directly[/dim]")
            yield Static("[dim]See docs/05-jira-integration.md for configuration syntax and examples[/dim]")

            yield Static("\n[yellow]💡 See ORGANIZATION.md for detailed policies and templates[/yellow]")

    def _compose_team_tab(self) -> ComposeResult:
        """Compose Team configuration tab (Advanced Mode)."""
        with VerticalScroll():
            yield Static("[bold cyan]Team Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Team-wide defaults (saved to team.json)",
                classes="section-help",
            )

            # Load team config
            team_config = self.config_loader._load_team_config()

            yield Static("\n[dim]Team defaults for custom fields:[/dim]", classes="subsection-title")
            yield Static(
                "[dim]Configure team-wide defaults for JIRA fields[/dim]",
                classes="section-help"
            )

            if team_config and team_config.jira_custom_field_defaults:
                for field, value in team_config.jira_custom_field_defaults.items():
                    yield Static(f"[dim]{field}:[/dim] {value}")

            yield Static("\n[yellow]💡 See TEAM.md for team conventions and workflows[/yellow]")

    def _compose_user_tab(self) -> ComposeResult:
        """Compose User configuration tab (Advanced Mode)."""
        with VerticalScroll():
            yield Static("[bold cyan]User Configuration[/bold cyan]", classes="section-title")
            yield Static(
                "Your personal preferences (saved to config.json)",
                classes="section-help",
            )

            yield Static("[bold]Repository Settings[/bold]", classes="subsection-title")

            yield ConfigInput(
                "Last Used Workspace",
                "repos.last_used_workspace",
                value=self.config.repos.last_used_workspace or "",
                help_text="Last workspace used (automatically updated)",
            )

            yield ConfigInput(
                "Hierarchical Config Source",
                "repos.hierarchical_config_source",
                value=self.config.repos.hierarchical_config_source or "",
                help_text="Repository root URL for hierarchical configs (e.g., https://github.com/org/devflow-config or /path/to/configs)",
            )

            yield Static(
                "\n[bold]AI Settings[/bold]\n"
                "[dim]Provider and agent selection are managed together by model profiles.[/dim]",
                classes="section-help",
            )

            yield Static("\n[bold]Personal Field Defaults[/bold]", classes="subsection-title")
            yield Static(
                "[dim]Configure your personal defaults for JIRA fields[/dim]",
                classes="section-help"
            )

            if self.config.jira.custom_field_defaults:
                for field, value in self.config.jira.custom_field_defaults.items():
                    yield ConfigInput(
                        f"{field}",
                        f"jira.custom_field_defaults.{field}",
                        value=str(value),
                        help_text=f"Personal default for {field}",
                    )

            yield Static("\n[yellow]💡 See USER.md for personal customization options[/yellow]")

    def _create_backup(self) -> Path:
        """Create a centralized backup of the current configuration.

        Returns:
            Path to backup file
        """
        backup_path = self.config_loader.create_config_backup()
        if backup_path is None:
            raise FileNotFoundError("No existing configuration files to back up")
        return backup_path


def run_config_tui(advanced_mode: bool = False) -> None:
    """Run the configuration TUI application.

    Args:
        advanced_mode: If True, start in Advanced Mode (file-based tabs)
    """
    while True:
        app = ConfigTUI(advanced_mode=advanced_mode)
        result = app.run()

        # Check if we need to restart in different mode
        if result and isinstance(result, dict) and "restart_mode" in result:
            advanced_mode = result["restart_mode"] == "advanced"
            # Loop will restart with new mode
        else:
            # Normal exit
            break


if __name__ == "__main__":
    import sys
    # Check for --advanced flag
    advanced = "--advanced" in sys.argv
    run_config_tui(advanced_mode=advanced)
