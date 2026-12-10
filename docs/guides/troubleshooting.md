# Troubleshooting Guide

Common issues and their solutions.

## Dependency Issues

### Missing Required Tool - git command not found

**Problem:** Error message: "git command not found. Required for: create branch"

**Cause:** Git is not installed or not in PATH.

**Solution:**
1. **Check if git is installed:**
   ```bash
   daf init --check
   ```

2. **Install git:**
   - macOS: `brew install git` or download from https://git-scm.com/downloads
   - Linux: `sudo apt install git` (Ubuntu/Debian) or `sudo yum install git` (RHEL/CentOS)
   - Windows: Download from https://git-scm.com/downloads

3. **Verify installation:**
   ```bash
   git --version
   daf init --check
   ```

### Missing Required Tool - claude command not found

**Problem:** Error message: "claude command not found. Required for: launch Claude Code session"

**Cause:** Claude Code CLI is not installed or not in PATH.

**Solution:**
1. **Install Claude Code CLI:**
   - Follow instructions at: https://docs.claude.com/en/docs/claude-code/installation

2. **Verify installation:**
   ```bash
   claude --version
   daf init --check
   ```

### Missing Optional Tool - gh/glab not found

**Problem:** When running `daf complete`, error: "gh command not found. Required for: create GitHub pull request"

**Cause:** GitHub CLI (gh) or GitLab CLI (glab) not installed.

**Solution:**

**For GitHub (gh):**
1. **Install gh CLI:**
   - macOS: `brew install gh`
   - Linux: Follow instructions at https://cli.github.com/
   - Windows: `winget install GitHub.cli`

2. **Authenticate:**
   ```bash
   gh auth login
   ```

3. **Verify:**
   ```bash
   gh --version
   daf init --check
   ```

**For GitLab (glab):**
1. **Install glab CLI:**
   - macOS: `brew install glab`
   - Other platforms: https://gitlab.com/gitlab-org/cli

2. **Authenticate:**
   ```bash
   glab auth login --hostname gitlab.example.com
   ```

3. **Verify:**
   ```bash
   glab --version
   daf init --check
   ```

**Note:** These are optional - you can manually create PRs/MRs if these tools aren't installed.

### Dependency Check Before Operations

**Best Practice:**

After installing the daf tool, run:
```bash
daf init --check
```

This verifies all dependencies are correctly installed and shows which optional features are available.

**In CI/CD pipelines:**
```bash
# Check dependencies and fail if required tools missing
daf init --check || exit 1

# Or check with JSON output for parsing
daf init --check --json | jq '.data.all_required_available'
```

## Claude Code Permission Issues

### Context Files Cannot Be Read - Permission Denied

**Problem:** When running `daf open`, Claude Code shows "Permission denied" errors when trying to read files from `$DEVAIFLOW_HOME/` or `$DEVAIFLOW_HOME/`

**Example Error:**
```
Error: Cannot read file: $DEVAIFLOW_HOME/ORGANIZATION.md
Permission denied
```

**Cause:** Claude Code settings don't allow reading from these directories. By default, Claude Code may block access to dotfiles (directories starting with `.`).

**Solution:**

1. **Add file access permissions to Claude Code settings:**

   Create or edit `~/.claude/settings.json` (using default `~/.daf-sessions` location):
   ```bash
   mkdir -p ~/.claude
   cat > ~/.claude/settings.json << 'EOF'
{
  "permissions": {
    "allow": [
      "Read(~/.daf-sessions/ENTERPRISE.md)",
      "Read(~/.daf-sessions/ORGANIZATION.md)",
      "Read(~/.daf-sessions/TEAM.md)",
      "Read(~/.daf-sessions/USER.md)"
    ]
  }
}
EOF
   ```

   **Note:** If you set a custom `DEVAIFLOW_HOME` environment variable, replace `~/.daf-sessions` with your custom path.

2. **Verify the configuration:**
   ```bash
   cat ~/.claude/settings.json
   ```

   Should show (with default location):
   ```json
   {
     "permissions": {
       "allow": [
         "Read(~/.daf-sessions/ENTERPRISE.md)",
         "Read(~/.daf-sessions/ORGANIZATION.md)",
         "Read(~/.daf-sessions/TEAM.md)",
         "Read(~/.daf-sessions/USER.md)"
       ]
     }
   }
   ```

3. **Restart Claude Code completely:**
   - Exit Claude Code (not just close the window)
   - Reopen with `daf open`

4. **Test the fix:**
   ```bash
   # Create a test file
   echo "# Test Content" > $DEVAIFLOW_HOME/ORGANIZATION.md

   # Open a session
   daf open PROJ-12345

   # Verify Claude can read the file (check initial prompt)
   ```

**Why Global Settings File?**

The allow list **must** be in the global `~/.claude/settings.json` file, NOT in project-local `.claude/settings.local.json`:

- **Reason:** Project-local settings files are git-ignored and won't work for `daf jira new` sessions or when switching repositories
- **Solution:** Always configure file access in the global `~/.claude/settings.json` file

**Do NOT use** `.claude/settings.local.json` in project directories for this configuration.

