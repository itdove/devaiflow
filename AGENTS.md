# Agent Instructions for DevAIFlow

## General Instructions

**IMPORTANT**: The following general instructions apply to the DevAIFlow project and MUST be followed when contributing to this codebase.

**For JIRA operations**: This project uses the `daf` tool for issue tracker integration. Always use `daf jira` commands (documented in the daf-workflow skill), NOT direct API calls.

**Skills Documentation**: The skills (CLI command documentation) are located in the **`devflow/cli_skills/`** directory in the repository.

For comprehensive skills management documentation (discovery order, precedence rules, best practices), see **[docs/guides/skills-management.md](docs/guides/skills-management.md)**.

**⚠️ CRITICAL - Common Mistake to Avoid:**
- ✅ **CORRECT**: Update files in `devflow/cli_skills/daf-*/SKILL.md` (repository files that get committed)
- ❌ **WRONG**: Do NOT update files in `~/.claude/skills/daf-*/SKILL.md` (user's local cache, will be overwritten)

When updating command functionality or documentation, remember to update the corresponding `SKILL.md` file in the appropriate skill directory within the repository (`devflow/cli_skills/`).

---

### Git Workflow

**IMPORTANT**: Never commit directly to the `main` branch. Always create a feature branch before making any commits.

#### Creating Branches and Pull Requests

1. **Update main branch** before creating a new branch:
   ```bash
   git checkout main
   git pull origin main
   ```
   **IMPORTANT**: Always ensure your main branch is up-to-date before creating a new feature branch.

2. **Create a branch** from the updated main branch:
   ```bash
   git checkout -b <ISSUE-KEY>-<short-description>
   ```
   Example: `git checkout -b proj-12345-fix-validation`

3. **Make your changes** and commit them to the branch

4. **Push the branch** to remote:
   ```bash
   git push -u origin <branch-name>
   ```

5. **Create a draft PR** using auto-discovered PR templates (organization `.github` repo first, then repository `.github/` directory, then user-configured URL, then default template) using `gh` CLI

#### Creating Pull Requests

##### Installation

```bash
# macOS
brew install gh

# Linux (Debian/Ubuntu)
sudo apt install gh

# Windows
winget install GitHub.cli

# Other platforms: https://cli.github.com/
```

##### Authentication

```bash
# Interactive authentication
gh auth login

# Or with a token
export GITHUB_TOKEN="your-github-token"
gh auth login --with-token < <(echo $GITHUB_TOKEN)
```

**Note**: To create a personal access token for GitHub:
1. Go to GitHub Settings > Developer settings > Personal access tokens
2. Create a token with `repo` scope
3. Save the token securely

##### Creating a Pull Request

```bash
gh pr create --draft --title "PROJ-12345: Your PR Title" --body "$(cat <<'EOF'
## Description

[Describe your changes here]

## Testing

### Steps to test
1. Pull down the PR
2. [Add specific test steps]
3. [Additional steps]

### Scenarios tested
- [ ] Test scenario 1
- [ ] Test scenario 2

## Deployment considerations
- [ ] This code change is ready for deployment on its own
- [ ] This code change requires the following considerations before being deployed:

🤖 Generated with [<actual AI assistant>](<assistant project URL>)

Assisted-by: <actual AI assistant>
EOF
)"
```

**Important Notes:**
- Always use the template format shown above
- Use the actual AI assistant's name in the attribution (for example, `Assisted-by: Codex` when Codex made the change). Do not copy a historical or hard-coded Claude attribution.
- PRs use `Assisted-by:` for assistant attribution; do not use `Co-Authored-By:` as the PR assistant attribution.
- The PR body must follow the template structure

#### Commit Message Format

When creating commits, follow this format:

```bash
git commit -m "$(cat <<'EOF'
Brief summary of changes (imperative mood, < 50 chars)

More detailed explanation if needed. Explain what and why, not how.
- Bullet points are acceptable
- Use present tense

🤖 Generated with [<actual AI assistant>](<assistant project URL>)

Co-Authored-By: <actual AI assistant> <actual assistant email>
EOF
)"
```

**IMPORTANT**:
- All commits made with AI assistance MUST identify the actual assistant that made the change; never substitute another assistant's identity.
- Use the assistant's canonical commit identity when available: `Co-Authored-By: <actual AI assistant> <actual assistant email>`.
- The generated-attribution line and commit trailer must name the assistant running the current task (for example, Codex), not the agent historically used by this repository.

#### Updating Existing Pull Requests

**IMPORTANT**: When pushing additional commits to a branch that already has an open PR, you MUST update it to reflect the changes:

1. **Update the PR title** if the scope or focus of the changes has evolved
2. **Update the PR body** to document what functionality was:
   - Added (new features or capabilities)
   - Changed (modifications to existing functionality)
   - Deleted (removed features or code)

**The PR body MUST continue to follow the template structure**.

This ensures reviewers have a clear understanding of all changes without having to parse through individual commits.

```bash
# Update PR title
gh pr edit <PR-NUMBER> --title "Updated title reflecting all changes"

# Update PR body (use a file for complex updates)
# IMPORTANT: Maintain the template structure and include the actual assistant attribution field
gh pr edit <PR-NUMBER> --body "$(cat <<'EOF'
## Description
- Added: New validation for instance names
- Changed: Refactored error handling in subscription service
- Deleted: Deprecated legacy API endpoints

[Additional context about the changes]

## Testing
### Steps to test
1. Pull down the PR
2. ...

### Scenarios tested
[Describe tested scenarios]

## Deployment considerations
- [ ] This code change is ready for deployment on its own
- [ ] This code change requires the following considerations before being deployed:

---
🤖 Generated with [<actual AI assistant>](<assistant project URL>)

Assisted-by: <actual AI assistant>
EOF
)"
```

**IMPORTANT**: All PRs created with AI assistance MUST include `Assisted-by: <actual AI assistant>` at the end of the description. Do not use a hard-coded assistant name.

#### Branch Naming Convention

Format: `<ISSUE-KEY>-<short-description>`
- Use lowercase with hyphens
- Keep the description concise but meaningful
- Examples:
  - `proj-123-keep-reason-debugging`
  - `proj-456-instance-name-validation`
  - `proj-789-fix-subscription-status`

### GITHUB Pull Requests

The template @.github/PULL_REQUEST_TEMPLATE.md must be used to create pull requests.
The PR must be created as draft.

#### AI Assistant Attribution

When creating pull requests, the `Assisted-by: <name of code assistant>` field in the PR description must be updated with the actual code assistant used (e.g., "Codex", "Cursor AI", "GitHub Copilot", or "Claude").

**Note**: Use the `Assisted-by:` tag instead of `Co-Authored-by:` for PR assistant attribution. The value must match the assistant running the current task; never default to Claude or any other historical value.


### DevAIFlow (daf tool)

**IMPORTANT**: For instructions on using the `daf` tool (DevAIFlow) for JIRA operations, session management, and workflows, see the **daf-workflow skill**.

The daf-workflow skill is automatically loaded when you open sessions and contains:
- Complete `daf jira` command reference
- Session management workflows
- Issue tracker integration (JIRA, GitHub Issues, GitLab Issues)
- Configuration and troubleshooting

**Quick reference:**
- View JIRA tickets: `daf jira view PROJ-12345`
- Create JIRA issues: `daf jira create {bug|story|task} --summary "..." --parent PROJ-12345`
- Update JIRA issues: `daf jira update PROJ-12345 --description "..."`
- Session management: `daf new`, `daf open`, `daf complete`
- Configuration: `daf config show`

For complete documentation, refer to the daf-workflow, daf-cli, and daf-jira-fields skills.

#### Safety Guards: Commands That Cannot Run Inside Claude Code

**CRITICAL**: Most `daf` commands are protected by safety guards to prevent data integrity issues from nested sessions, concurrent metadata modifications, and session state corruption.

**Commands BLOCKED inside Claude Code** (will exit with error):
- Session lifecycle: `daf new`, `daf open`, `daf complete`, `daf delete`
- Session metadata: `daf update`, `daf sync`, `daf link`, `daf unlink`
- Session creation: `daf jira new` (creates sessions)
- Data operations: `daf export`, `daf import`, `daf backup`, `daf restore`
- Maintenance: `daf maintenance` group (`cleanup-conversation`, `cleanup-sessions`, `discover`, `rebuild-index`, `repair-conversation`)
- Configuration changes: `daf context add/remove/reset`, `daf template save/delete`, `daf workspace add/remove/rename/set-default`
- Time tracking writes: `daf pause`, `daf resume`

**Commands ALLOWED inside Claude Code** (read-only or specifically designed for use inside sessions):
- Query commands: `daf active`, `daf status`, `daf list`, `daf info`, `daf summary`
- JIRA operations: `daf jira view`, `daf jira create`, `daf jira update`, `daf jira add-comment` (API operations only)
- GitHub/GitLab operations: `daf git update` (API operations only)
- GitHub/GitLab viewing: Use `gh issue view` (GitHub) or `glab issue view` (GitLab) directly
- Session notes: `daf note` (add notes), `daf notes` (view notes)
- Configuration: `daf config show`, `daf context list`
- Templates: `daf template list`, `daf template show`
- Workspaces: `daf workspace list`
- Time tracking: `daf time` (read-only)
- Release: `daf release --dry-run`, `daf release --suggest`, `daf release <M.m.p> approve --dry-run` (read-only modes)

**Implementation**:
All blocked commands use the `@require_outside_claude` decorator from `devflow/cli/utils.py`. This decorator checks for the `DEVAIFLOW_IN_SESSION` environment variable and provides a clear error message if the command is run inside an AI agent session (Claude Code, Cursor, GitHub Copilot, Windsurf, Crush, etc.).

**Why this matters**:
Running metadata-modifying commands inside Claude Code can cause:
- Nested session creation and confusion
- Concurrent modifications to session metadata
- Session state corruption
- Lost work from conflicting updates

If you encounter this error, exit Claude Code and run the command from a regular terminal.

Use the GitHub REST API to fetch files when:
1. Reading referenced documentation from other private repositories
2. Retrieving templates or configuration files from organization repositories
3. Accessing files that are referenced in project-specific AGENT.md files
4. Any automated operation that needs to read files from private GitHub repositories

**Do NOT** use this for public repositories where direct URL fetching would work without authentication.

---

## Project-Specific Instructions for DevAIFlow

This file provides additional project-specific guidance for working with the DevAIFlow codebase.

## Overview

A Python CLI/TUI tool to manage AI coding assistant sessions with issue tracker integration. This tool helps developers manage one focused session per issue, avoiding context pollution and enabling easy session resumption. Supports Claude Code, GitHub Copilot, Cursor, Windsurf, Aider, Continue, and Crush.

## Architecture

### Core Components
- **CLI Layer** (`devflow/cli/`) - Command-line interface using Click
- **Session Management** (`devflow/session/`) - Core session CRUD operations, session ID capture
- **Issue Tracker Integration** (`devflow/issue_tracker/`, `devflow/jira/`, `devflow/github/`) - Multi-backend support for JIRA, GitHub Issues, GitLab Issues
- **Configuration** (`devflow/config/`) - Config file loading and validation
- **UI Components** (`devflow/ui/`) - TUI using Textual (Phase 4)
- **Utilities** (`devflow/utils/`) - Helper functions (file ops, formatting, time tracking)

### Data Flow
1. User runs `daf open PROJ-12345`
2. CLI parses command → calls session manager
3. Session manager checks `$DEVAIFLOW_HOME/sessions.json`
4. If exists: load session metadata, resume AI assistant
5. If not: fetch issue, create session, launch AI assistant
6. Issue tracker integration handles status transitions
7. Time tracking starts/resumes

## Key Design Decisions

If you need details on the Design, you can be follow this link [Design](./design/*.md)

### Python-First
- **Language**: Python 3.10, 3.11, or 3.12 (officially tested and supported; 3.9 may work but is not tested)
- **CLI Framework**: Click (simple, widely used, excellent docs)
- **TUI Framework**: Textual (modern, rich features, beautiful output)
- **Config**: Pydantic (type-safe config validation)
- **Packaging**: pip (standard Python package installation)

### Session Storage
- `$DEVAIFLOW_HOME/sessions.json` - Main index (JIRA key → Claude UUID mapping)
- `$DEVAIFLOW_HOME/sessions/{JIRA-KEY}/` - Per-session data
  - `metadata.json` - Session details
  - `notes.md` - Progress notes
  - `memory.md` - Optional context hints

### JIRA Integration
- Uses JIRA REST API directly (via `requests` library)
- No external CLI dependencies required
- Requires JIRA API token (set via `JIRA_API_TOKEN` environment variable)
- Graceful degradation on failures (warn but continue)
- **User Identification:**
  - JIRA queries use `currentUser()` JQL function (auto-resolved by JIRA from Bearer token)
  - Time tracking uses system username from `getpass.getuser()` (for multi-user machines)

### Session ID Capture
- Monitor `~/.claude/projects/{encoded-path}/` for new `.jsonl` files
- Poll every 500ms with 10-second timeout
- Fallback: prompt user to enter session ID

## Coding Standards

### Python Style
- Follow PEP 8 (enforced by Black formatter)
- Line length: 100 characters
- Use type hints for all function signatures
- Docstrings for all public functions (Google style)

### Project Structure
```python
devflow/
├── __init__.py
├── cli/
│   ├── __init__.py
│   └── main.py         # Click CLI entry point
├── session/
│   ├── __init__.py
│   ├── manager.py      # Session CRUD operations
│   └── capture.py      # Session ID capture logic
├── jira/
│   ├── __init__.py
│   └── client.py       # JIRA REST API client
├── config/
│   ├── __init__.py
│   └── models.py       # Pydantic config models
├── ui/
│   ├── __init__.py
│   └── tui.py          # Textual TUI (Phase 4)
├── cli_skills/         # Bundled skills (source of truth)
│   └── daf-cli/
│       └── SKILL.md    # daf CLI skill definition
├── claude_commands/    # Bundled Claude commands (source of truth)
│   ├── daf-*.md        # daf-specific commands
│   └── *.md            # Other project commands
└── utils/
    ├── __init__.py
    ├── file_ops.py     # File operations
    ├── time_tracking.py
    └── formatting.py   # Rich console formatting
```

### Skills and Claude Commands Locations

**CRITICAL**: Skills must be edited in the correct location. There are THREE locations, but only ONE should be edited directly.

#### Skills - Edit Location Rules

**✅ ALWAYS EDIT HERE (PRIMARY SOURCE OF TRUTH):**
- **`devflow/cli_skills/daf-cli/SKILL.md`** - Bundled skill (ships with pip package)
  - This is the ONLY file you should edit when updating skills
  - **DO NOT edit `.claude/skills/` directly** - those files are deployment targets
  - Changes here automatically deploy via `daf skills` command

**❌ DO NOT EDIT DIRECTLY (Deployment Targets):**
1. **`.claude/skills/daf-cli/SKILL.md`** (in this repository)
   - Development workspace copy
   - Deployed by `daf skills --project-path .` from `devflow/cli_skills/`
   - Used for testing during development of DevAIFlow itself

2. **`~/.claude/skills/daf-cli/SKILL.md`** (user home directory)
   - User's global copy
   - Deployed by `daf skills` from bundled version
   - Available in all projects by default

3. **`<project>/.claude/skills/daf-cli/SKILL.md`** (project-specific)
   - Project-level copy
   - Deployed by `daf skills --project-path <project>` from bundled version
   - Allows different skill versions per project

**Why this matters:**
- Skills must only document commands that work **inside Claude Code sessions**
- Commands like `daf open`, `daf new`, `daf investigate` launch Claude and cannot run inside sessions
- Editing deployment targets creates confusion - your changes get overwritten by `daf skills`

**When to update skills:**
- After adding/modifying daf CLI commands that work inside Claude sessions
- After changing command options or behavior for in-session commands
- After updating command examples or usage patterns
- After fixing documentation bugs or clarifying usage (e.g., array field formats)
- **Remember:** Only document commands that work inside Claude Code sessions

**⚠️ CRITICAL: Always edit the SOURCE OF TRUTH**
- **ONLY edit:** `devflow/cli_skills/daf-cli/SKILL.md` (bundled/primary version)
- **NEVER edit:** `.claude/skills/daf-cli/SKILL.md` or `~/.claude/skills/daf-cli/SKILL.md` directly
- Those are deployment targets and get overwritten by `daf skills`

**Update workflow:**
1. Edit `devflow/cli_skills/daf-cli/SKILL.md` (bundled/primary version) ✅
2. Deploy to your development workspace:
   - Global: `daf skills` → deploys to `~/.claude/skills/`
   - Project: `daf skills --project-path .` → deploys to `.claude/skills/`
3. Test the skill in a Claude Code session
4. Users install via:
   - Global: `daf skills` → available in all projects
   - Project-specific: `daf skills --project-path /path/to/project` → only in that project

#### Project-Level Installation Examples

**Use cases for project-level installation:**
- Different skill versions for different projects
- Project-specific skill customizations (not recommended for official skills)
- Local development and testing of skill modifications
- Team-specific skills that should not be installed globally

**Installation commands:**

```bash
# Install to current project directory
cd /path/to/your/project
daf skills --project-path .

# Install to specific project
daf skills --project-path /path/to/project

# Preview what would be installed
daf skills --project-path . --dry-run

# Install to global location (default)
daf skills
```

**How skills are discovered:**

Skills are loaded in this order (generic before organization-specific):
1. User-level: `~/.claude/skills/` - Global, available everywhere
2. Workspace-level: `<workspace>/.claude/skills/` - Workspace-specific
3. Hierarchical: `$DEVAIFLOW_HOME/.claude/skills/` - Organization-specific
4. Project-level: `<project>/.claude/skills/` - Project-specific

If the same skill exists in multiple locations, all versions are loaded in order. Organization-specific skills (hierarchical) extend generic skills, so they must be loaded after generic ones.

**Benefits of project-level installation:**
- **Flexibility**: Choose installation location based on needs
- **Project Isolation**: Different projects can have different skill versions
- **Development Workflow**: Test skill changes locally before global deployment
- **Team Collaboration**: Project-level skills can be committed to version control
- **Backward Compatible**: Default behavior unchanged (installs globally)

#### Claude Commands
1. **Bundled commands (source of truth)**: `devflow/claude_commands/*.md`
   - Authoritative versions that ship with the package
   - Updated via `daf skills` command

2. **User workspace**: `~/.claude/commands/*.md`
   - User's local copies installed via `daf skills`
   - Gets updated when user runs `daf skills`

**When to update Claude commands:**
- After adding new daf-specific workflows
- After changing command patterns or best practices
- When adding new automation capabilities

**Update workflow:**
1. Edit files in `devflow/claude_commands/` (bundled versions)
2. Users run `daf skills` to sync to their workspace
3. During development, also update `~/.claude/commands/*.md` for immediate testing

### Error Handling

**Exception-Based Error Handling:**
The project uses exception-based error handling for all JIRA operations. This provides:
- Clean architectural separation: client handles API, commands handle presentation
- Rich error information preserved through exception attributes
- Detailed JSON error responses with error codes and context
- Better error handling and debugging capabilities

**JIRA Exception Hierarchy:**
```python
from daf.jira.exceptions import (
    JiraError,           # Base exception for all JIRA errors
    JiraAuthError,       # Authentication failures (401/403, missing API token)
    JiraApiError,        # General API errors (HTTP errors, unexpected responses)
    JiraNotFoundError,   # Resource not found (404)
    JiraValidationError, # Validation errors (400 with field errors)
    JiraConnectionError  # Network/connection failures
)
```

**Exception Attributes:**
- `JiraAuthError`: `status_code`
- `JiraApiError`: `status_code`, `response_text`, `error_messages`, `field_errors`
- `JiraNotFoundError`: `resource_type`, `resource_id`
- `JiraValidationError`: `field_errors`, `error_messages`

**Client Layer (devflow/jira/client.py):**
- All methods raise exceptions instead of returning False or None
- Methods that returned `bool` now return `None` and raise exceptions on failure
- Methods that returned `Optional[X]` now return `X` and raise `JiraNotFoundError` for 404
- NO console.print() calls in client layer - exceptions carry all error context

**Command Layer (devflow/cli/commands/):**
- Commands catch exceptions and decide JSON vs text output
- Display rich error information to users (field errors, status codes, etc.)
- Use console.print() for user-facing error messages
- Example pattern:
```python
try:
    jira_client.update_issue(key, payload)
    # Success handling
except JiraValidationError as e:
    if output_json:
        json_output(success=False, error={
            "code": "VALIDATION_ERROR",
            "field_errors": e.field_errors,
            "error_messages": e.error_messages
        })
    else:
        console.print(f"[red]✗[/red] {e}")
        for field, msg in e.field_errors.items():
            console.print(f"  [red]• {field}: {msg}[/red]")
except JiraNotFoundError as e:
    # Handle not found...
except JiraAuthError as e:
    # Handle auth error...
```

**General Error Handling:**
- Use custom exceptions for domain errors
- Graceful degradation for external dependencies (JIRA, git)
- Rich error messages with actionable suggestions

### Testing
- Unit tests for all modules (pytest)
- Integration tests for critical flows
- Mock external dependencies (JIRA REST API, Claude Code)
- Target: >80% code coverage
- **Run tests using `pytest` command** (not `python -m pytest`)

### Testing Guidelines

**Targeted Testing Policy**: For code changes, run only the unit tests directly related to the changed code (for example, the affected test module or focused test selection). Do not run the full unit-test suite or integration-test suite locally; CI/CD runs the complete test suite.

**When to Run Tests**:
- ✅ **Run pytest** when making code changes (Python files in `devflow/`, `tests/`, or `integration-tests/`)
- ⏭️ **Skip pytest** for documentation-only changes (`.md` files, `docs/`, `CHANGELOG.md`, `README.md`)
- ⏭️ **Skip pytest** for workflow/config-only changes (`.github/workflows/`, `.yml` files without code changes)
- ⚠️ **Run the related unit tests** if you modified any `.py` file, even if it seems minor

**Integration Tests**: Can be run from inside AI agent sessions using the test runner script `./run_all_integration_tests.sh`, which uses environment isolation (unsets `DEVAIFLOW_IN_SESSION` and `AI_AGENT_SESSION_ID`, sets temporary `DEVAIFLOW_HOME`) to avoid conflicts. Individual test scripts still require running outside AI agent sessions unless you manually set up the isolated environment.

**Debug Mode for Integration Tests**: All integration test scripts support a `--debug` flag that enables verbose bash output (`set -x`) for easier troubleshooting:
```bash
# Run all integration tests with debug output
cd integration-tests
./run_all_integration_tests.sh --debug

# Run a single test with debug output
./test_jira_green_path.sh --debug
```
When `--debug` is used with the test runner, it automatically propagates to all sub-test scripts, showing detailed command execution traces to help identify where tests are hanging or failing.

**Test Duration Benchmarks** (for detecting hanging tests):
- **Full test suite** (`pytest tests/`): ~2-3 minutes (2827+ tests)
- **Single test file**: Usually <5 seconds (exceptions: integration-heavy files may take 10-20 seconds)
- **Integration tests** (`./run_all_integration_tests.sh`): ~30-60 seconds

**If tests are taking significantly longer**:
- Tests may be hanging on user input prompts (need mock for `Confirm.ask`, `Prompt.ask`, `IntPrompt.ask`)
- Tests may be waiting for external services (need proper mocking)
- Use `pytest -x --tb=line -v` to see which test is running and stop on first failure
- Check for missing input sequences in `CliRunner().invoke(..., input="...")` calls

**⚠️ CRITICAL TESTING REQUIREMENT**: ALL RELATED UNIT TESTS MUST BE SUCCESSFUL before marking any task as complete when code changes are made. CI/CD runs the complete suite. When tests fail:
- **DO NOT** ask the user for permission to continue fixing tests
- **DO NOT** stop after fixing some tests - continue fixing ALL failing tests
- **DO NOT** run the full test suite locally; run only the unit tests related to the code change. CI/CD runs the full test suite.
- **ONLY** mark the task as complete when ALL 3600+ tests pass
- If you encounter test failures, continue fixing them systematically until every test passes
- **EXCEPTION**: Documentation-only or workflow-only changes do not require running pytest

**⚠️ TEST DATA ANONYMIZATION REQUIREMENT**: ALL test data MUST be anonymized and MUST NOT contain organization-specific information:
- **NEVER** use real organization names, project names, product names, or service names in test data
- **NEVER** use values from current configuration files (e.g., component names, workstream names, version names)
- **ALWAYS** use generic placeholder values:
  - Components: `component-a`, `component-b`, `backend`, `frontend`
  - Workstreams: `Platform`, `Cloud`, `Services`
  - Versions: `version-1.0.0`, `version-2.5.0`, `v1.0.0`
  - Projects: `PROJ`, `AAP`, `TEST`
  - Workspaces: `project-a`, `project-b`, `workspace-1`
- **RATIONALE**: Tests should be portable and not tied to any specific organization's configuration
- **ENFORCEMENT**: When writing or modifying tests, search for organization-specific terms and replace with generic equivalents

**IMPORTANT**: These testing requirements must be followed for code changes:

1. **Create Tests for New Methods**
   - When creating any new method or function, **always create a corresponding test**
   - Test files should mirror the structure of the source code (e.g., `devflow/session/manager.py` → `tests/test_session_manager.py`)
   - Tests must cover:
     - Happy path (expected behavior)
     - Error cases (exceptions, edge cases)
     - Boundary conditions
     - Integration with other components (using mocks)

2. **Run Related Unit Tests After Code Changes**
   - **After completing each task with code changes**, run only the unit tests related to the changed code
   - CI/CD runs the complete test suite
   - **Documentation-only changes** (markdown files, docs/, CHANGELOG.md) do NOT require running pytest
   - **Workflow-only changes** (.github/workflows/ without code changes) do NOT require running pytest
   - Verify that all tests pass before marking a code change task as complete
   - This ensures that new changes don't break existing functionality
   - If any tests fail:
     - Fix the failing tests immediately
     - Investigate whether the failure indicates a regression
     - Update tests if the new behavior is intentional

3. **Clear Python Cache After Model Changes**
   - **CRITICAL**: When making changes to Pydantic models (in `devflow/config/models.py` or other model files):
     - Python caches bytecode (.pyc files) which can cause tests to pass locally using old model definitions
     - This creates false positives where tests pass locally but fail in CI/CD
     - **Always clear cache and reinstall** after model changes:
       ```bash
       # Clear Python bytecode cache
       find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
       find . -name "*.pyc" -delete 2>/dev/null || true

       # Reinstall package in development mode
       pip install -e . --no-deps

       # Run tests to verify changes
       pytest
       ```
   - **Why this matters**: Changing field names, moving fields between models, or removing fields will not be reflected in tests until the cache is cleared
   - **Example**: Moving `last_used_workspace` from `PromptsConfig` to `RepoConfig` required cache clearing to properly test

4. **Run Integration Tests**
   - Integration tests are located in `integration-tests/` directory
   - **Run all tests**: Use `./run_all_integration_tests.sh` to run the complete test suite
     - **Can be run from inside Claude Code** - uses environment isolation to avoid conflicts
     - Normal mode: `./run_all_integration_tests.sh`
     - Debug mode: `./run_all_integration_tests.sh --debug` (enables `set -x`)
     - Output saved to `/tmp/daf_integration_tests_YYYYMMDD_HHMMSS.log`
     - Fails fast (exits on first test failure)
   - **Environment isolation**: The test runner automatically:
     - Unsets `DEVAIFLOW_IN_SESSION` to bypass safety guards
     - Unsets `AI_AGENT_SESSION_ID` to isolate from parent session
     - Sets `DEVAIFLOW_HOME` to `/tmp/daf-integration-tests-$$` for data isolation
     - Restores original environment variables on exit
     - Cleans up temporary data directory
     - This ensures integration tests don't interfere with your actual session
   - Available integration tests:
     - `./test_jira_green_path.sh` - Complete JIRA workflow (new → update → open → complete)
     - `./test_collaboration_workflow.sh` - Export/import and multi-session support
     - `./test_time_tracking.sh` - Time tracking features (pause, resume, time command)
     - `./test_templates.sh` - Template system (save, list, use, delete)
     - `./test_jira_sync.sh` - JIRA sync features (sprint sync, ticket sync)
     - `./test_readonly_commands.sh` - Read-only commands that work inside Claude Code
     - `./test_multi_repo.sh` - Multi-repository workflow (cross-repo features, conversation isolation)
     - `./test_session_lifecycle.sh` - Session lifecycle (link, unlink, delete operations)
     - `./test_investigation.sh` - Investigation-only sessions (read-only mode, no branch)
     - `./test_error_handling.sh` - Error handling and validation (edge cases, graceful failures)
   - Integration tests validate end-to-end workflows and catch issues that unit tests miss
   - **Do not mark work as complete** until integration tests pass
   - If integration tests fail:
     - Review the test output carefully
     - Fix any issues in your implementation
     - Update integration test expectations if behavior changed intentionally

4. **Testing Best Practices**
   - Use `monkeypatch` for mocking in pytest
   - Mock external dependencies (JIRA API, subprocess calls, file system operations)
   - Use `temp_cs_home` fixture for tests that need a clean session directory
   - Name test functions descriptively: `test_<function_name>_<scenario>`
   - Keep tests focused and independent (each test should be runnable in isolation)

**Example Testing Workflow**:
```bash
# CODE CHANGE EXAMPLE:
# 1. Implement new method in devflow/session/manager.py
# 2. Create test in tests/test_session_manager.py
# 3. Run tests to verify new functionality (can run inside Claude Code)
pytest tests/test_session_manager.py

# 4. Run only the related unit tests before completing the task
pytest tests/test_session_manager.py

# 5. Run integration tests if needed (can run inside Claude Code with test runner)
cd integration-tests && ./run_all_integration_tests.sh

# 6. Only mark task as complete if ALL tests pass (unit + integration)

# DOCUMENTATION-ONLY CHANGE EXAMPLE:
# 1. Update docs/developer/publishing-to-pypi.md
# 2. Update RELEASING.md
# 3. No pytest needed - mark task complete after verifying changes
```

### Test Coverage Strategy

**Target**: Maintain >80% code coverage (currently targeting 70% for open source release)

When working on improving test coverage, follow this systematic approach to efficiently reach the target:

1. **Run Initial Coverage Analysis**
   ```bash
   pytest --cov=devflow --cov-report=json --cov-report=term
   ```
   This generates `coverage.json` with detailed line-by-line coverage information.

2. **Calculate Missing Lines**
   - Check current coverage percentage and total lines
   - Calculate how many additional lines need to be covered to reach the target
   - Example: If at 68% (13,714/20,028 lines) and targeting 70% (14,020 lines needed), you need 306 more lines

3. **Identify Most Promising Files**
   a. **Priority 1: High-impact files** - Files with many missing lines (30+ uncovered lines) that are critical to functionality
   b. **Priority 2: Medium-impact files** - Files with 15-30 missing lines
   c. **Priority 3: Low-hanging fruit** - Files with 5-15 missing lines that are easy to test

   Focus on files where you can cover the most lines with the least effort. Skip:
   - Complex integration code that requires extensive mocking
   - Edge cases in rarely-used features
   - Legacy code that will be refactored

4. **Create Targeted Tests**
   - For each target file, create a `test_<module>_extended.py` file
   - Write tests that specifically target uncovered lines identified in step 3
   - Aim to create tests for **10+ modules** before running coverage again
   - Target **400+ total lines** of missing coverage in a single batch to minimize coverage recalculation time

   Example test file naming:
   ```
   tests/test_info_command_extended.py
   tests/test_context_commands_extended.py
   tests/test_sync_command_extended.py
   ```

5. **Run Individual Test Files**
   - Before running full coverage, test each new file individually:
   ```bash
   pytest tests/test_info_command_extended.py -v
   pytest tests/test_context_commands_extended.py -v
   ```
   - Fix any failing tests immediately
   - This prevents wasting time on coverage calculation if tests don't pass

6. **Run Coverage Again**
   ```bash
   pytest --cov=devflow --cov-report=json --cov-report=term
   ```
   - Verify that coverage has increased
   - If not at target yet, repeat from step 2

7. **Iterate Until Target Reached**
   - Continue the cycle: analyze → identify → create tests → validate → measure
   - Track progress: document coverage percentage after each iteration
   - **IMPORTANT**: Run coverage calculation sparingly (every 10+ modules) as it's time-consuming

**Example Workflow**:
```bash
# Step 1: Initial coverage
pytest --cov=devflow --cov-report=json --cov-report=term
# Result: 68.19% (13,658/20,028), need 361 more lines

# Step 2: Identify high-priority files from coverage.json
# - info_command.py: 38 missing lines
# - claude_commands.py: 38 missing lines
# - permissions.py: 23 missing lines
# - context_commands.py: 19 missing lines
# ... (select 10+ files targeting 400+ total lines)

# Step 3: Create comprehensive test files for all targets
# (Create 10+ test files in one batch)

# Step 4: Run individual tests to validate
pytest tests/test_info_command_extended.py -v
pytest tests/test_permissions_extended.py -v
# ... (fix any failures)

# Step 5: Run coverage once after all tests pass
pytest --cov=devflow --cov-report=json --cov-report=term
# Check if target reached, if not repeat from step 2
```

**Efficiency Tips**:
- **Batch your work**: Create tests for 10-15 modules at once, then run coverage ONCE
- **Don't run coverage after every test**: Coverage calculation takes 2-3 minutes
- **Focus on high-value targets**: 5 files with 30 missing lines each = 150 lines in one batch
- **Validate tests first**: Always run individual test files before running full coverage
- **Use coverage.json**: Parse it to programmatically identify best targets

### Documentation Updates

**IMPORTANT**: When completing a task that adds new features or changes existing functionality, you MUST update the relevant documentation:

1. **Update README.md** if the changes affect:
   - Core features or key functionality
   - Installation or setup process
   - Quick start examples
   - High-level overview of the tool

2. **Update dodevflow/** files when:
   - Adding new commands → update `dodevflow/07-commands.md`
   - Changing command behavior → update relevant docs file
   - Adding new workflows → update `dodevflow/14-workflows.md`
   - Changing configuration → update `dodevflow/06-configuration.md`
   - Adding troubleshooting info → update `dodevflow/11-troubleshooting.md`

3. **Update design/** files when:
   - Changing architecture or design decisions → update `design/` files
   - Adding new integration points → update relevant design docs
   - Modifying data models or schemas → update technical design docs

4. **Update AGENT.md** when:
   - Completing a feature tracked in JIRA → add to "Completed Enhancements" section
   - Adding new coding standards or best practices
   - Changing development workflows or testing requirements

**Documentation Update Checklist:**
```bash
# After completing a task, check:
- [ ] Is this a user-facing feature? → Update dodevflow/07-commands.md
- [ ] Does this change how users interact with the tool? → Update relevant dodevflow/
- [ ] Is this tracked in JIRA and now complete? → Update AGENT.md "Completed Enhancements"
- [ ] Does this change core architecture? → Update design/ files
- [ ] Does this affect the README overview? → Update README.md
```

**Example Workflow:**
```bash
# 1. Complete feature (e.g., daf jira view command)
# 2. Update documentation:
#    - Add command to dodevflow/07-commands.md
#    - Add to quick reference table in dodevflow/07-commands.md
#    - Update relevant design docs
#    - Add to AGENT.md "Completed Enhancements" section if applicable
# 3. Verify all tests pass
# 4. Mark task as complete
```

### JSON Output Implementation

**IMPORTANT**: All CLI commands support `--json` flag for machine-readable output. When implementing or modifying commands, you MUST ensure clean JSON output without mixed text.

#### The Problem

Commands that output both informational text AND JSON break JSON parsing for automation:

```bash
# BAD - Mixed text and JSON
$ daf jira create bug --summary "Test" --json
Using project from config: "PROJ"
Discovering JIRA custom field mappings...
{"success": true, "data": {...}}
```

This mixed output cannot be parsed as JSON.

#### The Solution: `console_print()` Pattern

Use the `console_print()` wrapper function that automatically suppresses output when `--json` mode is active:

```python
from daf.cli.utils import console_print

# This will only print if NOT in JSON mode
console_print("[green]✓[/green] Operation successful")
console_print(f"[dim]Using config value: {value}[/dim]")
```

#### Implementation Steps

**1. Import the Helper** (in CLI command files: `devflow/cli/commands/*.py`):

```python
from daf.cli.utils import console_print
```

**2. Replace console.print() Calls**:

```python
# Before
if not is_json_mode():
    console.print("[dim]Using cached field mappings from config[/dim]")

# After
console_print("[dim]Using cached field mappings from config[/dim]")
```

**3. For Lower-Level Modules** (e.g., `devflow/jira/client.py`):

Lower-level modules can't import from `daf.cli.utils` due to circular dependencies. Use local wrappers:

```python
def _is_json_mode() -> bool:
    """Check if --json flag is active."""
    return "--json" in sys.argv

def _console_print(*args, **kwargs) -> None:
    """Print to console only if not in JSON mode."""
    if not _is_json_mode():
        console.print(*args, **kwargs)
```

#### Best Practices

**DO** ✅:
- Wrap ALL informational output with `console_print()`
- Wrap success and error messages
- Keep prompts conditional (check `is_json_mode()` before prompting)
- Use standardized `json_output()` function for JSON responses

**DON'T** ❌:
- Don't use bare `console.print()` in JSON-enabled commands
- Don't forget error handling output
- Don't output JSON without the wrapper

#### Testing JSON Output

**NOTE FOR AI ASSISTANTS**: The examples below use `DAF_MOCK_MODE=1` for developer testing only. When working in AI assistant sessions, NEVER use `DAF_MOCK_MODE=1` - always run commands without this prefix (e.g., `daf jira view PROJ-12345`, not `DAF_MOCK_MODE=1 daf jira view PROJ-12345`).

Verify clean JSON output (for developers testing the tool):

```bash
# Should output ONLY valid JSON, no text
# NOTE: DAF_MOCK_MODE=1 is ONLY for testing the daf tool itself, NOT for use in AI assistant sessions
DAF_MOCK_MODE=1 daf jira create bug --summary "Test" --description "Test" --priority Major --json
DAF_MOCK_MODE=1 daf jira view PROJ-12345 --json
DAF_MOCK_MODE=1 daf sync --json
```

For complete implementation details, see [JSON_OUTPUT_GUIDE.md](JSON_OUTPUT_GUIDE.md).

## Context Files for Initial Prompts

The tool supports configurable context files that are automatically included in the initial prompt when creating or opening sessions. This helps Claude understand your project's context, standards, and architecture.

### Default Context Files

Two files are always included (if they exist):
- **AGENT.md** - Agent-specific instructions
- **CLAUDE.md** - Project guidelines and standards

### Additional Context Files

You can configure additional context files using `daf config context` commands. Context files can be:
- **Local files** (e.g., `ARCHITECTURE.md`, `DESIGN.md`) - Claude will use the Read tool
- **URLs** (e.g., GitHub/GitLab raw URLs) - Claude will use the WebFetch tool

### Managing Context Files

```bash
# List all configured context files
daf config context list

# Add a local file
daf config context add ARCHITECTURE.md "system architecture"

# Add a URL
daf config context add https://github.com/org/repo/blob/main/STANDARDS.md "coding standards"

# Remove a context file
daf config context remove ARCHITECTURE.md

# Reset to defaults (removes all configured files)
daf config context reset
```

### How It Works

When you create or open a session:
1. The initial prompt includes instructions to read default files (AGENT.md, CLAUDE.md)
2. Any configured additional files are also included
3. Claude automatically detects whether to use Read (local) or WebFetch (URL) based on the path

This ensures Claude has all necessary context before starting work on your task.

## Common Tasks

### Development

**IMPORTANT**: This project uses pip for installation. The `daf` command is installed globally via pip.

Before completing code changes or opening a pull request, run the package-wide
type check in addition to the focused tests for the affected code:
`mypy devflow/`. Type-checking is required; do not treat mypy failures as
advisory.

```bash
# Install locally for development (from project root)
pip install -e .

# Reinstall after making changes
pip install --upgrade --force-reinstall .

# Run tests
pytest

# Run with coverage
pytest --cov=devflow --cov-report=html

# Format code
black devflow/ tests/

# Lint
ruff check devflow/ tests/

# Required package-wide type check
mypy devflow/

# Run CLI (after pip install)
daf --help
```

### Installation

```bash
# Install from PyPI (recommended for users)
pip install devaiflow

# Install from local directory (for contributors)
pip install .

# Install in editable mode (for development)
pip install -e .

# Uninstall
pip uninstall devaiflow

# Upgrade to latest version
pip install --upgrade devaiflow
```

### Generating Combined Documentation for LLM Upload

To generate a single combined markdown file for NotebookLM upload (or any LLM context), run this from the project root:

```bash
{
  echo "# DevAIFlow — Combined Documentation"
  echo ""
  echo "Auto-generated combined export of all project documentation."
  echo ""
  for f in README.md $(find docs -name '*.md' -not -name 'notebooklm-export.md' | sort); do
    echo ""
    echo "# === $f ==="
    echo ""
    cat "$f"
  done
  echo ""
  echo "# === CHANGELOG.md (recent) ==="
  echo ""
  awk '/^## \[[0-9]/{n++} n>2{exit} {print}' CHANGELOG.md
  echo ""
  echo "*(Earlier versions omitted — see CHANGELOG.md for full history)*"
} > docs/notebooklm-export.md
```

This produces `docs/notebooklm-export.md` containing:
- `README.md`
- All `docs/*.md` files (excluding `notebooklm-export.md` itself)
- Recent CHANGELOG (Unreleased + first 2 released versions)

The file is listed in `.gitignore` since it is a generated artifact. Regenerate it during each release (see the release skill post-release checklist).

## Implementation Phases

### Phase 1: MVP (Core Functionality)
- Basic CLI structure (Click)
- Session creation and storage
- Simple session list/open commands
- File-based session ID capture

### Phase 2: JIRA Integration
- JIRA REST API client
- Auto status transitions
- `daf sync` command
- Time tracking

### Phase 3: Enhanced UX
- Rich console output
- Smart repo detection
- Export functionality
- Context injection on resume

### Phase 4: TUI
- Textual-based interactive UI
- Keyboard navigation
- Real-time JIRA sync
- Session timeline view

## Dependencies

### Core
- `click` - CLI framework
- `pydantic` - Config validation
- `rich` - Beautiful terminal output
- `requests` - HTTP client for JIRA REST API

### Development
- `pytest` - Testing framework
- `pytest-cov` - Coverage reporting
- `black` - Code formatter
- `ruff` - Fast Python linter
- `mypy` - Static type checker

### Future
- `textual` - TUI framework (Phase 4)

## Integration Points

### Claude Code
- Session files: `~/.claude/projects/{encoded-path}/{session-uuid}.jsonl`
- Resume command: `claude --resume {uuid}`
- Launch command: `claude code` (in project directory)

### Issue Tracker Backends

DevAIFlow uses a multi-backend architecture supporting multiple issue trackers. See [Issue Tracker Architecture](docs/issue-tracker-architecture.md) for complete documentation.

**Supported Backends:**
- **JIRA** (`devflow/jira/`) - JIRA REST API (v2/v3 auto-detection)
- **GitHub Issues** (`devflow/github/`) - GitHub CLI (`gh`)
- **Mock** (`devflow/issue_tracker/mock_client.py`) - In-memory testing

**JIRA REST API:**
- Authentication: API token via `JIRA_API_TOKEN` environment variable
- Base URL: Configurable via `JIRA_URL` (e.g., `https://jira.example.com`)
- Endpoints used:
  - GET `/rest/api/2/issue/{key}` - Fetch ticket details
  - POST `/rest/api/2/issue/{key}/comment` - Add comments
  - POST `/rest/api/2/issue/{key}/transitions` - Transition status
  - POST `/rest/api/2/issue/{key}/attachments` - Upload files
  - POST `/rest/api/2/search` - Search/list tickets

**GitHub Issues:**
- Authentication: GitHub CLI (`gh auth login`)
- API: GitHub CLI (`gh issue view`, `gh issue create`, etc.)
- Auto-detection: Repository from git remotes (upstream → origin)

### Git
- Create branch: `git checkout -b {branch-name}`
- Check status: `git status --porcelain`

## Configuration Schema

```python
from pydantic import BaseModel, Field
from typing import List, Dict, Optional

class JiraTransitionConfig(BaseModel):
    from_status: List[str] = Field(alias="from")
    to: str
    prompt: bool = False
    on_fail: str = "warn"

class JiraConfig(BaseModel):
    url: str
    user: str
    transitions: Dict[str, JiraTransitionConfig]
    auto_comment: bool = True
    time_tracking: bool = True

class RepoConfig(BaseModel):
    workspace: str
    detection: Dict[str, str]
    keywords: Dict[str, List[str]]

class Config(BaseModel):
    jira: JiraConfig
    repos: RepoConfig
```

## Session Data Models

```python
from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel

class WorkSession(BaseModel):
    start: datetime
    end: Optional[datetime] = None
    duration: Optional[str] = None
    user: Optional[str] = None  # Username of person who worked on this session

class ConversationContext(BaseModel):
    """Context for a single Claude Code conversation within a session.

    Each conversation represents work in one repository/directory for a session.
    A session can have multiple conversations (one per repository) when working
    on cross-repository features.
    """
    ai_agent_session_id: str  # UUID for Claude Code conversation
    project_path: Optional[str] = None  # Full path to repo
    branch: Optional[str] = None  # Git branch for this repo
    base_branch: str = "main"  # Base branch
    remote_url: Optional[str] = None  # Git remote URL (for fork support)
    created: datetime = Field(default_factory=datetime.now)
    last_active: datetime = Field(default_factory=datetime.now)
    message_count: int = 0
    prs: List[str] = Field(default_factory=list)
    repo_name: Optional[str] = None  # Repository directory name
    relative_path: Optional[str] = None  # Path relative to workspace root
    temp_directory: Optional[str] = None  # For ticket_creation sessions
    original_project_path: Optional[str] = None  # Original path before temp clone

class Session(BaseModel):
    """DevAIFlow session tracking JIRA ticket work.

    IMPORTANT: Multi-conversation architecture
    - Sessions can have multiple conversations (one per repository)
    - Use session.active_conversation to get current conversation
    - Use session.conversations dict to access all conversations by working_dir
    - Per-conversation data: ai_agent_session_id, project_path, branch, message_count, prs
    - Session-level data: issue_key, goal, status, work_sessions
    """
    issue_key: str
    goal: str
    working_directory: str  # Active repository name
    status: str  # created, in_progress, paused, complete
    created: datetime
    last_active: datetime
    conversations: Dict[str, ConversationContext] = {}  # Key: working_dir
    work_sessions: List[WorkSession] = []
    time_tracking_state: str = "paused"
    tags: List[str] = []
    session_type: str = "development"  # development, ticket_creation, investigation

    @property
    def active_conversation(self) -> Optional[ConversationContext]:
        """Get the active conversation based on working_directory.

        Returns None if no conversation exists for current working_directory.
        """
        return self.conversations.get(self.working_directory)
```

## Best Practices

1. **Always use type hints** - Makes code self-documenting and catches errors early
2. **Validate inputs with Pydantic** - Catch configuration errors immediately
3. **Use Rich for output** - Consistent, beautiful terminal UI
4. **Test with mocks** - Don't rely on external services in tests
5. **Log errors, don't swallow** - Help users debug issues
6. **Graceful degradation** - Tool should work even if JIRA/git fails

## Completed Enhancements

- ✓ Learning-based repo suggestions (track which repos are used for which ticket types)
- ✓ Markdown export for session documentation
- ✓ Session templates for reusable configurations
- ✓ AI-powered session summaries
- ✓ Automatic context loading (AGENT.md, CLAUDE.md, JIRA tickets)
- ✓ Store concatenated goal (JIRA key + title) in session.goal field
- ✓ daf sync includes tickets in 'In Progress' status
- ✓ daf open pulls latest changes when creating branch from default
- ✓ daf jira view command for reliable JIRA ticket reading
- ✓ Initial prompt uses daf jira view instead of curl
- ✓ JiraClient uses JIRA_AUTH_TYPE environment variable
- ✓ Comprehensive user documentation and guides
- ✓ Prompt to create PR/MR during daf complete with auto-commit and JIRA linking
- ✓ Custom field discovery for JIRA integration
\- ✓ daf jira update command to update issue fields
- ✓ daf jira create command with project/workstream configuration - Fix for missing project parameter
- ✓ daf config tui
- ✓ Auto-transition JIRA ticket to In Progress when reopening closed session
- ✓ Configurable context files for initial prompts
- ✓ Enhanced daf jira update to support all editable fields with dynamic discovery
  - Editable field discovery using /rest/api/2/issue/{key}/editmeta
  - Support for update-only fields like git-pull-request
  - --git-pull-request option with auto-append functionality
  - daf jira view displays PR links
  - Dynamic CLI option generation for both create and update commands
  - `daf jira update PROJ-12345 --help` discovers and shows all editable fields for that specific issue
  - `daf jira create --help` shows dynamically generated options from cached creation fields
  - Universal --field option for both create and update commands
  - Field type handling for multiurl, option, array, priority, user, version fields
  - Improved formatting for complex fields (version fields show names instead of JSON)
  - Lazy on-demand discovery for update command (no caching, fresh per issue)
  - Cached discovery for create command (stored in config.json, refreshable)
- ✓ Prompt to sync feature branch with base branch when opening sessions
  - Check if branch is behind base branch before opening session
  - Display number of commits behind
  - Prompt user to update with latest changes
  - Support for merge or rebase strategy
  - Graceful conflict handling with clear instructions
  - Auto-fetch from remote for up-to-date comparisons
  - Skip check if branch is up-to-date or not in git repository
- ✓ Session export/import handles git branch synchronization for team handoff
  - Export (daf complete --attach-to-jira): Prompts to commit uncommitted changes and push branch to remote
  - WIP commits created with proper attribution when exporting
  - Import (daf open): Automatically fetches branch from remote if missing
  - Merges remote changes if local branch is behind
  - Graceful handling of missing remote branches
  - Added git utility functions: fetch_and_checkout_branch(), remote_branch_exists()
- ✓ Automated release management with daf release command
  - Auto-detects release type (major, minor, patch) from version numbers
  - Cross-platform permission checking (GitLab 40/50 or GitHub maintain/admin required)
  - Automated version file updates (devflow/__init__.py, setup.py)
  - Automated CHANGELOG.md updates with new version sections
  - Runs complete unit test suite (blocks if failed)
  - Runs integration tests with user confirmation if failed
  - Creates git branches (release/X.Y or hotfix/X.Y.Z)
  - Creates annotated git tags (vX.Y.Z)
  - Automatic dev version bumping for next release
  - Dry-run mode for preview without execution
- ✓ Release approval workflow with daf release approve command
  - Validates release preparation (tag exists, versions correct)
  - Pushes release branch and tag to remote
  - Creates GitLab/GitHub release with CHANGELOG content
  - For minor/major: merges release branch to main and bumps to next minor dev version
  - For patch: pushes tag only, no main branch changes
  - Supports dry-run mode for preview
  - Complete post-release automation (push, release, merge)
  - Force mode for emergency releases
  - Protected from running inside AI assistant sessions
  - Works with both GitHub and GitLab (including self-hosted)
  - Comprehensive test coverage: 60 tests (version parsing, permissions, workflows)
  - Comprehensive test coverage for export/import branch sync
- ✓ Sprint detection type safety improvements in JiraClient
  - Added isinstance() checks before string operations on sprint data
  - Fixed potential None/non-string handling in sprint field extraction
  - Applied to get_ticket(), get_ticket_detailed(), and list_tickets() methods
  - Ensures robust handling of various sprint data formats from JIRA API
- ✓ daf config tui
  - Set workspace directory for repository discovery in daf new/open commands
  - Interactive prompt with current value display
  - Path validation and tilde expansion support
  - Shows count of discovered directories in workspace
  - Documentation added to dodevflow/06-configuration.md and dodevflow/07-commands.md
- ✓ Configurable JIRA comment visibility
  - Added comment_visibility_type and comment_visibility_value config fields
  - JiraClient loads visibility settings from config
  - daf config tui
  - Removed misleading warning in complete_command.py
  - Comprehensive test coverage with 11 tests
  - Documentation added to dodevflow/06-configuration.md and dodevflow/07-commands.md
- ✓ Session info display command
  - daf info command displays detailed session information
  - Shows Claude Code session UUID for manual resumption
  - Displays session metadata, work sessions, and time tracking
  - Useful for debugging and session inspection
- ✓ Repair tool for corrupted Claude Code conversations
  - daf repair command to fix corrupted .jsonl conversation files
  - Handles malformed JSON lines in Claude Code session files
  - Validates and repairs conversation file structure
  - Preserves valid messages while removing corrupted entries
- ✓ Changelog history display in JIRA view
  - daf jira view now displays ticket changelog/history
  - Shows status transitions, assignee changes, and field updates
  - Helps track ticket progress and changes over time
  - Formatted display with timestamps and change details
- ✓ Configurable prompt defaults for session workflow
  - Added prompts configuration section in config
  - auto_commit_on_complete: Skip commit prompt during completion
  - auto_accept_ai_commit_message: Auto-accept AI-generated commit messages
  - auto_add_issue_summary: Auto-add session summary to issue tracker (JIRA/GitHub/GitLab)
  - auto_create_pr_on_complete: Auto-create PR/MR on completion
  - Reduces repetitive prompts for power users
  - Documentation added to dodevflow/06-configuration.md
- ✓ Git hosting platform detection improvements
  - Improved command syntax for merge/pull request detection
  - Enhanced error handling and messaging
  - Better diagnostics when PR/MR detection fails
- ✓ Comprehensive conflict resolution guidance for daf open
  - Enhanced conflict detection when opening sessions with branch sync
  - Displays detailed conflict information (file count, preview)
  - Provides step-by-step resolution instructions
  - Shows merge vs rebase context in error messages
  - Prevents silent continuation after merge conflicts
- ✓ Interactive TUI for configuration
  - daf config tui command launches interactive configuration interface
  - Built with Textual framework for rich terminal UI
  - Supports all config fields with validation
  - Tab navigation between sections
  - Real-time validation and error feedback
  - Save/cancel workflow
- ✓ Configuration UI enhancements
  - Multi-model dropdown for selecting AI models
  - Improved patch system documentation link in UI
  - Enhanced user experience for patch configuration
- ✓ Branch verification before commit in daf complete
  - Prevents committing to wrong branch if user manually switched branches
  - Checks current branch matches session branch BEFORE marking complete
  - Auto-checkout session branch if no uncommitted changes exist
  - Clear error and abort if uncommitted changes prevent branch switch
  - Comprehensive test coverage for all branch mismatch scenarios
  - Ensures data integrity and prevents accidental commits to wrong branches
- ✓ Session types for specialized workflows
  - Added `session_type` field to Session model (default: "development")
  - Implemented `daf jira new` command for ticket creation workflow
  - Session type "ticket_creation" skips branch creation automatically
  - Analysis-only constraints enforced in initial prompt and on reopen
  - Prevents accidental code modifications during JIRA ticket creation
  - Auto-generates session names from goal description
  - Supports all issue types: epic, story, task, bug
  - Comprehensive test coverage for session types
  - Documentation added to dodevflow/07-commands.md
  - **IMPORTANT for agents**: When in ticket_creation sessions, use the parent value from session goal as `--parent` parameter in `daf jira create` command
- ✓ Fixed branch creation prompt for reopened ticket_creation sessions
  - Fixed bug where reopening a ticket_creation session would incorrectly prompt to create a git branch
  - Session type check now happens BEFORE is_first_launch condition to prevent prompt
  - Ticket creation sessions never prompt for branch creation regardless of session state
  - Test added: test_reopen_ticket_creation_session_never_prompts_for_branch
  - Ensures consistent analysis-only behavior for ticket_creation sessions
- ✓ Parent field mapping system for JIRA issue creation
  - Replaced --epic with --parent parameter in all daf jira create commands
  - Config patch 004-parent-field-mapping.json maps issue types to logical field names
  - Automatic field resolution: story/task/bug → epic_link, sub-task → parent
  - Uses existing field_mappings system (no hardcoded field IDs)
  - Backward compatible with fallback to epic_link
  - Single consistent --parent interface across all commands
  - Ready for future sub-task support
- ✓ Optional Claude prompt to run unit tests and verify they pass
  - Added show_prompt_unit_tests field to PromptsConfig (default: true)
  - Testing instructions shown in initial Claude prompt for development sessions
  - Instructs Claude to run pytest after code changes, create tests for new methods, and fix failures
  - Only shown for development sessions (not ticket_creation or other types)
  - Configurable via daf config tui
  - Can be disabled with daf config tui
  - Integrated into TUI configuration editor
  - Comprehensive test coverage for all scenarios
- ✓ Context file management UI in TUI
  - Interactive context file management directly in the TUI (Context Files tab)
  - Add/Edit/Remove context files with full UI workflow
  - Path validation for local files and URLs (http/https)
  - Required field validation (path and description)
  - Real-time list refresh after add/edit/remove operations
  - Clear visual feedback with notifications for all operations
  - Edit button opens pre-filled modal for modifying existing files
  - Remove button with confirmation via list refresh
  - Keyboard navigation supported (Tab, Enter, Escape)
  - Eliminates need to use CLI commands for context file management
  - Comprehensive test coverage (6 new tests)
  - Documentation updated in dodevflow/06-configuration.md
- ✓ daf complete skips git operations for ticket_creation sessions
  - Added session_type check before commit block (lines 131-185 in complete_command.py)
  - Added session_type check before PR/MR block (lines 187-262 in complete_command.py)
  - Ticket creation sessions skip all git operations (commit, PR/MR)
  - Development sessions continue to perform full git workflow
  - Session still marks as complete and adds JIRA summary for all session types
  - Comprehensive test coverage (new test: test_complete_ticket_creation_session_skips_git_operations)
  - Documentation updated in dodevflow/07-commands.md with session type behavior
- ✓ Portable session export/import with relative repository paths
  - Sessions now store both absolute (project_path) and relative paths (relative_path + repo_name)
  - New sessions automatically compute relative paths from workspace configuration
  - Export/import reconstructs full paths using importer's workspace configuration
  - Enables portable session handoff between team members with different workspace structures
  - Auto-migration converts existing sessions to relative paths when loaded
  - Backward compatible: sessions without relative paths continue to work
  - Comprehensive test coverage (9 new tests in test_portable_paths.py)
  - All existing tests pass (926 tests total)
- ✓ Diagnostic logs included in session export/import for better debugging
  - Export includes all diagnostic logs from $DEVAIFLOW_HOME/logs/
  - Import restores logs to namespaced location $DEVAIFLOW_HOME/logs/imported/{timestamp}/
  - Logs namespaced by timestamp to avoid conflicts with current logs
  - Preserves diagnostic history for debugging issues across team handoffs
  - Shared implementation in ArchiveManagerBase for both export/import and backup/restore
  - Backup/restore also includes diagnostic logs automatically
  - Comprehensive test coverage (7 new tests: 4 for export/import, 3 for backup/restore)
  - All existing tests pass (984 tests total)
  - Documentation updated in dodevflow/07-commands.md
- ✓ daf notes command to view session notes
  - New `daf notes` command displays all notes for a session in chronological order
  - Supports filtering by session name or JIRA key
  - Supports --latest flag to view notes for most recently active session
  - Displays notes in formatted markdown with timestamps
  - Shows JIRA key if associated with session
  - Comprehensive test coverage (8 new tests for view_notes function)
  - Updated integration tests to use correct syntax (daf note for add, daf notes for view)
  - All tests pass (1028 tests total)
  - Documentation updated in dodevflow/07-commands.md with examples and quick reference table
- ✓ Branch conflict resolution for daf new and daf open commands
  - Detects when suggested branch name already exists before attempting to create
  - Interactive menu with 4 resolution options: add suffix, use existing, custom name, or skip
  - Suffix option automatically validates new name doesn't exist
  - Custom name option allows retry if name conflicts
  - Empty name validation prevents invalid branches
  - Consistent UX between daf new (interactive) and daf open (auto mode for synced sessions)
  - Supports using existing branches (option 2) for continuing work on merged branches
  - Never deletes existing branches to preserve history
  - Comprehensive test coverage (12 new tests in test_branch_conflict.py)
  - All tests pass (1054 tests total)
  - Documentation updated in dodevflow/07-commands.md with examples and use cases
  - Design document updated (design/05-git-integration.md) to mark as implemented
- ✓ Session exports exclude diagnostic logs for privacy
  - Diagnostic logs (complete.log, open.log) are global files containing info from ALL sessions
  - Session exports are for team handoffs and should only include session-specific data
  - Removed _add_diagnostic_logs() call from ExportManager.export_sessions()
  - Removed _restore_diagnostic_logs() call from ExportManager.import_sessions()
  - Backup/restore operations still include diagnostic logs (full system state)
  - Updated tests: test_export_excludes_diagnostic_logs(), test_import_without_diagnostic_logs_succeeds()
  - Documentation updated in dodevflow/07-commands.md with privacy note and comparison table
  - Privacy protection: prevents leaking information about other sessions/tickets during team handoffs
- ✓ Conversation file persistence for temp directory sessions
  - Fixed issue where reopening daf jira new sessions would generate new session IDs instead of resuming
  - Root cause: Temp directories are deleted and recreated on reopen, changing the conversation file path
  - Solution: Backup conversation file before deleting old temp directory, restore to new temp directory
  - Modified conversation file check in open_command.py to skip "new session ID" logic for temp directory sessions
  - Conversation files are now preserved when temp directories are recreated
  - Edge case handling: Works even if temp directory was deleted by system cleanup (conversation file persists in ~/.claude/projects/)
  - Added tests: test_temp_directory_conversation_file_persistence() and test_temp_directory_conversation_file_persistence_when_temp_dir_deleted()
  - All 1083 tests pass
  - Documentation: Conversation files stored at ~/.claude/projects/<encoded_path>/<uuid>.jsonl
  - For temp directory sessions, files are backed up and restored during temp directory recreation
  - Key insight: Conversation files are stored separately from temp directories, so they persist even if temp dir is deleted
- ✓ Import workflow: Branch sync before checkout
  - Fixed issue where daf open prompts to create branch instead of fetching from remote for imported sessions
  - Root cause: _handle_branch_checkout() ran before _sync_branch_for_import(), so it prompted to create before checking remote
  - Solution: Reordered function calls in open_command.py - _sync_branch_for_import() now runs BEFORE _handle_branch_checkout()
  - When opening imported session, if branch doesn't exist locally but exists on remote: automatically fetches and checks out
  - If branch exists locally but is behind remote: prompts to merge/rebase with clear conflict handling
  - Only prompts to create new branch if it doesn't exist on remote either
  - Preserves fork support with remote URL detection for cross-organization collaboration
  - Maintains backward compatibility for daf sync sessions (no branch initially)
  - Added comprehensive test suite: test_branch_import_sync.py with 6 new tests
  - All 1131 tests pass
  - Documentation updated in dodevflow/07-commands.md with explicit reference
- ✓ Version 0.1.0 Release
  - First official release of DevAIFlow
  - Created long-lived release/0.1 branch from main
  - Git tag v0.1.0 created and pushed
  - GitLab release created with changelog and JIRA epic link
  - Merged release branch back to main with --no-ff
  - Version bumped to 0.2.0-dev on main for next development cycle
  - Release management process documented in RELEASING.md
  - Update checker module validates version notifications from GitLab releases
  - All 1224 tests pass on release branch
- ✓ Enhanced slash commands with proper plugin structure and metadata
  - Added YAML frontmatter with description field to daf-list-conversations.md
  - Added YAML frontmatter with description field to daf-read-conversation.md
  - Commands now follow Claude Code plugin documentation standards
  - daf skills command preserves frontmatter during installation
  - Commands execute correctly in Claude Code with frontmatter
  - Commands appear in /help with proper descriptions
  - Added 2 new tests to verify frontmatter preservation during install and upgrade
  - All 1226 tests pass
- ✓ Exception-based error handling for JIRA client
  - Replaced boolean return values with exception-based error handling in JiraClient
  - Created custom exception hierarchy (JiraError, JiraAuthError, JiraApiError, JiraNotFoundError, JiraValidationError, JiraConnectionError)
  - All JIRA client methods now raise exceptions instead of returning False or None
  - Exception attributes carry full error context (status_code, field_errors, error_messages, resource_type, resource_id)
  - Removed all console.print() calls from client layer (45 total removed)
  - Command layer now catches exceptions and handles JSON vs text output separation
  - Clean architectural separation: client handles API, commands handle presentation
  - Rich error information preserved through exception attributes
  - Detailed JSON error responses with error codes and field-specific details
  - Updated 13 command files to handle new exception patterns
  - Updated 157+ tests to expect exceptions instead of boolean returns
  - All 1225 tests pass
  - Documentation added to AGENTS.md with exception hierarchy and usage patterns
- ✓ JIRA Wiki markup documentation in daf-cli skill
  - Added comprehensive JIRA Wiki markup requirements to daf-cli skill (devflow/cli_skills/daf-cli/SKILL.md)
  - Syntax comparison table showing Markdown vs JIRA Wiki markup differences
  - Common mistakes section with wrong/correct examples
  - Prominent placement in JIRA Integration section of skill
  - Updated "Tips for Claude Code Sessions" to lead with Wiki markup requirement
  - Skills deployed to workspace via daf skills command
  - Makes Wiki markup requirement more visible in daf-cli skill
  - Addresses issue of Claude forgetting to use JIRA Wiki markup in daf jira new sessions
  - All 1229 tests pass
- ✓ Automatic version check and upgrade prompt for DAF_AGENTS.md (DEPRECATED - replaced by daf-workflow skill in v0.2.0)
  - Note: DAF_AGENTS.md was removed in favor of the daf-workflow skill (see CHANGELOG.md for migration details)
  - Migration logic helps users transition from DAF_AGENTS.md to daf-workflow skill
  - All workflow guidance now provided through skills (daf-workflow, daf-cli, daf-jira-fields)
- ✓ Official Windows OS support for DevAIFlow
  - Fixed SIGTERM signal handling in 4 command files (new_command.py, investigate_command.py, open_command.py, jira_new_command.py)
  - Windows uses SIGBREAK instead of Unix SIGTERM for graceful shutdown
  - Platform detection automatically selects correct signal handler (sys.platform != "win32")
  - File locking already handled: fcntl skipped on Windows, atomic writes used instead
  - Path handling already cross-platform via pathlib.Path throughout codebase
  - Comprehensive Windows installation documentation added to docs/02-installation.md
    - Prerequisites for Windows (Python, Claude Code CLI, Git installation via winget)
    - PowerShell and Command Prompt installation instructions
    - Environment variable configuration for Windows
    - PATH configuration for Python Scripts directory
    - Windows-specific behaviors documented (file locking, path separators, signal handling)
  - Windows troubleshooting section added to docs/11-troubleshooting.md
    - Command not found in PowerShell
    - Python module not found
    - Git commands failures
    - Permission denied errors
    - Path with spaces issues
    - Claude Code launch failures
    - Line ending issues (CRLF vs LF)
    - Integration tests on Windows (WSL/Git Bash required)
    - PowerShell execution policy
    - File locking issues
    - Unicode/encoding errors
    - Antivirus false positives
    - Windows Defender SmartScreen
  - README.md updated with Supported Platforms section
  - All 1566 unit tests pass (3 skipped)
  - Integration tests require WSL or Git Bash on Windows (documented)
  - Windows 10 and Windows 11 officially supported
- ✓ Remove deprecated fields from Session model after multi-conversation migration
  - Removed backward-compatible properties from Session model that were added during migration
  - Deprecated fields removed: ai_agent_session_id, project_path, branch, message_count, prs, current_* computed properties
  - All code now uses session.active_conversation API for per-conversation data
  - Updated commands: complete_command.py, delete_command.py, import_session_command.py, jira_new_command.py
  - Fixed null checks throughout codebase - all active_conversation accesses now guarded with null checks
  - Updated test fixtures to use add_conversation() API instead of deprecated fields
  - Migration ensures sessions without conversations (e.g., ticket_creation) work correctly
  - All 1566 tests pass (3 skipped)
  - Data model now fully aligned with multi-conversation architecture.
- ✓ Interface abstraction for JiraClient to support multiple issue tracking systems
  - Created IssueTrackerClient interface in devflow/issue_tracker/interface.py
  - JiraClient now implements IssueTrackerClient interface
  - Factory pattern for backend selection (create_issue_tracker_client)
  - Configuration support via issue_tracker_backend field (defaults to "jira")
  - MockIssueTrackerClient for testing without external dependencies
  - All 25 public methods abstracted with clear contracts
  - Fully backward compatible - existing JiraClient imports continue to work
  - Comprehensive test coverage (44 new tests in test_issue_tracker_interface.py)
  - All 1660 tests pass (3 skipped)
  - Architecture ready for GitHub Issues, GitLab Issues, or custom backends
  - Documentation added in docs/issue-tracker-architecture.md
- ✓ Interface abstraction for AI agents to support multiple AI backends
  - Created AgentInterface abstract base class in devflow/agent/interface.py
  - ClaudeAgent implements AgentInterface and encapsulates all Claude Code-specific logic
  - Factory pattern for backend selection (create_agent_client)
  - Configuration support via agent_backend field (defaults to "claude")
  - All 10 agent operations abstracted (launch, resume, capture, session management)
  - SessionCapture refactored to use AgentInterface for backward compatibility
  - Updated PromptsConfig with auto_launch_agent field (backward compatible with auto_launch_claude)
  - should_launch_claude_code() updated with backward compatibility for both config fields
  - Fully backward compatible - existing SessionCapture usage continues to work
  - Comprehensive test coverage (22 new tests in test_agent_interface.py)
  - All 1685 tests pass (3 skipped)
  - Architecture ready for GitHub Copilot, ChatGPT, or custom AI agent backends
  - No breaking changes to public APIs
- ✓ Multi-AI assistant support (GitHub Copilot, Cursor, Windsurf)
  - Implemented GitHubCopilotAgent for VS Code with GitHub Copilot integration
  - Implemented CursorAgent for Cursor AI editor
  - Implemented WindsurfAgent for Windsurf (Codeium) editor
  - Updated factory to support "github-copilot"/"copilot", "cursor", and "windsurf" backends
  - Configuration field agent_backend accepts all new backend types
  - Each agent supports launch, resume, and session ID capture (with limitations)
  - Warning documentation: Only Claude Code fully tested, others experimental
  - Comprehensive test coverage (48 total tests in test_agent_interface.py)
  - All 2039 tests pass (3 skipped)
  - Feature support matrix documented with known limitations
  - Ready for community testing and feedback
- ✓ Multiple named workspaces for concurrent multi-branch development (AAP-63377)
  - WorkspaceDefinition model with name, path fields
  - RepoConfig supports List[WorkspaceDefinition] and last_used_workspace
  - Session model includes workspace_name field for persistence
  - Workspace selection with priority resolution (flag > session > last_used > prompt)
  - Updated AAP-60431 check to use (project_path, workspace_name) tuple
  - Allows concurrent sessions on same project in different workspaces
  - Continues blocking concurrent sessions within same workspace
  - daf workspace command group (add, remove, list, set-default, rename)
  - --workspace flag added to daf new and daf open commands
  - Session remembers workspace for automatic reuse on reopen
  - daf list and daf info display workspace information
  - Comprehensive test coverage (14 tests in test_workspace.py)
  - All 67 core tests pass (config + session manager + workspace)
  - Enables VSCode workspace-style multi-branch development workflows
- ✓ Exclude workspace_name from session export/import for portable team handoffs (AAP-63987)
  - Export excludes workspace_name field using model_dump(exclude={'workspace_name'})
  - Imported sessions have workspace_name=None for portability across team members
  - Workspace selection on first open uses standard priority (flag > default > prompt)
  - Session remembers workspace choice after first open for future reopens
  - Prevents workspace conflicts when teammates have different workspace configurations
  - Session model already supports optional workspace_name field (no migration needed)
  - Comprehensive test coverage (2 new tests: export exclusion + import handling)
  - All 2062 tests pass (3 skipped)
  - Documentation updated in docs/07-commands.md (export + import sections)
  - Enables flexible team collaboration with machine-specific workspace preferences
- ✓ Workspace selection defaults to session's previous workspace on reopen (#320)
  - Fixed workspace mismatch prompt to show session's previous workspace as option 1 (DEFAULT)
  - Detected workspace (from current directory) is now option 2 instead of option 1
  - Pressing Enter accepts the session's previous workspace (maintains session consistency)
  - Respects workspace selection priority: flag > session > last_used > prompt
  - Updated _handle_workspace_mismatch() in open_command.py
  - Updated docstring to reflect new default selection behavior
  - Comprehensive test coverage (3 new tests + updated existing tests in test_workspace_mismatch.py)
  - All 3523 tests pass
  - Documentation updated in docs/reference/commands.md
  - Ensures session persistence and consistent workspace selection across reopens
- ✓ Pre-flight JIRA field validation before API calls
  - Created centralized validation module (devflow/jira/validation.py)
  - JiraFieldValidator class validates fields against config.jira.field_mappings
  - Validates field availability (available_for - is field allowed for this issue type?)
  - Validates allowed values (allowed_values - is the value valid?)
  - Validates required fields (required_for - are all required fields present?)
  - Shared validation function: validate_jira_fields_before_operation()
  - Update-specific helper: validate_update_payload()
  - Integration: 4-5 lines to add validation to any command
  - Defensive against Mock objects (all existing 2092 tests pass)
  - Clear error messages pointing to config.jira location
  - Catches errors BEFORE API call with actionable troubleshooting steps
  - Example error: "Field 'workstream' is not available for issue type 'Bug'. Available for: Story, Task. Check config.jira.field_mappings['workstream']['available_for']"
  - Comprehensive test coverage (17 new tests in tests/test_jira_validation.py)
  - All 2109 tests pass (2092 existing + 17 new)
- ✓ Optional field defaults skipped (only required field defaults auto-applied)
  - Modified jira_create_commands.py to check required_for before applying defaults
  - Custom field defaults: skip if issue_type not in required_for list
  - System field defaults: skip if issue_type not in required_for list
  - Prevents optional fields (like labels) from being auto-added to every command
  - Only required fields get automatic defaults from team.json/organization.json
  - Reduces noise and confusion when creating JIRA tickets
  - Existing tests pass without modification
- ✓ Session prompt filtering (daf jira new only shows required field defaults)
  - Fixed jira_new_command.py to filter custom_field_defaults and system_field_defaults
  - Session prompt now only shows required fields in "configured defaults" message
  - Example command in prompt only includes required field parameters
  - Prevents confusion where optional fields appear in session instructions
  - Matches behavior of actual JIRA create command (only applies required defaults)
  - All 36 tests pass in test_jira_new_command.py
- ✓ Array field format documentation (comma-separated values)
  - Updated devflow/cli_skills/daf-cli/SKILL.md with clear examples
  - Added "Array Field Format (CRITICAL)" section showing correct/wrong syntax
  - Example: --labels production,p1,urgent (✅) vs --labels production --labels p1 (❌)
  - Updated organization and team skills with array field format guidance
  - Prevents common mistake of using multiple flags for array fields
  - Emphasizes that only REQUIRED fields should be in system_field_defaults
  - Skills update workflow documented in AGENTS.md with source of truth reminder
- ✓ Preset-based init wizard for simplified onboarding
  - Replaced complex 20+ prompt wizard with simple preset selection (GitHub, GitLab, JIRA, Local, Full)
  - Auto-detects issue tracker from git remotes and environment variables
  - GitHub preset: ≤3 questions (workspace + optional labels/auto-close)
  - GitLab preset: ≤3 questions (workspace + optional labels/auto-close)
  - JIRA preset: ≤5 questions (URL + project + workspace + visibility)
  - Local preset: 1 question (workspace path only)
  - Auto-suggests workspace path from current directory
  - Shows post-init guidance with preset-specific next steps
  - Full wizard still available for advanced users (option 5)
  - All 23 init tests pass (4 new preset tests + 19 updated existing tests)
  - Reduces init time from 5-10 minutes to 1-2 minutes
  - Addresses adoption blocker: "daf init is too complex for new users"
- ✓ daf sync automatically converts ticket_creation sessions to development type (itdove/devaiflow#343)
  - Fixes "Session already exists" error when syncing after creating tickets
  - Automatically converts ticket_creation sessions when names match
  - Skips investigation sessions with clear warning message
  - Prevents session name collisions during sync
  - Comprehensive test coverage (2 new tests)
  - All 3631 tests pass
- ✓ Issue key support for daf investigate command (itdove/devaiflow#363)
  - Added optional issue_key positional argument to daf investigate command
  - Supports JIRA (PROJ-12345), GitHub (#123, owner/repo#123), and GitLab issue keys
  - Automatically fetches issue details and uses summary as investigation goal
  - Auto-generates session name from issue key (e.g., investigate-PROJ-12345)
  - --goal flag still works and overrides issue summary when both provided
  - Investigation prompt includes issue details (summary, description, link)
  - Comprehensive error handling (issue not found, auth errors, API failures)
  - Examples: daf investigate PROJ-12345, daf investigate owner/repo#123, daf investigate #123
  - Comprehensive test coverage (7 new tests)
  - All 22 investigate tests pass
- ✓ Paginated session listings sorted newest first (itdove/devaiflow#603)
   - Uses Session.last_active as the canonical ordering and terminal Last Activity timestamp
   - Applies filters before deterministic newest-first sorting and pagination
   - Uses ascending session name as the equal-timestamp tie-breaker
   - Aligns terminal, JSON, --page, --limit, and --all output ordering
   - Adds complete JSON pagination metadata, including empty results
   - Regression coverage for ordering, filtering, pagination, ties, and activity display
   - All 151 focused session-listing and session-management tests pass
 - ✓ Optimized NiceGUI dashboard session loading
    - Reads the session index once per dashboard refresh cycle
    - Reuses a snapshot for status cards, filter options, search, and pagination
    - Serializes only the visible 25-row page for the session table
    - Preserves canonical newest-first ordering from SessionIndex.list_sessions()
    - Focused web dashboard suite passes (123 tests)
- ✓ Preserved resumable session clones (itdove/devaiflow#605)
   - Keeps temporary clones available while sessions are paused and resumable
   - Reuses the recorded clone path across reopen and restart
   - Restores missing clones at the recorded path for OpenCode and other agents
   - Limits clone cleanup to explicit `daf complete` or `daf delete`
   - Added regression coverage for clone recovery, conversation preservation, and OpenCode `cwd`
- ✓ Scoped OpenCode session capture to the requested project directory (itdove/devaiflow#614)
   - Filters OpenCode's global session list by canonical `directory` metadata
   - Resolves symlinked project paths and ignores records without usable ownership metadata
   - Keeps same-project ambiguity fail-closed while excluding sessions from other repositories
   - Added regression coverage for global lists, cross-project concurrency, and reopen/resume
   - Focused lifecycle tests and the isolated integration suite pass
- ✓ Transactional configuration persistence and centralized backups (itdove/devaiflow#622)
   - Uses atomic, fsynced writes, rollback, locking, and crash-journal recovery for legacy and split configuration
   - Shares collision-resistant seven-day configuration backups across CLI, TUI, web, import, initialization, migration, and hierarchy sync paths
   - Added regression coverage and documentation for retention, recovery, and safe configuration saves
- ✓ Name OpenCode conversations after their DevAIFlow session (itdove/devaiflow#626)
   - Creates new interactive OpenCode sessions with a title derived from the DAF session name and repository
   - Adds an ordinal to replacement conversations and preserves existing OpenCode session IDs on resume
   - Uses version-compatible v1/v2 session APIs and `opencode run --title` for headless launches
   - Added regression coverage for title propagation, repository/replacement uniqueness, and launch compatibility

- ✓ Correct default source selection for initial branch creation (itdove/devaiflow#638)
   - Resolves the actual source remote HEAD and selects it on Enter, including remote-only and slash-named branches
   - Preserves remote identity across discovery, selection, fetch, and branch creation
   - Cancels unavailable menu defaults instead of selecting an unrelated first branch
   - Covers fork remotes, explicit/custom sources, local-only fallbacks, and automatic modes

- ✓ Protect running agents' temporary clones during completion (itdove/devaiflow#643)
   - Rejects completion before status or time-tracking changes when a clone is in use
   - Uses directory-scoped process checks and cross-process launch/resume/removal locks, independent of native session-ID capture
   - Rechecks the entire removal root before cleanup and explicitly defers cleanup on a late-starting agent
   - Preserves configured post-exit cleanup, clone retention, and independent resumable clones

- ✓ Bounded clone-cache retention and exact-path recovery (itdove/devaiflow#640)
   - Shares validated 30-day idle and 10-GiB size defaults across clone allocation and recovery, with independent disable settings
   - Uses managed ownership records, live process leases, lifecycle locks, current remote verification, and local-only Git protection before deterministic LRU eviction
   - Preserves clones on completion by default while respecting existing explicit cleanup settings and deletion behavior
   - Restores recorded origins/branches at the same absolute path without replacing native conversation identity or silently switching repositories on failure
   - Documents legacy/unified/XDG/custom roots, protected-data budget warnings, and incomplete recovery retries

- ✓ Safe OpenCode v2 clone workspace lifecycle and post-exit completion (itdove/devaiflow#646)
   - Uses supported private-server launch/resume and v2 session-ID polling rather than retaining clone-local resources in the shared service
   - Preflights prompted and automatic completion, reports holder/parent details in text and JSON, and handles expected completion refusals without opaque secondary errors
   - Preserves ambiguous/shared holders, native identity, clone locks, full-root checks, and configured cleanup; never exempts processes by name or stops shared services

- ✓ Bounded OpenCode capture and launch-proven native identity (itdove/devaiflow#648)
   - Retains created IDs and persists them before `daf open` starts the child, avoiding post-exit rediscovery of known IDs
   - Shares a bounded fallback query deadline across polling, version detection, and subprocess execution, with content-free failure diagnostics
   - Refuses unresolved pending/missing-ID reopen instead of silently replacing conversations; preserves project scoping, ambiguity, and clone guards

- ✓ Retry cancelled first OpenCode setup without weakening identity guards (itdove/devaiflow#650)
   - Persists explicit never-launched provenance through setup refusal/cancellation and consumes it before native creation or launch
   - Preserves repository/workspace choices, user work, and existing native identities/history across ordinary retries
   - Supports explicit archived start-over for legacy pending records without a saved branch; unknown/attempted identities remain fail-closed
   - Adds persisted retry, equivalent-refusal, launch-boundary, and metadata-preservation regression coverage

- ✓ Safe creation-session conversion and deletion (itdove/devaiflow#654)
   - Defers live ticket-creation conversions across all four sync paths
   - Guards active and archived clone roots through transition persistence
   - Distinguishes open contention from recovery failure without weakening native-ID guards
   - Reports safe single/group/batch deletion refusals and accurate partial outcomes
   - Adds cross-process owner-exit, retry, branch-setup, and history-preservation coverage

- ✓ Issue-aware cleanup for completed worktrees (itdove/devaiflow#675)
   - Requires explicit issue-closure approval and a fresh tracker-confirmed closed status before completion cleanup
   - Adds `daf worktree clean <issue-key>` to retry cleanup without repeating commits, pushes, or issue transitions
   - Reports tracked, untracked, and ignored worktree data and requires separate confirmation before deleting it
   - Revalidates session/worktree/source identity and active process use before removal

- ✓ Kilo interactive native session capture budget (itdove/devaiflow#693)
   - Gives Kilo version detection and session-list startup its own bounded 10-second budget
   - Preserves exact project-scoped ID capture, post-exit DAF title updates, and fail-closed timeout/ambiguity handling
   - Adds slow-query, timeout, title, project-scope, and reopen-budget regression coverage

- ✓ Kilo interactive title recovery (itdove/devaiflow#692)
   - Retries project-scoped post-capture title synchronization once after a transient API failure
   - Preserves exact DAF session names after title pre-creation failures without guessing when native identity is unavailable
   - Adds recovery, retry, scoping, resume, and no-ID regression coverage

- ✓ Immediate model provider persistence in `daf config edit` (itdove/devaiflow#688)
   - Saves newly added model provider profiles as soon as the add flow completes
   - Saves default profile selections immediately while preserving enforcement restrictions
   - Keeps failed immediate saves dirty and retryable through `Ctrl+S`
   - Adds focused regression coverage and documents the save behavior

- ✓ Explicit Git operations in development sessions (itdove/devaiflow#695)
   - Permits explicitly requested staging, commits, fetch/sync, and pushes on the active feature branch
   - Keeps DAF lifecycle and metadata commands outside active agent sessions
   - Documents that manual Git operations do not complete sessions or update status/time tracking
   - Verifies completion skips redundant commit/push work for pre-committed and pre-pushed changes

 - ✓ Bounded OpenCode lookup and verified reopen recovery (itdove/devaiflow#699)
   - Gives fallback capture and reopen verification a bounded 10-second budget for slow successful queries
   - Preserves saved identity and metadata on timeout or failed/ambiguous verification; never launches a replacement
   - Shows recovery steps tied to the recorded project/worktree path and verified native ID
    - Adds slow-reopen, timeout, and metadata-preservation regression coverage

 - ✓ Interactive GitHub/GitLab completion status selection (itdove/devaiflow#707)
    - Offers numbered native-state, configured-label, and explicit skip choices during interactive completion
    - Presents native GitHub Issue Status options discovered from the repository API
    - Preserves non-status labels and keeps automatic, non-interactive, and no-update workflows compatible
    - Adds GitHub/GitLab selection, skip, label-preservation, and project-status regression coverage

- Completed issue #716: PR/MR fallback classification excludes reference identifiers and paths, uses explicit category aliases, preserves intentional checkmarks, and reports unresolved/conflicting assessments. Completed checkbox-only AI sections are accepted; deterministic replacement is not reported as AI success.
- Completed issue #724: GitHub session starts prefer configurable native Issue Statuses, reopen closed issues first, and retain optional compatibility status-label fallbacks without overwriting unrelated labels.

## Release Management

### Overview

The DevAIFlow follows a structured release management process to ensure stable releases while enabling continuous development. The project uses semantic versioning and git flow branching strategy.

### Version Numbering

We follow [Semantic Versioning](https://semver.org/):
- **MAJOR.MINOR.PATCH** (e.g., 1.0.0, 1.1.0, 1.1.1)
- **Development**: X.Y.Z-dev (on main branch)

### Branch Strategy

- **main**: Active development (version X.Y.0-dev)
- **release/X.Y**: Stable release branches (e.g., release/1.0, release/1.1)
- **hotfix/X.Y.Z**: Critical fixes for released versions
- **Tags**: vX.Y.Z for each release

### Quick Reference

```bash
# Check version
daf --version

# Release workflow (see RELEASING.md for details)
git checkout -b release/1.0 main    # Create release branch
# Update versions, CHANGELOG.md, run tests
git tag -a v1.0.0 -m "Release 1.0.0"
git push origin v1.0.0

# Hotfix workflow (see RELEASING.md for details)
git checkout -b hotfix/1.0.1 v1.0.0
# Fix bug, update version, update CHANGELOG.md
git tag -a v1.0.1 -m "Hotfix 1.0.1"
```

### Documentation

- **RELEASING.md**: Complete step-by-step release and hotfix procedures
- **CHANGELOG.md**: All notable changes, following [Keep a Changelog](https://keepachangelog.com/) format
- Version stored in `devflow/__init__.py` as `__version__` variable

See [RELEASING.md](RELEASING.md) for detailed instructions.

### Update Notifications

The tool automatically checks for new versions from PyPI:
- **Automatic checks**: Runs once per 24 hours (cached)
- **Non-intrusive**: Shows a notification banner if newer version available
- **Development mode**: Skipped for editable/development installations
- **No slowdown**: Uses cached results, network call only when cache is stale
- **Privacy-first**: No telemetry or usage tracking

When a new version is available, you'll see:
```
╭─ Update Available ──────────────────────────────────────────╮
│  A new version of daf is available: 1.1.0 (current: 1.0.0)  │
│  Run pip install --upgrade devaiflow                        │
╰─────────────────────────────────────────────────────────────╯
```

**For developers**: If you're running daf in development mode (editable install), update checks are automatically disabled. This ensures developers always follow the main branch without notification spam.

## Future Enhancements

- PR integration (auto-populate PR descriptions from session summaries)
- Multi-session support (parallel sessions for same ticket)
- Auto-pause on inactivity (detect when Claude Code is idle)
- Session archiving and cleanup
- Export to various formats (PDF, HTML)


When DAF_SESSION_NAME environment variable is set, immediately follow the daf-workflow skill instructions.

<!-- openwolf:begin -->
# OpenWolf

This project uses OpenWolf for context management. Read and follow .wolf/OPENWOLF.md at session start. Check .wolf/cerebrum.md before generating code. Grep .wolf/anatomy.md for a file's path before reading it (never read the whole index).
<!-- openwolf:end -->