**For detailed configuration instructions**, see [Installation Guide - Configuring Claude Code Permissions](../getting-started/installation.md#configuring-claude-code-permissions).

### Settings File Invalid JSON

**Problem:** Claude Code doesn't recognize the settings file or shows JSON errors

**Cause:** Syntax error in the JSON file (missing comma, trailing comma, unquoted keys, etc.)

**Solution:**

1. **Validate the JSON:**
   ```bash
   python -m json.tool ~/.claude/settings.json
   ```

2. **Common mistakes:**
   - Missing comma between array items
   - Trailing comma after last item (not allowed in JSON)
   - Single quotes instead of double quotes
   - Unquoted keys

3. **Fix or recreate the file:**
   ```bash
   # Backup existing file
   mv ~/.claude/settings.json ~/.claude/settings.json.backup

   # Create new file with correct syntax (using default ~/.daf-sessions location)
   cat > ~/.claude/settings.json << 'EOF'
{
  "permissions": {
    "allow": [
      "Read(~/.daf-sessions/ENTERPRISE.md)",
      "Read(~/.daf-sessions/ORGANIZATION.md)",
      "Read(~/.daf-sessions/TEAM.md)",
      "Read(~/.daf-sessions/USER.md)"
    ]
  }
}
EOF
   ```

   **Note:** If you set a custom `DEVAIFLOW_HOME` environment variable, replace `~/.daf-sessions` with your custom path.

### Settings Changes Not Taking Effect

**Problem:** Added paths to `settings.json` but Claude Code still can't read context files

**Cause:** Claude Code caches settings and needs to be restarted

**Solution:**

1. **Fully exit Claude Code:**
   - Don't just close the window
   - Ensure the process is completely terminated

2. **Reopen the session:**
   ```bash
   daf open PROJ-12345
   ```

3. **Verify in Claude Code:**
   - Ask Claude to read a file: "Can you read $DEVAIFLOW_HOME/ORGANIZATION.md?"
   - If it can read it, the settings are working

**Still not working?**

1. **Check file exists:**
   ```bash
   ls -la $DEVAIFLOW_HOME/ORGANIZATION.md
   ```

2. **Check file permissions:**
   ```bash
   chmod 644 $DEVAIFLOW_HOME/ORGANIZATION.md
   ```

3. **Verify settings file syntax:**
   ```bash
   python -m json.tool ~/.claude/settings.json
   ```

## Session Issues

### Error: Cannot create session - another session is already active

**Problem:** You're trying to create a second session in the same repository within the same workspace.

**Example Error:**
```
Error: Cannot create session - another session is already active in this project

Active session: feature-work
Workspace: primary
Branch: feature/PROJ-123

Why this restriction exists:
  • Prevents branch switching conflicts
  • Avoids losing uncommitted work
  • Prevents git state corruption
  • Reduces confusion about which session is active
  • Avoids time tracking conflicts
```

**Cause:** DevAIFlow prevents concurrent sessions in the same repository to avoid:
- Branch switching conflicts
- Uncommitted work being lost
- Git state corruption
- User confusion about which session is active

**Solutions:**

**Option 1: Use a different workspace (recommended)**
```bash
daf workspace add experiments ~/experiments
daf new PROJ-456 -w experiments --path ~/experiments/myproject
```

**Option 2: Complete the active session first**
```bash
daf list --active  # See which session is active
daf complete session-name
daf new PROJ-456 --path /path/to/repo
```

**Option 3: Resume the existing session**
```bash
daf open session-name
```

See [Concurrent Sessions FAQ](session-management.md#concurrent-sessions-faq) for more details.

### Session Won't Open - "No conversation found"

**Problem:** Running `daf open` shows "No conversation found with session ID: ..."

**Cause:** Session has a `ai_agent_session_id` but the conversation file doesn't exist (orphaned session).

**Solutions:**

1. **Automatic fix (recommended):**
   ```bash
   daf open PROJ-12345
   ```
   The tool will detect the missing file and generate a new UUID automatically.

2. **Manual cleanup:**
   ```bash
   # Preview orphaned sessions
   daf maintenance cleanup-sessions --dry-run

   # Clean them
   daf maintenance cleanup-sessions

   # Then open
   daf open PROJ-12345
   ```

### Session Already Has a Working Directory

**Problem:** `daf open` prompts for working directory even though session already has one.

**Cause:** Session created via `daf sync` without project path.

**Solution:**
Just select the appropriate working directory when prompted. It will be saved for future use.

### Multiple Conversations When Opening

**Problem:** `daf open PROJ-12345` shows multiple conversations to choose from.

**Cause:** You created multiple conversations in the same session (e.g., working across multiple repos).

**Solution:**
This is expected behavior. Select the conversation you want to work on.

### Session Not Found

**Problem:** `daf open my-session` says "Session 'my-session' not found"

**Solutions:**

1. **List all sessions:**
   ```bash
   daf list --all
   ```

2. **Search for it:**
   ```bash
   daf search "session"
   ```

3. **Check if it's under a JIRA key:**
   ```bash
   daf list | grep -i PROJ
   ```

## JIRA Integration Issues

### JIRA CLI Not Found

**Problem:** `jira: command not found`

**Solutions:**

1. **Install JIRA CLI:**
   ```bash
   # macOS
   brew install ankitpokhrel/jira-cli/jira-cli

   # Linux
   wget https://github.com/ankitpokhrel/jira-cli/releases/latest/download/jira_linux_amd64.tar.gz
   tar -xzf jira_linux_amd64.tar.gz
   sudo mv jira /usr/local/bin/
   ```

2. **Verify installation:**
   ```bash
   which jira
   jira --version
   ```

### JIRA Authentication Failed

**Problem:** `401 Unauthorized` or `Authentication failed`

**Solutions:**

1. **Check token is set:**
   ```bash
   echo $JIRA_API_TOKEN
   ```

2. **Re-initialize JIRA CLI:**
   ```bash
   jira init
   ```

3. **For self-hosted JIRA, use Personal Access Token (not API token)**

4. **Regenerate token:**
   - Go to JIRA → Profile → Security/API Tokens
   - Create new token
   - Update environment variable
   - Reload shell: `source ~/.zshrc`

### JIRA Personal Access Token Expired

**Problem:** JIRA commands suddenly fail with token expiration message even though they were working before

**Example Error:**
```
✗ Authentication failed for issue tracker ticket AAP-12345

Your JIRA API token has expired. To fix this:
1. Generate a new API token at https://jira.example.com/secure/ViewProfile.jspa
2. Update your JIRA_API_TOKEN environment variable with the new token
3. Reload your shell (e.g., 'source ~/.zshrc' or restart your terminal)
```

**Cause:** JIRA Personal Access Tokens (PAT) have an expiration date. Once expired, all JIRA API calls will fail with 401 errors. DevAIFlow now detects token expiration and provides specific guidance.

**How to Diagnose:**

1. **Check if token recently stopped working:**
   - Was working yesterday/last week
   - Suddenly all JIRA commands fail
   - Error message is "Authentication failed"

2. **Check token expiration in JIRA:**
   - Go to JIRA → Profile (top right) → Personal Access Tokens
   - Look for your token in the list
   - Check "Expiry date" and "Last authenticated" columns
   - If status shows "Expired", this is the issue

**Solutions:**

1. **Create a new Personal Access Token:**
   ```
   1. Go to JIRA → Profile → Personal Access Tokens
   2. Click "Create token"
   3. Set a name (e.g., "Laptop - 2026")
   4. Choose expiration date (default is 90 days)
   5. Click "Create"
   6. Copy the token immediately (won't be shown again)
   ```

2. **Update your environment variable:**
   ```bash
   # Update the token in your shell
   export JIRA_API_TOKEN="your_new_token_here"

   # Add to your shell profile to persist across sessions
   echo 'export JIRA_API_TOKEN="your_new_token_here"' >> ~/.zshrc

   # Reload your shell
   source ~/.zshrc
   ```

3. **Verify the fix:**
   ```bash
   # Test JIRA authentication
   daf jira view AAP-12345

   # Should now work successfully
   ```

**Prevention:**

- **Set calendar reminders** before token expiration
- **Use longer expiration periods** (90 days, 180 days, or 1 year depending on your organization's policy)
- **Keep track of expiration dates** in a password manager

**Note:** After updating `JIRA_API_TOKEN`, you may need to restart any open terminals or IDE sessions to pick up the new environment variable.

### JIRA Ticket Not Found

**Problem:** `JIRA ticket PROJ-12345 not found`

**Solutions:**

1. **Verify ticket exists:**
   ```bash
   jira issue view PROJ-12345
   ```

2. **Check you have access to the ticket**

3. **Verify JIRA URL in config:**
   ```bash
   cat $DEVAIFLOW_HOME/config.json | grep url
   ```

### JIRA Status Transition Failed

**Problem:** Status doesn't change when opening/completing sessions

**Solutions:**

1. **Check transition configuration:**
   ```bash
   cat $DEVAIFLOW_HOME/config.json
   ```

2. **Verify transition is valid for your workflow:**
   ```bash
   jira issue view PROJ-12345
   ```
   Check current status and available transitions.

3. **Check `on_fail` setting:**
   - `warn` - Shows warning but continues
   - `block` - Stops if transition fails

### JIRA Transition Failed Due to Missing Required Field

**Problem:** `daf open PROJ-12345` fails with error about missing required field (commonly `acceptance_criteria`)

**Example Error:**
```
Error: Failed to transition PROJ-12345 to 'In Progress'
Field 'acceptance_criteria' is required
```

**Cause:**
- JIRA ticket was created without a required field (often due to JIRA configuration issues)
- When `daf open` tries to transition from "New" to "In Progress", JIRA validates required fields
- This is a JIRA configuration bug where tickets can be created without required fields, but cannot be transitioned without them

**Solutions:**

1. **Add the missing field to JIRA ticket first (recommended):**
   ```bash
   # Update the JIRA ticket with the missing field
   daf jira update PROJ-12345 --acceptance-criteria "- Add acceptance criteria here\n- Another criterion"

   # Then open the session
   daf open PROJ-12345
   ```

2. **Alternative: Delete session and re-open after fixing JIRA:**
   ```bash
   # Delete the local session (keeps JIRA ticket intact)
   daf delete PROJ-12345

   # Fix the JIRA ticket manually or via daf jira update
   daf jira update PROJ-12345 --acceptance-criteria "- Criterion 1\n- Criterion 2"

   # Re-open session (will now transition successfully)
   daf open PROJ-12345
   ```

3. **For multiple tickets with missing acceptance criteria:**
   ```bash
   # View the ticket to see what's missing
   daf jira view PROJ-12345

   # Add acceptance criteria
   daf jira update PROJ-12345 --acceptance-criteria "- User can complete action\n- System validates input"

   # Now open will work
   daf open PROJ-12345
   ```

**Prevention:**
- When creating JIRA tickets with `daf jira create story`, always include `--acceptance-criteria`:
  ```bash
  daf jira create story \
    --summary "Feature description" \
    --parent PROJ-1234 \
    --acceptance-criteria "- Criterion 1\n- Criterion 2\n- Criterion 3"
  ```

**Note:** This is a known JIRA configuration issue where tickets can be created without required fields but cannot be transitioned without them. There is no fix on the daf tool side - the field must be added to the JIRA ticket before transition.

### JIRA Field ID Mismatch - "Git Pull Request field not found"

**Problem:** Error message: "Git Pull Request field not found" or similar errors when trying to update PR links in JIRA.

**Cause:** JIRA custom field IDs (e.g., `customfield_XXXXX`) are instance-specific and vary between JIRA installations. The field ID in your configuration may not match your JIRA instance.

**Example:**
- Red Hat JIRA uses `customfield_10875` for "Git Pull Request"
- Another JIRA instance might use `customfield_12310220`
- Your JIRA instance likely uses a different ID

**Solution:**

1. **Refresh field mappings to auto-discover your instance's field IDs:**
   ```bash
   daf config refresh-jira-fields
   ```

2. **Verify the discovered field ID in your config:**
   ```bash
   # Check the field_mappings in your config
   cat ~/.daf-sessions/backends/jira.json | grep -A 3 "git_pull_request"
   ```
   
   You should see something like:
   ```json
   "git_pull_request": {
     "id": "customfield_XXXXX",  # Your instance-specific ID
     "name": "Git Pull Request"
   }
   ```

3. **If field discovery doesn't find the field, verify it exists in JIRA:**
   - Go to your JIRA instance
   - Open any issue
   - Click "..." → "Edit"
   - Check if "Git Pull Request" field appears in the edit dialog

4. **Manual field ID lookup (if needed):**
   ```bash
   # Use JIRA API to find the field ID
   curl -H "Authorization: Bearer $JIRA_API_TOKEN" \
        https://your-jira.atlassian.net/rest/api/2/field | \
        jq '.[] | select(.name=="Git Pull Request")'
   ```

**Prevention:**
- Always use normalized field names (e.g., `git_pull_request`) in your code, not hardcoded field IDs
- Let DevAIFlow's field discovery handle the ID mapping
- Never copy field IDs from documentation examples - they are instance-specific

### JIRA Custom Field Errors

**Problem:** JIRA commands fail with "Unknown field" or "Field not found" errors

**Causes:**
- JIRA custom field IDs changed (rare but possible after instance upgrade)
- Field mappings not cached yet
- Cached field mappings are outdated

**Solutions:**

1. **Refresh field mappings:**
   ```bash
   daf init --refresh
   ```
   This refreshes JIRA custom field mappings without changing any of your configuration.

2. **Or use the specific refresh command:**
   ```bash
   daf config refresh-jira-fields
   ```

3. **Verify JIRA_API_TOKEN is set:**
   ```bash
   echo $JIRA_API_TOKEN
   ```

4. **Check field mappings in config:**
   ```bash
   cat $DEVAIFLOW_HOME/config.json | grep -A 10 field_mappings
   ```

**What gets refreshed:**
- JIRA custom field mappings (field IDs and allowed values)
- Field cache timestamp

**What is preserved:**
- All user configuration (JIRA URL, custom field defaults, workspace path, etc.)
- All session data (sessions, notes, templates)

### JIRA API Debug Logging

**Problem:** JIRA commands fail with cryptic errors and you need to see exactly what's being sent to the API

**Example Errors:**
- "Field validation failed" without details
- "Custom field not available for this issue type"
- "Unknown field error"
- Silent JIRA API failures

**Solution: Enable Debug Logging**

1. **Set the debug environment variable:**
   ```bash
   export DEVAIFLOW_DEBUG=1
   ```

2. **Run your JIRA command:**
   ```bash
   daf jira create bug --summary "Test" --parent PROJ-123
   ```

3. **You'll see detailed API request/response:**
   ```
   JIRA API Request:
   POST https://jira.example.com/rest/api/2/issue
   Payload:
   {
     "fields": {
       "project": {"key": "PROJ"},
       "summary": "Test",
       "issuetype": {"name": "Bug"},
       "customfield_12345": "Platform"
     }
   }

   JIRA API Response:
   Status: 400
   {
     "errorMessages": [],
     "errors": {
       "customfield_12345": "Field is not available for Bug issues"
     }
   }
   ```

4. **Disable debug logging when done:**
   ```bash
   unset DEVAIFLOW_DEBUG
   ```

**What the debug output shows:**
- Full HTTP method and URL
- Complete request payload (all fields being sent)
- JIRA server response
- HTTP status codes
- Field validation errors from JIRA

**Use Cases:**
- Troubleshooting custom field validation errors
- Understanding why JIRA rejects ticket creation
- Debugging field mapping issues
- Verifying what values are being sent to JIRA
- Testing JIRA API integration

**Note:** Debug output is automatically disabled when using `--json` flag to prevent breaking JSON output format.

## GitHub/GitLab Integration Issues

### GitHub Authentication - Fine-Grained Token Required

**Problem:** Error message when accessing repository: "forbids access via a personal access token (classic)"

**Example Error:**
```
✗ GitHub authentication failed for ansible-automation-platform/repo
Reason: Repository requires fine-grained token

Solution: This repository requires a fine-grained personal access token.

1. Create a fine-grained token:
   https://github.com/settings/personal-access-tokens/new

2. Grant access to repository: ansible-automation-platform/repo

3. Authenticate with the new token:
   gh auth login
   or
   export GITHUB_TOKEN=github_pat_xxxxxxxxxxxx
```

**Cause:**
Some GitHub organizations (like `ansible-automation-platform`) have security policies that forbid classic personal access tokens. They require fine-grained tokens with explicit repository access.

**Solutions:**

1. **Create a fine-grained personal access token:**
   - Go to: https://github.com/settings/personal-access-tokens/new
   - Give it a descriptive name (e.g., "DevAIFlow CLI")
   - Set expiration (90 days recommended)
   - Under "Repository access", select "Only select repositories"
   - Choose the specific repository you need to access
   - Under "Permissions", grant:
     - **Repository permissions:**
       - Contents: Read and write (for reading issue data)
       - Issues: Read and write (for creating/updating issues)
       - Pull requests: Read and write (for creating PRs)
       - Metadata: Read-only (automatically included)
   - Click "Generate token"
   - **Copy the token immediately** (you won't be able to see it again)

2. **Authenticate with the new token:**
   ```bash
   # Option 1: Interactive authentication (recommended)
   gh auth login
   # Select "GitHub.com"
   # Select "Paste an authentication token"
   # Paste your fine-grained token

   # Option 2: Environment variable
   export GITHUB_TOKEN=github_pat_xxxxxxxxxxxx
   ```

3. **Verify authentication:**
   ```bash
   gh auth status
   ```
   This will verify that authentication is working and you have access to the repository.

**Note:** Fine-grained tokens are more secure than classic tokens because they:
- Have limited access to specific repositories
- Have explicit permission scopes
- Can be audited per-repository

### GitHub Authentication - Not Logged In

**Problem:** Error message: "Not logged in to GitHub"

**Solutions:**

1. **Authenticate with gh CLI:**
   ```bash
   gh auth login
   ```
   Follow the interactive prompts.

2. **Or use a personal access token:**
   ```bash
   export GITHUB_TOKEN=ghp_xxxxxxxxxxxx
   gh auth login --with-token < <(echo $GITHUB_TOKEN)
   ```

3. **Verify authentication:**
   ```bash
   gh auth status
   ```

### GitHub Authentication - Insufficient Permissions

**Problem:** Error message: "Authentication invalid or expired" or "Insufficient permissions"

**Solutions:**

1. **Refresh authentication with required scopes:**
   ```bash
   gh auth refresh -s repo -s workflow
   ```

2. **Or create a new token with 'repo' scope:**
   - Classic token: https://github.com/settings/tokens/new
   - Fine-grained token: https://github.com/settings/personal-access-tokens/new

3. **Re-authenticate:**
   ```bash
   gh auth login
   ```

### GitHub Authentication - Repository Not Found

**Problem:** Error message: "Repository not found or no access"

**Troubleshooting:**

1. **Verify repository name is correct:**
   ```bash
   # Format should be: owner/repo
   gh api repos/ansible-saas/devaiflow
   ```

2. **Check if you're authenticated to the correct GitHub account:**
   ```bash
   gh auth status
   ```

3. **For private repositories, ensure your token has 'repo' scope:**
   - Check current token scopes: `gh auth status`
   - Refresh with correct scopes: `gh auth refresh -s repo`

4. **Verify you have access to the repository:**
   - Go to https://github.com/owner/repo in your browser
   - Confirm you can view the repository
   - If you can't access it, request access from the repository owner

### GitLab Authentication Issues

**Problem:** glab authentication failures when accessing GitLab repositories

**Solutions:**

1. **For GitLab.com:**
   ```bash
   glab auth login
   ```

2. **For self-hosted GitLab (e.g., gitlab.cee.redhat.com):**
   ```bash
   # Full authentication with explicit parameters
   glab auth login --hostname gitlab.cee.redhat.com \
     --api-host gitlab.cee.redhat.com \
     --api-protocol https \
     --git-protocol git \
     -t $GITLAB_TOKEN
   ```

3. **Create GitLab personal access token:**
   - Go to GitLab Settings > Access Tokens
   - Create token with `api` scope
   - Save as `GITLAB_TOKEN` environment variable

4. **Verify authentication:**
   ```bash
   glab auth status
   ```

### Source Branch Picker Shows Manual Input

**Problem:** Branch creation asks for `Enter source branch` instead of displaying
the numbered branch menu, including in a GitLab repository.

The picker lists branches using `git ls-remote --heads <selected-remote>`, not
the GitLab/GitHub API. Successful `glab` or `gh` authentication does not prove
that Git's HTTPS credentials or SSH access work. This behavior is not specific
to GitLab.

The picker explains why manual entry is being used:

- **Discovery timed out after 10 seconds:** Check network/VPN access and whether
  the selected remote responds from this machine.
- **Git exited with a nonzero status:** Check that remote's configuration and
  Git transport authentication/access. The exit code alone does not establish
  whether authentication, connectivity, or repository configuration caused it.
- **Git could not start:** Check Git installation/PATH, repository existence,
  and executable/directory permissions.
- **Remote returned no branch heads:** The query succeeded, but advertised no
  branches; the remote may be empty. This is distinct from failed discovery.
- **No source remote configured:** Manual selection uses local branches.

The selected remote is named in discovery diagnostics. By default, selection
prefers `upstream`, then `origin`, then other configured remotes alphabetically;
an explicitly remote-qualified source preserves that remote. Do not assume
`origin` is the failing remote or silently switch to another remote's branches.
Manual entry and cancellation remain available; without a resolved default,
Enter cancels rather than selecting an arbitrary branch.

**Collect diagnostics on the affected computer**, from the same repository and
user account as the failing workflow:

```bash
daf --version
git --version
git remote
# Replace upstream with the actual remote named by the picker.
git ls-remote --heads upstream
```

Record the exact `daf` invocation, prompt output, selected remote, and command
outcome. Older installations may fall back silently, so the exact installed
version matters. Raw Git stdout/stderr, remote URLs, and exception details are
not displayed by the picker. Review diagnostic output locally and redact
credentials, private repository details, and sensitive stderr before sharing.
Do not treat a reported silent fallback as a confirmed authentication or
GitLab-only failure without this evidence.

### Temporary-Clone Branch Selection

The interactive temporary-clone picker used by `daf git new`, `daf jira new`,
and `daf investigate` marks the selected remote's actual default branch when it
can be resolved and is present in the listed branches. Pressing Enter selects
that marked branch even when it is not the first option. It does not guess
`main`/`master` or substitute the first listed branch. If no matching default
is available, choose a branch by number or name; cancelling leaves the existing
fallback checkout behavior in place. This only chooses the branch checked out
inside the analysis clone; it does not create a development branch. Mock and
JSON modes continue to skip the prompt.

### Checking Authentication Before Operations

**Best Practice:**

Use `gh auth status` or `glab auth status` to verify authentication before starting work:

```bash
# GitHub
gh auth status

# Check access to a specific repo
gh api repos/owner/repo --jq '.full_name'

# GitLab
glab auth status
```

**When to Use:**
- Before starting a new session with GitHub/GitLab issues
- After changing GitHub accounts
- When troubleshooting authentication errors
- In CI/CD pipelines to verify credentials

### Non-Interactive Environments (CI/CD)

**Problem:** Authentication prompts hang in CI/CD pipelines

**Environment Detection:**

DevAIFlow automatically detects non-interactive environments and provides appropriate error messages without attempting to prompt for input.

**Detected as non-interactive:**
- CI/CD environments (CI=1, GITHUB_ACTIONS, GITLAB_CI, JENKINS_HOME)
- Non-TTY environments (stdin not a terminal)
- When DAF_NO_PROMPT=1 is set

**Example Error Message (Non-Interactive):**
```
✗ GitHub authentication failed for owner/repo
Reason: Not logged in to GitHub

Solution: Run the following command to authenticate:
  gh auth login

Or set a personal access token:
  export GITHUB_TOKEN=ghp_xxxxxxxxxxxx

Note: Running in non-interactive mode (CI/automation detected)
```

**CI/CD Best Practices:**

1. **Set GITHUB_TOKEN as a secret:**
   ```yaml
   # GitHub Actions
   env:
     GITHUB_TOKEN: ${{ secrets.GH_TOKEN }}
   ```

2. **Or use gh CLI in CI:**
   ```bash
   # Authenticate using token from environment
   echo "$GITHUB_TOKEN" | gh auth login --with-token
   ```

3. **Disable interactive prompts explicitly:**
   ```bash
   export DAF_NO_PROMPT=1
    gh issue view 123 -R owner/repo
   ```

## Conversation Issues

### Corrupted Conversation File

**Problem:** Claude Code session crashes, freezes, or shows errors about corrupted conversation files

**Symptoms:**
- Session won't resume
- JSON decode errors when opening session
- Claude Code crashes when loading conversation
- Error messages about invalid UTF-8 or surrogates
- Tool results too large causing issues

**Solutions:**

1. **Automatic repair (recommended):**
   ```bash
   # Repair by JIRA key or session name
   daf maintenance repair-conversation PROJ-12345

   # Preview what needs repair first
   daf maintenance repair-conversation PROJ-12345 --dry-run
   ```

2. **Scan all sessions for corruption:**
   ```bash
   # Check all sessions (doesn't modify anything)
   daf maintenance repair-conversation --check-all

   # Repair all corrupted sessions automatically
   daf maintenance repair-conversation --all
   ```

3. **Repair specific conversation in multi-conversation session:**
   ```bash
   daf maintenance repair-conversation PROJ-12345 --conversation-id 1
   ```

4. **Custom truncation size for very large tool outputs:**
   ```bash
   # Increase truncation limit if needed
   daf maintenance repair-conversation PROJ-12345 --max-size 15000
   ```

5. **Direct UUID repair (when session metadata is corrupted):**
   ```bash
   daf maintenance repair-conversation f545206f-480f-4c2d-8823-c6643f0e693d
   ```

**What the repair tool fixes:**
- Invalid JSON lines (syntax errors)
- Invalid Unicode surrogate pairs
- Oversized tool results/outputs
- Validates all repairs produce valid JSON

**Safety:**
- Automatic backup created before repair (`.jsonl.backup-TIMESTAMP`)
- Can restore from backup if needed
- Dry-run mode available to preview changes

**After repair:**
Must restart Claude Code for changes to take effect:
```bash
# Exit Claude Code completely
# Then reopen
daf open PROJ-12345
```

**Prevention:**
- Keep tool outputs reasonable (<10KB per message)
- Clean up long sessions periodically with `daf maintenance cleanup-conversation`
- Monitor for very large file operations in tools

---

## Conversation Cleanup Issues

### Can't Run Cleanup - Claude Code Active

**Problem:** `Error: Cannot run cleanup while Claude Code is active`

**Solution:**
1. Exit Claude Code completely (close the session)
2. Run cleanup command
3. Reopen with `daf open`

This is intentional - Claude Code caches the conversation and will overwrite cleanup on exit.

### Cleanup Removed Too Many Messages

**Problem:** Cleaned up more than intended

**Solution:**
```bash
# List available backups
daf maintenance cleanup-conversation PROJ-12345 --list-backups

# Restore from backup
daf maintenance cleanup-conversation PROJ-12345 --restore-backup 20251120-163147
```

Backups are automatic and kept for all cleanups.

### 413 Error Still Occurs After Cleanup

**Problem:** Still getting "413 Prompt is too long" after cleanup

**Solutions:**

1. **Exit and reopen Claude Code** (it caches the conversation)

2. **Clean more aggressively:**
   ```bash
   daf maintenance cleanup-conversation PROJ-12345 --keep-last 50
   ```

3. **Check conversation file size:**
   ```bash
   ls -lh ~/.claude/projects/*/PROJ-12345*.jsonl
   ```

## Installation Issues

### Python Version Too Old

**Problem:** `Python 3.10 or higher required`

**Solutions:**

1. **Check version:**
   ```bash
   python --version
   python3 --version
   ```

   **Note:** DevAIFlow officially supports Python 3.10, 3.11, and 3.12. Python 3.9 may work but is not tested.

2. **Install newer Python:**
   ```bash
   # macOS
   brew install python@3.11

   # Linux
   sudo apt-get install python3.11
   ```

3. **Use pyenv:**
   ```bash
   pyenv install 3.11.0
   pyenv global 3.11.0
   ```

### Permission Denied

**Problem:** Permission errors during installation

**Solutions:**

1. **Use user installation:**
   ```bash
   pip install --user .
   ```


3. **Fix permissions:**
   ```bash
   sudo chown -R $(whoami) ~/.local
   ```

### Command Not Found After Installation

**Problem:** `daf: command not found`

**Solutions:**

1. **Check PATH:**
   ```bash
   echo $PATH
   ```

2. **Find where daf was installed:**
   ```bash
   pip show devaiflow
   ```

3. **Add to PATH in ~/.zshrc or ~/.bashrc:**
   ```bash
   export PATH="$HOME/.local/bin:$PATH"
   ```

4. **Reload shell:**
   ```bash
   source ~/.zshrc
   ```

## Configuration Issues

### Config File Not Found

**Problem:** `Config file not found`

**Solution:**
```bash
daf init
```

This creates the default config file at `$DEVAIFLOW_HOME/config.json`.

### Invalid JSON in Config

**Problem:** `JSONDecodeError` when running commands

**Solutions:**

1. **Validate JSON:**
   ```bash
   python -m json.tool $DEVAIFLOW_HOME/config.json
   ```

2. **Restore default config:**
   ```bash
   mv $DEVAIFLOW_HOME/config.json $DEVAIFLOW_HOME/config.json.backup
   daf init
   ```

3. **Common JSON mistakes:**
   - Missing commas between fields
   - Trailing commas (not allowed in JSON)
   - Unquoted keys or values
   - Single quotes instead of double quotes

### Configuration Warnings on Load

**Problem:** Seeing warnings about placeholder values or missing required fields:

```
⚠ Configuration Warning: Found 2 configuration issue(s)
  • backends/jira.json: url contains placeholder value: 'TODO: https://your-jira-instance.com'
  • organization.json: jira_project is null (required for ticket creation)
Run 'daf config show --validate' for details and suggestions
```

**Cause:** Config files contain template placeholder values that need to be customized.

**Solutions:**

1. **Get detailed validation report:**
   ```bash
   daf config show --validate
   ```

2. **Fix placeholder values:**
   - Edit `backends/jira.json` and set `url` to your actual JIRA instance
   - Edit `organization.json` and set `jira_project` to your project key
   - Replace any "TODO:" values with actual values

3. **Use interactive TUI editor:**
   ```bash
   daf config edit
   ```
   The TUI provides input validation and helps you set required values correctly.

**Example fixes:**

```bash
# Before (placeholder):
{
  "url": "TODO: https://your-jira-instance.com",
  "jira_project": "TODO: YOUR_PROJECT_KEY"
}

# After (actual values):
{
  "url": "https://jira.company.com",
  "jira_project": "PROJ"
}
```

**Note:** These warnings are non-fatal - commands will still run, but JIRA features may not work properly until you fix the placeholders.

### Repository Not Found/Not Listed

**Problem:** `daf new` or `daf open` doesn't find all your repositories

**Cause:** Workspace path points to wrong directory

**Solutions:**

1. **Check current workspace:**
   ```bash
   daf config show | grep workspace
   ```

2. **Update workspace path:**
   ```bash
   # Update to directory containing your repositories
   daf config edit /Users/username/development/workspace
   ```

3. **Verify repositories found:**
   - Command shows count of directories found
   - Should match expected number of repositories

**Example:**
```bash
# Before: workspace was /Users/username/development (15 repos)
# After: workspace is /Users/username/development/workspace (52 repos)
daf config edit ~/development/workspace
# ✓ Workspace set to: /Users/username/development/workspace
# Found 52 directories in workspace
```

### Repository Not Suggested

**Problem:** Tool doesn't suggest the right repository

**Solutions:**

1. **Check keywords in config:**
   ```bash
   cat $DEVAIFLOW_HOME/config.json
   ```

2. **Update keywords:**
   ```json
   {
     "repos": {
       "keywords": {
         "my-backend-api": ["api", "backend", "server"],
         "my-frontend-app": ["ui", "frontend", "react"]
       }
     }
   }
   ```

3. **Use full path:**
   ```bash
   daf new --name "test" --goal "..." --path /full/path/to/project
   ```

## SSL Certificate Verification Issues

### SSL Certificate Verification Failed

**Problem:** Error when downloading hierarchical config files or accessing JIRA:

```
SSL certificate verification failed for https://gitlab.internal.company.com/.../ENTERPRISE.md
Error: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
       self-signed certificate in certificate chain
```

**Cause:** Internal certificate authority (CA) not trusted by Python's requests library.

**When This Happens:**
- Downloading hierarchical config files from internal GitLab/GitHub
- Connecting to JIRA instances with self-signed certificates
- Behind corporate proxies with SSL inspection
- Using internal services with custom CA certificates

**Solutions:**

DevAIFlow now provides **helpful error messages** with three solutions when SSL errors occur:

**1. Use Custom CA Bundle (RECOMMENDED for production):**

Find your organization's CA certificate:
```bash
# Red Hat/CentOS - Use the system CA bundle
export DAF_SSL_VERIFY=/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem
daf skills

# Or use a specific internal CA
export DAF_SSL_VERIFY=/etc/pki/ca-trust/source/anchors/company-ca.crt
daf skills

# Debian/Ubuntu
export DAF_SSL_VERIFY=/etc/ssl/certs/ca-certificates.crt
daf skills

# macOS
export DAF_SSL_VERIFY=/etc/ssl/cert.pem
daf skills
```

**2. Configure Permanently (organization.json):**
```json
{
  "hierarchical_config_source": "https://gitlab.internal.company.com/org/devaiflow-config/configs",
  "http_client": {
    "ssl_verify": "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "timeout": 30
  }
}
```

**3. Disable SSL Verification (INSECURE - testing only):**
```bash
export DAF_SSL_VERIFY=false
daf skills
```

⚠️ **Security Warning:** Only use `DAF_SSL_VERIFY=false` for:
- Local development with self-signed certificates
- Isolated testing environments
- Temporary troubleshooting (then fix the root cause)

**Never use in production** - it exposes you to man-in-the-middle attacks!

**See Full Documentation:**
- Comprehensive guide: `docs/ssl-configuration.md`
- Environment variables, configuration options, examples

### urllib3 InsecureRequestWarning

**Problem:** Seeing warnings when using `DAF_SSL_VERIFY=false`:

```
InsecureRequestWarning: Unverified HTTPS request is being made to host 'gitlab.cee.redhat.com'.
Adding certificate verification is strongly advised.
```

**Cause:** This is **expected and intentional** when SSL verification is disabled.

**Solutions:**

1. **Switch to CA bundle (recommended):**
   ```bash
   export DAF_SSL_VERIFY=/path/to/ca-bundle.crt
   ```

2. **Suppress warnings (not recommended):**
   ```bash
   export PYTHONWARNINGS="ignore:Unverified HTTPS request"
   export DAF_SSL_VERIFY=false
   ```

The warnings are there to remind you that SSL verification is disabled (insecure).

## PR/MR Template Issues

### Could Not Fetch Template from GitHub

**Problem:** `daf complete` shows "Could not fetch template from GitHub"

**Causes and Solutions:**

**For Public Repositories:**

The tool automatically falls back to unauthenticated GitHub API when `gh` CLI is unavailable.

1. **Check the template URL is correct:**
   ```bash
   daf config show | grep pr_template_url
   ```

2. **Verify the file exists:**
   - Open the URL in your browser
   - Make sure the file exists at that path
   - Check the branch name matches (main vs master)

3. **Manual configuration (optional):**

   Auto-discovery tries these locations in order:
   - Organization `.github` repository (highest priority)
   - Repository `.github/` directory
   - User-configured URL in `config.json` (lowest priority)

   To manually configure a template URL for testing:
   ```bash
   # Edit config.json and add:
   # "pr_template_url": "https://raw.githubusercontent.com/owner/repo/main/PULL_REQUEST_TEMPLATE.md"
   ```

**For Private Repositories:**

Private repositories require `gh` CLI installed and authenticated:

1. **Install GitHub CLI:**
   ```bash
   # macOS
   brew install gh

   # Linux
   curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg | sudo dd of=/usr/share/keyrings/githubcli-archive-keyring.gpg
   echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" | sudo tee /etc/apt/sources.list.d/github-cli.list > /dev/null
   sudo apt update
   sudo apt install gh
   ```

2. **Authenticate:**
   ```bash
   gh auth login
   ```

3. **Verify authentication:**
   ```bash
   gh auth status
   ```

### GitHub API Rate Limit Exceeded

**Problem:** Message shows "GitHub API rate limit exceeded" or 403 errors

**Cause:** Unauthenticated GitHub API requests are limited to 60 per hour.

**Solutions:**

1. **Install and authenticate gh CLI for higher limits:**
   ```bash
   # Install (see above)
   gh auth login

   # Authenticated users get 5000 requests/hour
   ```

2. **Wait for rate limit reset:**
   - Rate limits reset every hour
   - Check rate limit status: `curl https://api.github.com/rate_limit`

3. **Manual configuration for testing:**

   Raw URLs can be configured in `config.json`:
   ```bash
   # Edit ~/.daf-sessions/config.json and add:
   # "pr_template_url": "https://raw.githubusercontent.com/owner/repo/main/PULL_REQUEST_TEMPLATE.md"
   ```

### Template File Not Found (404)

**Problem:** "File not found" or 404 error when fetching template

**Solutions:**

1. **Verify file path in repository:**
   ```bash
   # Check your template URL
   daf config show | grep pr_template_url

   # Common locations:
   # - .github/PULL_REQUEST_TEMPLATE.md
   # - .github/pull_request_template.md
   # - docs/PULL_REQUEST_TEMPLATE.md
   # - PULL_REQUEST_TEMPLATE.md (root)
   ```

2. **Check branch name:**

   Auto-discovery checks the `main` branch by default. For repositories using different default branches,
   place your template in one of the standard locations (.github/, docs/, or root) on the default branch.

   For manual configuration, edit `config.json`:
   ```bash
   # ~/.daf-sessions/config.json
   # "pr_template_url": "https://github.com/org/repo/blob/main/PULL_REQUEST_TEMPLATE.md"
   ```

3. **Verify repository and file existence:**
   - Open the URL in a browser
   - Make sure you can see the file
   - Copy the exact URL from the browser address bar

## Performance Issues

### Slow Session Listing

**Problem:** `daf list` is slow

**Causes:**
- Many sessions (100+)
- Large conversation files

**Solutions:**

1. **Filter results:**
   ```bash
   daf list --active
   daf list --since "last week"
   ```

2. **Delete old sessions:**
   ```bash
   daf list --status complete
   daf delete old-session
   ```

3. **Export and archive:**
   ```bash
   daf export --all --output archive.tar.gz
   daf delete --all --force
   daf import archive.tar.gz
   ```

### Claude Code Launch Slow

**Problem:** `daf open` takes long to launch Claude Code

**Cause:** Large conversation file

**Solution:**
```bash
daf maintenance cleanup-conversation PROJ-12345 --older-than 1d
```

## Data Issues

### Lost Session Data

**Problem:** Sessions disappeared

**Solutions:**

1. **Check if file exists:**
   ```bash
   ls $DEVAIFLOW_HOME/sessions.json
   ```

2. **Restore from backup:**
   ```bash
   # If you have a backup
   cp $DEVAIFLOW_HOME/sessions.json.backup $DEVAIFLOW_HOME/sessions.json
   ```

3. **Import from export:**
   ```bash
   daf import ~/backup.tar.gz
   ```

### Corrupted Session Index

**Problem:** A command reports that `sessions.json` cannot be loaded.

**Solution:** Rebuild the index from the per-session metadata files:
```bash
daf maintenance rebuild-index
```

The index is written atomically, so an interrupted rebuild does not replace a
previous complete `sessions.json` with a partial file.

### Duplicate Sessions

**Problem:** Same session appears multiple times

**Cause:** Usually from manual edits to sessions.json

**Solution:**
1. **Backup first:**
   ```bash
   cp $DEVAIFLOW_HOME/sessions.json $DEVAIFLOW_HOME/sessions.json.backup
   ```

2. **Manually edit sessions.json to remove duplicates**

3. **Or delete and recreate:**
   ```bash
   daf delete duplicate-session
   daf new --name "..." --goal "..."
   ```

## Frequently Asked Questions (FAQ)

### How do I work on one JIRA ticket across multiple repositories?

**Common Scenario:** You have a single ticket (e.g., PROJ-12345) that requires changes in both a backend API repository and a frontend UI repository.

**Solution: Use Multi-Conversation Sessions**

DevAIFlow supports multiple conversations within a single session, allowing you to work on multiple repositories while keeping all work unified under one ticket.

**Step-by-Step:**

```bash
# 1. Create or sync the session
daf sync --sprint current
# Or: daf new --jira PROJ-12345 --goal "Add user profile feature"

# 2. First time: Open for backend work
daf open PROJ-12345

# You'll be prompted to select a repository:
Available repositories (8):
  1. backend-api
  2. frontend-app
  3. mobile-app
  ...
Which project? [1-8]: 1

# 3. Work in backend, make changes, exit Claude Code when done

# 4. Continue same session in frontend repository
daf open PROJ-12345

# Shows existing conversation and option to create new:
Found 1 conversation(s) for PROJ-12345:

  1. backend-api
     Path: /Users/you/workspace/backend-api
     Branch: feature/PROJ-12345
     Last active: 15m ago

  2. → Create new conversation (in a different project)

Which conversation? [1-2]: 2

# Select frontend repository:
Available projects:
  1. backend-api (already has conversation)
  2. frontend-app
  ...
Which project? [1-3]: 2

# 5. Now working in frontend with separate conversation
```

**Benefits:**
- ✅ Unified time tracking across all repositories
- ✅ Single JIRA ticket link
- ✅ Separate Claude Code conversation history per repository
- ✅ Each repository gets its own Git branch
- ✅ Easy to switch between repos with `daf open PROJ-12345`

**Documentation:**
- [Session Management Guide](04-session-management.md#working-across-multiple-repositories) - Detailed explanation
- [Commands Reference: daf open](../reference/commands.md#daf-open---resume-session) - Multi-repository workflow examples
- [Quick Start Guide](../getting-started/quick-start.md#multi-project-sessions) - Complete walkthrough

### How do I switch between repositories in a multi-repo session?

Simply run `daf open PROJ-12345` again and select which conversation (repository) to work on:

```bash
daf open PROJ-12345

Found 2 conversation(s) for PROJ-12345:

  1. backend-api
     Path: /Users/you/workspace/backend-api
     Branch: feature/PROJ-12345
     Last active: 2h ago

  2. frontend-app
     Path: /Users/you/workspace/frontend-app
     Branch: feature/PROJ-12345-ui
     Last active: 30m ago

Which conversation? [1-2]: 1  # Select backend
```

### Can I add a third repository to an existing session?

Yes! Just run `daf open PROJ-12345` and select "Create new conversation":

```bash
daf open PROJ-12345

Found 2 conversation(s) for PROJ-12345:
  1. backend-api
  2. frontend-app
  3. → Create new conversation (in a different project)

Which conversation? [1-3]: 3  # Create new
```

Then select the third repository from the available projects list.

---

## Getting More Help

### Enable Debug Logging

Add to your command:
```bash
daf --debug list
```

### Check Logs

```bash
# System logs (macOS)
log show --predicate 'process == "daf"' --last 1h

# Check Python errors
python -c "import daf; print(daf.__file__)"
```

### Report an Issue

If you can't resolve the issue:

1. **Gather information:**
   ```bash
   daf --version
   python --version
   claude --version
   jira --version  # if using JIRA
   ```

2. **Check existing issues:**
   https://github.com/itdove/devaiflow/issues

3. **Create a new issue** with:
   - Error message (full output)
   - Steps to reproduce
   - Version information
   - Config (remove sensitive data!)

## Common Error Messages

### "AI_AGENT_SESSION_ID environment variable set"

**Meaning:** You're trying to run `daf new` or `daf open` from inside Claude Code

**Solution:** Exit Claude Code and run the command from a regular terminal

### "Session already exists"

**Meaning:** Session name already used

**Solutions:**
- Use a different name
- Add to existing group: answer "y" when prompted
- Resume existing: `daf open <name>`

### "Git repository not found"

**Meaning:** Not in a git repository when trying to create branch

**Solutions:**
- Init git: `git init`
- Skip branch creation when prompted
- Use `--branch` flag to skip prompt

### "Cannot complete session on wrong branch with uncommitted changes"

**Meaning:** You're trying to `daf complete` but you're on a different branch than the session was created on, and you have uncommitted changes.

**Why this happens:**
- You manually switched branches (e.g., `git checkout other-branch`) after starting the session
- Session was created on `feature-branch` but you're now on `main` or another branch
- The tool prevents committing session changes to the wrong branch

**Solutions:**

1. **Commit or stash your changes first:**
   ```bash
   # Option 1: Commit changes to current branch
   git add .
   git commit -m "WIP: changes on wrong branch"

   # Option 2: Stash changes
   git stash

   # Then checkout the session branch
   git checkout <session-branch>

   # Run daf complete again
   daf complete <identifier>
   ```

2. **If changes belong to the current branch:**
   ```bash
   # Commit them here first
   git add .
   git commit -m "Your commit message"

   # Switch to session branch
   git checkout <session-branch>

   # Complete the session
   daf complete <identifier>
   ```

**Note:** If you're on the wrong branch but have NO uncommitted changes, the tool will automatically checkout the session branch for you.

### OpenCode session ID is unverified

**Problem:** OpenCode exit reports a capture warning, or `daf open` refuses with
`AGENT_SESSION_UNVERIFIED` (`--json`).

DAF retains IDs returned by titled creation and `daf open` saves them before
starting OpenCode. Known IDs are not rediscovered after exit. When fallback
discovery or saved-ID reopen verification is necessary, a bounded 10-second
deadline covers queries, version detection, and polling sleeps, rather than
allowing ten independent queries. This deadline does not bypass completion's
directory-holder checks.

Warnings distinguish a failed query (timeout, CLI exit, invalid JSON, or version
detection), no new project-scoped sessions, and multiple new candidates. A failed
pre-launch query cannot establish which sessions are new. DAF never resolves
ambiguity by choosing the first, newest, or lexically largest ID.

When `daf open` initializes a conversation, DAF explicitly records
`agent_launch_started: false` during repository/branch setup. Cancelling the
dirty-worktree warning, declining launch, or failing another setup check leaves
that record retryable with ordinary `daf open <session-name>`. Workspace and
repository selections are retained; user files and existing native identities
are not rolled back. DAF persists `true` immediately before the adapter may
create a native session or launch an agent, including before titled creation.
An interrupted or unresolved attempt cannot reuse the never-launched marker.
Absent/null markers mean unknown provenance, not proof that nothing launched.

A legacy `pending-capture` or empty-ID record has no saved native identity or trustworthy
pre-launch baseline. Automatic recovery cannot prove which conversation belongs
to it, even if only one session is currently visible. DAF stops without launching
a replacement. A missing saved native ID or failed verification also stops safely.

From a regular terminal, after exiting the agent:

1. A timeout is not proof that the saved session is missing. In the exact
   project/worktree path recorded for the DAF conversation, inspect
   `opencode session list --format json --standalone` on v2 (omit `--standalone`
   on v1). Verify the intended ID and canonical project directory; do not infer
   ownership from timestamps or titles alone.
2. Restore a verified association with
   `daf update <session-name> --session-id <verified-native-id>`, then retry
   `daf open <session-name>`.
3. If you deliberately want a fresh conversation instead, run
   `daf open <session-name> --new-conversation`. This archives the previous
   conversation and its identity/history metadata; it is not recovery of the
   missing ID. This also works when first-open cancellation left no saved branch:
   DAF retries initial branch setup for the new conversation. If that setup is
   cancelled again, ordinary `daf open <session-name>` can retry it without
   archiving another record. You do not need to supply a nonexistent native ID
   or edit backend storage. An empty branch or zero messages alone never proves
   that a legacy record was not launched.

Do not edit OpenCode storage, stop shared services, or weaken completion guards
to resolve a capture warning. A successful native-ID save does not prove that
clone-local processes have exited.

### Kilo session ID is unverified

**Problem:** Kilo exit reports a capture warning, or `daf open` refuses with
`AGENT_SESSION_UNVERIFIED` (`--json`).

DAF keeps Kilo session identity separate from OpenCode. Capture and resume use
Kilo's own `kilo session list --format json --all` results and require matching
canonical project-directory metadata. A failed query, missing ID, or ambiguous
capture stays unverified; DAF will not guess from another agent's database or
launch a replacement during resume.

Kilo session discovery has a bounded 10-second budget that includes version
detection and CLI startup. A slow but successful query can therefore complete
capture, while a timeout still leaves the native ID pending rather than guessing.

From a regular terminal, after exiting the agent:

1. Inspect `kilo session list --format json --all` and verify the intended ID
   belongs to the exact project directory.
2. Restore a verified association with
   `daf update <session-name> --session-id <verified-native-id>`, then reopen.
3. To deliberately start fresh, run
   `daf open <session-name> --new-conversation`; this archives the previous
   conversation identity and history rather than recovering it.

Do not edit Kilo's database or stop its shared daemon to resolve an identity
warning. For managed clones, DAF requests daemon isolation, but model-backed
Kilo process-tree cleanup remains experimental; preserve a clone if a holder is
still reported.

### Temporary clone still in use after agent exit

**Problem:** `daf open`, `daf delete`, or `daf complete` reports `SESSION_IN_USE`,
sync defers a ticket-creation conversion, or post-exit completion is deferred even
though the AI interface is closed.

An existing retained clone can still be protected by a live launcher's lifecycle
lock. This is not evidence of an evicted/missing clone, and open distinguishes it
from `CLONE_RECOVERY_FAILED`. Do not remove lock files or clear native identity to
make the command proceed.

`daf sync` defers a busy creation session without reclassifying or updating it.
After its owner exits, rerun sync; inactive conversion preserves the workspace,
conversation history, native ID, and saved branch. A pending native ID remains a
separate verification requirement even after the clone becomes unused.

Deletion preserves busy sessions' metadata and notes, including with `--force`.
Batch deletion may succeed for other independent sessions; its nonzero exit and
text/JSON results identify exactly which sessions were deleted or refused.

Closing an interface does not necessarily stop its backend. OpenCode v2 normally
connects clients to a shared background service; that service can retain a local
MCP process whose working directory is the clone. This is a real directory holder,
not a stale session-ID or time-tracking warning.

The holder is not necessarily OpenCode: an idle terminal or an independently
started daemon can also retain its cwd. A process name alone is not evidence that
an agent is active or idle. For **completion without deletion**, manual interactive
`daf complete` now offers a default-No confirmation when all lifecycle locks are
available: confirm that no agent or task is editing the workspaces and finish the
commit/push/session workflow while preserving every clone/worktree. This works
from a terminal inside the checkout and does not stop any processes, change
security settings, or evict shared services. Do not confirm while editing is
still active. `--yes`, JSON, automatic post-exit completion, and non-interactive
mode do not implicitly approve a directory holder; live launch locks and process
inspection failures still refuse before any session changes.

When automatic post-exit completion is refused, use the plain interactive
`daf complete <session>` command to choose this completion-and-preservation path.
Confirmation completes the session and preserves all managed workspaces. To clean
up instead, release every holder and verify no other clients use the workspaces
before retrying completion from outside the clone.

Manual Git commits or pushes do not complete the DAF session or update its status
or time tracking. To reopen the session instead, move terminals outside every
managed workspace, release any remaining holders only through their supported
owner/backend lifecycle after verifying no other clients use those workspaces, and
then retry `daf open <session>`.

When `daf open` refuses after an agent exits, the reported holder may be the
agent's shell or a backend worker that inherited the clone cwd. The refusal now
prints the verified holder PID, name, cwd, parent details, and conservative ownership
classification. Treat these as diagnostics only: they identify what still needs to
release the directory, but do not prove that killing the PID or stopping a service is
safe. Move every terminal outside the managed workspace, release the holder through
the supported owner/backend lifecycle, and retry the exact command shown by DAF.

The following resource-release steps are needed for **directory cleanup**, not
for owner-confirmed completion that preserves the checkout:

DAF reports the holder's **process name, PID, cwd, parent PID, parent name, and
parent cwd**, where accessible. Process-exit races and inaccessible attributes
show unavailable details rather than permitting unsafe completion. JSON refusals
include the same fields in `error.holder`, without command arguments or environment.
The holder also includes conservative `ownership` metadata: `session-owned` when
the immediate parent works in the managed workspace, `backend-owned` when a
service-manager ancestor is visible, or `shared/unknown` when safe metadata cannot
establish ownership. This classification is diagnostic only and never authorizes
stopping a process.
Sync deferrals carry holder details in `data.deferred_sessions` instead.

1. Move terminals outside the entire `daf-session-*` removal root, including
   sibling repositories, and close agents still using it.
2. If the UI is already closed, inspect the reported parent/owner and ownership
   classification. A `backend-owned` holder under a user systemd service must be
   released through that backend's documented lifecycle or service owner, never by
   killing the PID. Verify whether
   other clients or running tasks use **that workspace**; other OpenCode projects
   can legitimately share the same service. An inactive session list alone does
   not establish exclusive ownership.
3. Release an inactive workspace only through lifecycle controls supported by
   your backend/version, after establishing ownership. Backends may implement
   DAF's `AgentInterface.release_workspace()` hook, which must return success only
   after releasing resources proven to belong to the requested workspace. The
   default hook is a no-op, so unsupported or shared services remain protected.
   V2 versions exposing
   `debug.location.evict` in their [API reference](https://opencode.ai/v2/docs/api)
   can dispose a location's cached services; do not evict an actively shared or
   ambiguously owned location. If safe release cannot be established, preserve
   the clone and report the backend version and sanitized holder details.
4. Retry the refused open/delete/complete command, or `daf sync`, from the original
   workspace after the holder has exited. Refusal preserves status, tracking, files, and conversation
   identity. Configured cleanup still rechecks immediately before removal.

New and reopened DAF temporary-clone OpenCode v2 launches use the documented
`--standalone` private-server lifecycle (including Mini and headless launches).
Session-ID polling also stays private, so it cannot recreate a shared workspace
dependency after UI exit. OpenCode disposes its own private resources; DAF does
not kill processes, exempt MCP/security tools by name, stop a shared service, or
change security/MCP settings. Existing shared holders must be resolved separately;
reopening privately does not terminate an older shared instance. Explicit profile
`--server`/`--standalone=...` overrides are rejected for clones rather than silently
changing connections. Non-cloned interactive workspaces and OpenCode v1 are unchanged.

Both prompted and automatic post-exit completion preflight the clone before
offering completion. If another process starts after that preflight, the normal
completion guard still refuses safely without the secondary opaque
`Failed to complete session: 1` message.

See OpenCode's [service lifecycle](https://opencode.ai/v2/docs/troubleshooting),
[private-server mode](https://opencode.ai/v2/docs/cli), and
[local MCP working directories](https://opencode.ai/v2/docs/mcp-servers).

## Development and Testing

### Mock Services for Integration Testing

The tool includes comprehensive mock services for testing without affecting production data.

**Enable Mock Mode:**
```bash
export DAF_MOCK_MODE=1
```

**What happens in mock mode:**
- All session data is isolated to `$DEVAIFLOW_HOME/mocks/`
- `daf list` shows only mock sessions (separate from real sessions)
- Visual warning banner appears on every command: "⚠️ MOCK MODE ENABLED ⚠️"
- **Claude Code is NOT launched** - `daf open` skips the subprocess
- Mock data includes: sessions, JIRA tickets, GitHub PRs, GitLab MRs

**Common Commands:**
```bash
# Enable mock mode
export DAF_MOCK_MODE=1

# Create mock sessions
daf new test-session --goal "Testing feature"
daf list  # Shows only mock sessions

# Clear all mock data
daf purge-mock-data

# Disable mock mode
unset DAF_MOCK_MODE
daf list  # Shows real sessions again
```

**Use Cases:**
- Testing new features without affecting production data
- Integration tests in CI/CD
- Developing without JIRA API access
- Training and demos with sample data

**Mock Data Location:**
```
$DEVAIFLOW_HOME/mocks/
├── sessions.json       # Mock session index
├── jira.json          # Mock JIRA tickets, comments, transitions
├── github.json        # Mock GitHub PRs
├── gitlab.json        # Mock GitLab MRs
└── claude.json        # Mock Claude Code sessions
```

**Running Tests with Mock Mode:**
```bash
# Run pytest with mock services
DAF_MOCK_MODE=1 pytest

# Run specific test
DAF_MOCK_MODE=1 pytest tests/test_mock_persistence.py
```

**Important Notes:**
- Mock and real data are completely isolated
- Mock mode is controlled entirely by the environment variable
- No configuration files required
- Mock data persists across commands until purged

### Testing Without Mock Mode

For more realistic end-to-end testing, you can also test **WITHOUT** mock mode:

**When to test without mock mode:**
- Validating real Claude Code conversation export/import
- Testing real JIRA API integration
- End-to-end testing with actual Claude Code sessions
- Verifying collaboration workflows with conversation files

**Setup:**
```bash
# Ensure DAF_MOCK_MODE is NOT set
unset DAF_MOCK_MODE

# Set JIRA credentials
export JIRA_API_TOKEN="your-token"
export JIRA_AUTH_TYPE="Bearer"

# Use DEVAIFLOW_HOME for isolation
export DEVAIFLOW_HOME="$HOME/.daf-sessions-test"
```

**Testing collaboration on single laptop:**
```bash
# Developer A
export DEVAIFLOW_HOME="$HOME/.daf-sessions-dev-a"
daf init
daf config edit PROJ
daf config edit ~/development/workspace
daf jira new story --parent PROJ-XXXXX --goal "Test feature"
# Work in Claude Code, then export:
daf sync PROJ-12345
daf export PROJ-12345 --output /tmp/session-export.tar.gz

# Developer B
export DEVAIFLOW_HOME="$HOME/.daf-sessions-dev-b"
daf init
daf config edit PROJ
daf config edit ~/development/workspace
daf import /tmp/session-export.tar.gz
daf open PROJ-12345  # Continue with full conversation history
```

See `integration-tests/TEST_COLLABORATION_SCENARIO.md` for complete step-by-step guide.

**Common Issues When Testing Without Mock Mode:**

#### Claude Code Doesn't Launch

**Problem:** `daf open` doesn't launch Claude Code

**Cause:** Headless/CI environment without display

**Solution:** This is expected. The test still validates session export/import, git operations, and JIRA integration. Conversation files won't be created without a display, but that's normal.

#### JIRA Tickets Need Cleanup

**Problem:** Real JIRA tickets created during testing

**Solution:**
```bash
# Close the ticket
daf jira update PROJ-XXXXX --status 'Closed'

# Or delete in JIRA web interface
```

This is expected when testing without mock mode - you're creating real tickets.

#### DAF_MOCK_MODE is Set Error

**Problem:** Test script detects `DAF_MOCK_MODE` environment variable

**Solution:**
```bash
unset DAF_MOCK_MODE
./test_collaboration_workflow_no_mock.sh
```

#### Multiple Conversation Files in ~/.claude/projects/

**Problem:** Testing creates many conversation files

**Solution:** This is normal - each test creates unique conversation files. They won't conflict with your work. You can delete test files after testing if desired.

#### "JIRA_API_TOKEN not set" Error

**Problem:** Missing JIRA credentials for no-mock testing

**Solution:**
```bash
export JIRA_API_TOKEN="your-personal-access-token"
export JIRA_AUTH_TYPE="Bearer"
```

## Windows-Specific Issues

### Command Not Found in PowerShell

**Problem:** `daf: command not found` or `daf: The term 'daf' is not recognized`

**Cause:** Python Scripts directory not in PATH

**Solutions:**

1. **Check if daf is installed:**
   ```powershell
   python -m pip show devaiflow
   # Note the "Location" path
   ```

2. **Find daf.exe location:**
   ```powershell
   # Typical locations:
   # C:\Users\YourName\AppData\Local\Programs\Python\Python312\Scripts\daf.exe
   # C:\Users\YourName\AppData\Roaming\Python\Python312\Scripts\daf.exe

   # Search for it:
   Get-ChildItem -Path $env:LOCALAPPDATA -Recurse -Filter "daf.exe" -ErrorAction SilentlyContinue
   ```

3. **Add to PATH temporarily:**
   ```powershell
   $env:PATH += ";C:\Users\YourName\AppData\Local\Programs\Python\Python312\Scripts"
   ```

4. **Add to PATH permanently:**
   - Press `Win + X` → System
   - Advanced system settings → Environment Variables
   - Edit "Path" variable
   - Add: `C:\Users\YourName\AppData\Local\Programs\Python\Python312\Scripts`
   - Click OK, restart PowerShell

### Python Module Not Found

**Problem:** `ModuleNotFoundError: No module named 'devflow'`

**Cause:** Package not installed or Python can't find it

**Solutions:**

1. **Verify installation:**
   ```powershell
   pip show devaiflow
   ```

2. **Check Python version:**
   ```powershell
   python --version
   # Must be 3.9 or higher
   ```

3. **Reinstall:**
   ```powershell
   pip uninstall devaiflow
   pip install .
   ```

4. **Check if multiple Python versions installed:**
   ```powershell
   # Use py launcher to select version
   py -3.12 -m pip install .
   ```

### Git Commands Fail

**Problem:** Git commands fail with "command not found" or path errors

**Cause:** Git not in PATH or not installed

**Solutions:**

1. **Verify Git installation:**
   ```powershell
   git --version

   # If not found, install:
   winget install Git.Git
   ```

2. **Add Git to PATH:**
   ```powershell
   # Typical location:
   $env:PATH += ";C:\Program Files\Git\cmd"

   # Restart PowerShell
   ```

3. **Use Git Bash instead:**
   - Right-click in project folder → "Git Bash Here"
   - Run daf commands in Git Bash terminal

### Permission Denied Errors

**Problem:** `PermissionError: [WinError 5] Access is denied`

**Cause:** Insufficient permissions to write to installation directory

**Solutions:**

1. **Install for current user only:**
   ```powershell
   pip install --user .
   ```

2. **Run PowerShell as Administrator:**
   - Right-click PowerShell → "Run as administrator"
   - Then install: `pip install .`

3. **Check antivirus:**
   - Some antivirus software blocks pip installations
   - Temporarily disable or add exception for Python

### Path with Spaces Issues

**Problem:** Commands fail when paths contain spaces (e.g., "My Documents")

**Cause:** Path not quoted correctly

**Solutions:**

1. **Use quotes in commands:**
   ```powershell
   daf new --name "test" --goal "Test" --path "C:\Users\My Name\Projects\repo"
   ```

2. **Use short paths without spaces:**
   ```powershell
   # Instead of: C:\Users\My Name\Documents\Development
   # Use: C:\Development
   ```

3. **Avoid spaces in workspace path:**
   ```powershell
   daf config edit
   # Set workspace to: C:\development\workspace
   # Not: C:\Users\My Name\Documents\Development
   ```

### Claude Code Won't Launch

**Problem:** `daf open` doesn't launch Claude Code

**Cause:** Claude CLI not installed or not in PATH

**Solutions:**

1. **Verify Claude is installed:**
   ```powershell
   claude --version

   # If not found:
   winget install Anthropic.Claude
   ```

2. **Find Claude installation:**
   ```powershell
   Get-Command claude -ErrorAction SilentlyContinue

   # If not found, search:
   Get-ChildItem -Path $env:LOCALAPPDATA -Recurse -Filter "claude.exe" -ErrorAction SilentlyContinue
   ```

3. **Add to PATH:**
   ```powershell
   # Typical location:
   $env:PATH += ";C:\Users\YourName\AppData\Local\Programs\Claude"
   ```

4. **Restart PowerShell completely:**
   - Close all PowerShell windows
   - Open new PowerShell
   - Try again

### Line Ending Issues (CRLF vs LF)

**Problem:** Git shows all files as modified, or shell scripts fail

**Cause:** Windows uses CRLF (`\r\n`), Unix/Linux uses LF (`\n`)

**Solutions:**

1. **Configure Git to handle line endings:**
   ```powershell
   git config --global core.autocrlf true
   ```

2. **For this repository only:**
   ```powershell
   cd C:\path\to\devaiflow
   git config core.autocrlf true
   ```

3. **Fix existing files:**
   ```powershell
   # Re-checkout files with correct line endings
   git rm --cached -r .
   git reset --hard
   ```

### Integration Tests Won't Run

**Problem:** Can't run `test_collaboration_workflow.sh` or `test_jira_green_path.sh`

**Cause:** Bash scripts require Unix shell

**Solutions:**

1. **Use WSL (Recommended):**
   ```powershell
   # Install WSL
   wsl --install

   # Restart computer

   # Open WSL terminal
   wsl
   cd /mnt/c/Users/YourName/development/devaiflow
   ./integration-tests/test_collaboration_workflow.sh
   ```

2. **Use Git Bash:**
   - Right-click project folder → "Git Bash Here"
   - Run: `./integration-tests/test_collaboration_workflow.sh`

3. **Skip integration tests:**
   - Unit tests work natively: `pytest`
   - Integration tests are optional for development
   - CI/CD handles integration testing

### PowerShell Execution Policy

**Problem:** "Running scripts is disabled on this system"

**Cause:** PowerShell execution policy blocks scripts

**Solutions:**

1. **Check current policy:**
   ```powershell
   Get-ExecutionPolicy
   ```

2. **Set to RemoteSigned (recommended):**
   ```powershell
   # Run as Administrator:
   Set-ExecutionPolicy RemoteSigned -Scope CurrentUser
   ```

3. **Bypass for single session:**
   ```powershell
   Set-ExecutionPolicy Bypass -Scope Process
   ```

### File Locking Issues

**Problem:** Can't update sessions.json or config files

**Cause:** File is locked by another process

**Solutions:**

1. **Close all daf commands:**
   - Ensure no `daf` commands are running
   - Check Task Manager for Python processes

2. **Close Claude Code:**
   - Exit Claude Code completely
   - Check system tray for Claude icon
   - End process in Task Manager if necessary

3. **Check file permissions:**
   ```powershell
   # View file permissions
   Get-Acl C:\Users\YourName\.claude-sessions\sessions.json

   # Reset permissions if needed (as Administrator):
   icacls "C:\Users\YourName\.claude-sessions" /reset /T
   ```

### Unicode/Encoding Errors

**Problem:** `UnicodeDecodeError` or characters display as ?

**Cause:** Terminal encoding mismatch

**Solutions:**

1. **Set PowerShell to UTF-8:**
   ```powershell
   # Add to PowerShell profile ($PROFILE):
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $env:PYTHONIOENCODING = "utf-8"
   ```

2. **Use Windows Terminal (recommended):**
   - Install from Microsoft Store
   - Better Unicode support than cmd.exe or old PowerShell

3. **Set console code page:**
   ```cmd
   # In Command Prompt:
   chcp 65001
   ```

### Antivirus False Positives

**Problem:** Antivirus blocks or quarantines daf.exe

**Cause:** Some antivirus software flags Python executables

**Solutions:**

1. **Add exception for Python Scripts:**
   - Open your antivirus settings
   - Add exception for: `C:\Users\YourName\AppData\Local\Programs\Python`

2. **Add exception for daf.exe:**
   - Add specific exception for daf.exe location

3. **Verify it's not actual malware:**
   ```powershell
   # Check file hash
   Get-FileHash C:\path\to\daf.exe -Algorithm SHA256
   ```

### Windows Defender SmartScreen

**Problem:** "Windows protected your PC" warning

**Cause:** SmartScreen doesn't recognize the publisher

**Solutions:**

1. **Click "More info" → "Run anyway"**
   - Only do this if you trust the source

2. **Disable SmartScreen for this app:**
   - Right-click daf.exe → Properties → Unblock

3. **Build from source:**
   - Clone repository
   - Install with: `pip install -e .`

## Still Having Issues?

1. **Try reinstalling:**
   ```bash
   pip uninstall devaiflow
   pip install .
   ```

2. **Check the FAQ:** [FAQ.md](12-faq.md)

3. **Ask for help:** Create an issue with full details
