"""Tests for AI-powered PR/MR template parsing and filling."""

import pytest
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch
import subprocess

from devflow.git.pr_template import (
    fill_pr_template_with_ai,
    _fill_template_with_api,
    _fill_template_fallback,
    _template_needs_fallback,
)


@pytest.fixture
def mock_session():
    """Create a mock session."""
    session = Mock()
    session.issue_key = "PROJ-12345"
    session.goal = "Add user authentication feature"
    session.issue_tracker = "jira"
    session.agent_backend = "claude"

    # Mock active conversation
    conversation = Mock()
    conversation.branch = "feature/user-auth"
    session.active_conversation = conversation

    return session


@pytest.fixture
def sample_template():
    """Sample PR template."""
    return """## Description
<!-- Describe what this PR does -->

## Jira Issue
<!-- Link to JIRA ticket -->
Jira Issue: <PROJ-NNNN>

## Testing
<!-- How to test -->

## Deployment Considerations
<!-- Any deployment notes -->

Assisted-by: <!-- Who helped -->
"""


@pytest.fixture
def filled_sample_template():
    """A complete AI response matching the sample PR template."""
    return """## Description
Add user authentication feature with JWT tokens

## Jira Issue
Jira Issue: <https://jira.example.com/browse/PROJ-12345>

## Testing
1. Test login endpoint with valid credentials
2. Verify JWT token generation

## Deployment Considerations
No special deployment considerations

Assisted-by: Claude
"""


@pytest.fixture
def git_context():
    """Sample git context."""
    return {
        'commit_log': "feat: Add login endpoint\nfeat: Add JWT token generation",
        'changed_files': ["src/auth/login.py", "src/auth/jwt.py", "tests/test_auth.py"],
        'base_branch': "main",
        'current_branch': "feature/user-auth"
    }


@pytest.fixture
def structured_template():
    """Structured template with issue, checkbox, evidence, and attribution sections."""
    return """## Description

<!-- Summarize the change and the problem it solves. -->

## Related issue (if applicable)

<!-- Link the related issue or write N/A. -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Security fix or detection change
- [ ] Documentation or workflow change
- [ ] Refactoring or maintenance

## Security impact

Select exactly one of the following mutually exclusive options:

- [ ] This change has no security impact.
- [ ] This change affects security behavior; describe the impact below.

<!-- Include relevant threat model, compatibility considerations, or UX details. -->

## Testing

<!-- List tests and manual verification. -->

- [ ] Tests added or updated where needed.
- [ ] Related tests pass locally.
- [ ] Manual verification completed, if applicable.

## Commands run

```text
# Record command evidence here
```

## Checklist

- [ ] The change is limited to this PR's purpose.
- [ ] Documentation is updated where needed.
- [ ] CHANGELOG.md is updated for notable changes, or no update is needed.

Assisted-by: <!-- Name of code assistant -->
"""


class TestFillPrTemplateWithAi:
    """Tests for fill_pr_template_with_ai function."""

    def test_successful_claude_cli_filling(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test successful template filling using Claude CLI."""
        # Set up environment
        monkeypatch.chdir(tmp_path)

        filled_content = """## Description
Add user authentication feature with JWT tokens

## Jira Issue
Jira Issue: <https://jira.example.com/browse/PROJ-12345>

## Testing
1. Test login endpoint with valid credentials
2. Verify JWT token generation

## Deployment Considerations
No special deployment considerations

Assisted-by: Claude
"""

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = filled_content
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    # Mock config loader
                    mock_config = Mock()
                    mock_config.jira.url = "https://jira.example.com"
                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = True
                    mock_loader.load_config.return_value = mock_config
                    mock_config_loader_class.return_value = mock_loader

                    result = fill_pr_template_with_ai(
                        sample_template,
                        mock_session,
                        tmp_path,
                        git_context
                    )

                    assert "Add user authentication feature" in result
                    assert "PROJ-12345" in result
                    mock_agent.generate_text.assert_called_once()

    def test_agent_with_code_fences(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test that code fences are properly cleaned from agent output."""
        monkeypatch.chdir(tmp_path)

        filled_with_fences = """```
## Description
Test description

Assisted-by: Claude
```"""

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = filled_with_fences
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    mock_config = Mock()
                    mock_config.jira.url = "https://jira.example.com"
                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = True
                    mock_loader.load_config.return_value = mock_config
                    mock_config_loader_class.return_value = mock_loader

                    result = fill_pr_template_with_ai(
                        sample_template,
                        mock_session,
                        tmp_path,
                        git_context
                    )

                    assert not result.startswith("```")
                    assert not result.endswith("```")
                    assert "## Description" in result

    def test_agent_not_found_fallback_to_api(
        self,
        mock_session,
        sample_template,
        filled_sample_template,
        git_context,
        tmp_path,
        monkeypatch,
    ):
        """Test fallback to API when agent CLI is not found."""
        monkeypatch.chdir(tmp_path)

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch("devflow.agent.create_agent_client") as mock_create:
                    with patch(
                        'devflow.git.pr_template._fill_template_with_api'
                    ) as mock_api:
                        mock_agent = Mock()
                        mock_agent.generate_text.side_effect = FileNotFoundError("not found")
                        mock_create.return_value = mock_agent
                        mock_api.return_value = filled_sample_template

                        mock_loader = Mock()
                        mock_loader.config_file.exists.return_value = False
                        mock_config_loader_class.return_value = mock_loader

                        result = fill_pr_template_with_ai(
                            sample_template,
                            mock_session,
                            tmp_path,
                            git_context
                        )

                        assert result == filled_sample_template.strip()
                        mock_api.assert_called_once()

    def test_agent_timeout_fallback(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test fallback when agent times out."""
        monkeypatch.chdir(tmp_path)

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    with patch('devflow.git.pr_template._fill_template_fallback') as mock_fallback:
                        mock_agent = Mock()
                        mock_agent.generate_text.side_effect = subprocess.TimeoutExpired(cmd="agent", timeout=45)
                        mock_create.return_value = mock_agent
                        mock_fallback.return_value = "Filled via fallback"

                        mock_loader = Mock()
                        mock_loader.config_file.exists.return_value = False
                        mock_config_loader_class.return_value = mock_loader

                        result = fill_pr_template_with_ai(
                            sample_template,
                            mock_session,
                            tmp_path,
                            git_context
                        )

                        assert result == "Filled via fallback"

    def test_agent_error_fallback(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test fallback when agent has an error."""
        monkeypatch.chdir(tmp_path)

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    with patch('devflow.git.pr_template._fill_template_fallback') as mock_fallback:
                        mock_agent = Mock()
                        mock_agent.generate_text.side_effect = RuntimeError("Unexpected error")
                        mock_create.return_value = mock_agent
                        mock_fallback.return_value = "Filled via fallback"

                        mock_loader = Mock()
                        mock_loader.config_file.exists.return_value = False
                        mock_config_loader_class.return_value = mock_loader

                        result = fill_pr_template_with_ai(
                            sample_template,
                            mock_session,
                            tmp_path,
                            git_context
                        )

                        assert result == "Filled via fallback"

    def test_agent_returns_none_fallback_to_api(
        self,
        mock_session,
        sample_template,
        filled_sample_template,
        git_context,
        tmp_path,
        monkeypatch,
    ):
        """Test API fallback when agent returns None."""
        monkeypatch.chdir(tmp_path)

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch("devflow.agent.create_agent_client") as mock_create:
                    with patch(
                        'devflow.git.pr_template._fill_template_with_api'
                    ) as mock_api:
                        mock_agent = Mock()
                        mock_agent.generate_text.return_value = None
                        mock_create.return_value = mock_agent
                        mock_api.return_value = filled_sample_template

                        mock_loader = Mock()
                        mock_loader.config_file.exists.return_value = False
                        mock_config_loader_class.return_value = mock_loader

                        result = fill_pr_template_with_ai(
                            sample_template,
                            mock_session,
                            tmp_path,
                            git_context
                        )

                        assert result == filled_sample_template.strip()
                        mock_api.assert_called_once()

    def test_agent_generate_text_called(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test that agent's generate_text is called for template filling."""
        monkeypatch.chdir(tmp_path)

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = "Filled template"
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = False
                    mock_config_loader_class.return_value = mock_loader

                    fill_pr_template_with_ai(
                        sample_template,
                        mock_session,
                        tmp_path,
                        git_context
                    )

                    mock_agent.generate_text.assert_called_once()

    def test_session_without_issue_key(self, sample_template, git_context, tmp_path, monkeypatch):
        """Test template filling when session has no issue key."""
        monkeypatch.chdir(tmp_path)

        session_no_issue = Mock()
        session_no_issue.issue_key = None
        session_no_issue.issue_tracker = None
        session_no_issue.goal = "Refactoring work"
        session_no_issue.active_conversation = None
        session_no_issue.agent_backend = "claude"

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch("devflow.agent.create_agent_client") as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = "Filled template"
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = False
                    mock_config_loader_class.return_value = mock_loader

                    result = fill_pr_template_with_ai(
                        sample_template,
                        session_no_issue,
                        tmp_path,
                        git_context
                    )

                    assert "## Description" in result
                    assert "Refactoring work" in result
                    assert "Issue: N/A" in result
                    mock_agent.generate_text.assert_called_once()

    def test_session_without_active_conversation(self, mock_session, sample_template, git_context, tmp_path, monkeypatch):
        """Test template filling when session has no active conversation."""
        monkeypatch.chdir(tmp_path)

        mock_session.active_conversation = None

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch("devflow.agent.create_agent_client") as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = "Filled template"
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = False
                    mock_config_loader_class.return_value = mock_loader

                    result = fill_pr_template_with_ai(
                        sample_template,
                        mock_session,
                        tmp_path,
                        git_context
                    )

                    assert "## Description" in result
                    assert "Add user authentication feature" in result

    def test_many_changed_files_truncation(self, mock_session, sample_template, tmp_path, monkeypatch):
        """Test that long file lists are truncated in context."""
        monkeypatch.chdir(tmp_path)

        # Create context with >30 files
        many_files = [f"file_{i}.py" for i in range(50)]
        git_context_many = {
            'commit_log': "Many changes",
            'changed_files': many_files,
            'base_branch': "main",
            'current_branch': "feature/big-change"
        }

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            with patch('devflow.git.pr_template.subprocess.run') as mock_run:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = "Filled template"
                mock_run.return_value = mock_result

                mock_loader = Mock()
                mock_loader.config_file.exists.return_value = False
                mock_config_loader_class.return_value = mock_loader

                result = fill_pr_template_with_ai(
                    sample_template,
                    mock_session,
                    tmp_path,
                    git_context_many
                )

                # Check that subprocess was called with truncation message
                call_args = mock_run.call_args
                prompt_input = call_args.kwargs['input']
                assert "and 20 more files" in prompt_input


class TestFillTemplateWithApi:
    """Tests for _fill_template_with_api function."""

    def test_successful_api_call(self, sample_template, monkeypatch):
        """Test successful API template filling."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")

        # Patch anthropic module import
        mock_anthropic_module = Mock()
        with patch.dict('sys.modules', {'anthropic': mock_anthropic_module}):
            with patch.object(mock_anthropic_module, 'Anthropic') as mock_anthropic_class:
                mock_client = Mock()
                mock_message = Mock()
                mock_content = Mock()
                mock_content.text = "Filled template via API"
                mock_message.content = [mock_content]
                mock_client.messages.create.return_value = mock_message
                mock_anthropic_class.return_value = mock_client

                result = _fill_template_with_api("Test prompt")

                assert result == "Filled template via API"
                mock_client.messages.create.assert_called_once()

    def test_api_no_api_key(self, sample_template, monkeypatch):
        """Test API filling fails when ANTHROPIC_API_KEY is not set."""
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY not set"):
            _fill_template_with_api("Test prompt")

    def test_api_call_with_code_fences(self, sample_template, monkeypatch):
        """Test that API output code fences are cleaned."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")

        api_output_with_fences = """```markdown
## Description
Test content
```"""

        mock_anthropic_module = Mock()
        with patch.dict('sys.modules', {'anthropic': mock_anthropic_module}):
            with patch.object(mock_anthropic_module, 'Anthropic') as mock_anthropic_class:
                mock_client = Mock()
                mock_message = Mock()
                mock_content = Mock()
                mock_content.text = api_output_with_fences
                mock_message.content = [mock_content]
                mock_client.messages.create.return_value = mock_message
                mock_anthropic_class.return_value = mock_client

                result = _fill_template_with_api("Test prompt")

                # Code fences should be removed
                assert not result.startswith("```")
                assert not result.endswith("```")
                assert "## Description" in result

    def test_api_call_no_content(self, sample_template, monkeypatch):
        """Test API filling fails when response has no content."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")

        mock_anthropic_module = Mock()
        with patch.dict('sys.modules', {'anthropic': mock_anthropic_module}):
            with patch.object(mock_anthropic_module, 'Anthropic') as mock_anthropic_class:
                mock_client = Mock()
                mock_message = Mock()
                mock_message.content = []
                mock_client.messages.create.return_value = mock_message
                mock_anthropic_class.return_value = mock_client

                with pytest.raises(RuntimeError, match="No content in API response"):
                    _fill_template_with_api("Test prompt")

    def test_api_call_exception(self, sample_template, monkeypatch):
        """Test API filling handles exceptions properly."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")

        mock_anthropic_module = Mock()
        with patch.dict('sys.modules', {'anthropic': mock_anthropic_module}):
            with patch.object(mock_anthropic_module, 'Anthropic') as mock_anthropic_class:
                mock_client = Mock()
                mock_client.messages.create.side_effect = Exception("Network error")
                mock_anthropic_class.return_value = mock_client

                with pytest.raises(RuntimeError, match="API template filling failed"):
                    _fill_template_with_api("Test prompt")


class TestFillTemplateFallback:
    """Tests for _fill_template_fallback function."""

    def test_fallback_with_issue_key(self, mock_session, sample_template):
        """Test fallback template filling with JIRA issue key."""
        git_context = {
            'commit_log': "feat: Add feature",
            'changed_files': ["file.py"],
            'base_branch': "main"
        }

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_config = Mock()
            mock_config.jira.url = "https://jira.example.com"
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = True
            mock_loader.load_config.return_value = mock_config
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(sample_template, mock_session, git_context)

            # Should replace PROJ-NNNN with actual issue key
            assert "PROJ-12345" in result
            assert "PROJ-NNNN" not in result
            assert "https://jira.example.com/browse/PROJ-12345" in result
            assert "Add user authentication feature" in result
            assert "Assisted-by: Claude" in result

    def test_fallback_without_issue_key(self, sample_template):
        """Test fallback template filling without JIRA issue key."""
        session_no_issue = Mock()
        session_no_issue.issue_key = None
        session_no_issue.issue_tracker = "jira"
        session_no_issue.goal = "General improvements"

        git_context = {
            'commit_log': "Refactor code",
            'changed_files': ["file.py"]
        }

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(sample_template, session_no_issue, git_context)

            # Should still fill description with goal
            assert "General improvements" in result
            assert "Assisted-by: Claude" in result

    def test_fallback_without_jira_config(self, mock_session, sample_template):
        """Test fallback when JIRA config is not available."""
        git_context = {
            'commit_log': "feat: Add feature",
            'changed_files': ["file.py"]
        }

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(sample_template, mock_session, git_context)

            # Should still replace issue key
            assert "PROJ-12345" in result
            assert "Add user authentication feature" in result

    def test_fallback_jira_key_pattern_variations(self, sample_template):
        """Test fallback handles various JIRA key patterns."""
        # Template with different JIRA patterns
        template_variations = """
        JIRA-1234
        jira-key
        PROJ-NNNN
        """

        session = Mock()
        session.issue_key = "PROJ-999"
        session.issue_tracker = "jira"
        session.goal = "Fix bug"

        git_context = {}

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(template_variations, session, git_context)

            # Should replace various patterns
            assert "PROJ-999" in result

    def test_fallback_with_github_issue_key(self):
        """Test fallback with GitHub issue key format (owner/repo#123)."""
        template = """Jira Issue: <PROJ-NNNN>

## Description
<!-- Describe what this PR does -->

Assisted-by: <name of code assistant>

## Testing
### Steps to test
1. Pull down the PR
2. ...
3. ...
"""
        session = Mock()
        session.issue_key = "owner/project#860"
        session.issue_tracker = "github"
        session.goal = "Add path-file parameter types"

        git_context = {
            'changed_files': ["src/plugins/tray.py", "tests/test_tray.py"],
        }

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(template, session, git_context)

            # Should replace Jira Issue link with GitHub URL
            assert "https://github.com/owner/project/issues/860" in result
            # Should replace Assisted-by placeholder
            assert "Assisted-by: Claude" in result
            assert "<name of code assistant>" not in result
            # Should fill description
            assert "Add path-file parameter types" in result
            # Should replace generic test steps
            assert "2. ..." not in result

    def test_fallback_assisted_by_replacement(self, mock_session):
        """Test fallback replaces Assisted-by placeholder patterns."""
        template = """Assisted-by: <name of code assistant>
<!-- If you use any AI tool -->
Assisted-by: <!-- Who helped -->
"""
        git_context = {}

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(template, mock_session, git_context)

            assert "<name of code assistant>" not in result
            assert "<!-- Who helped -->" not in result
            assert result.count("Assisted-by: Claude") >= 1

    def test_fallback_removes_instructional_comments(self, mock_session):
        """Test fallback removes standalone HTML comment instructions."""
        template = """## Description
<!-- Describe what this PR does -->
Some real content

<!-- This is an instruction that should be removed -->
More content
"""
        git_context = {}

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(template, mock_session, git_context)

            assert "<!-- This is an instruction that should be removed -->" not in result
            assert "More content" in result

    def test_fallback_jira_url_no_double_slash(self, mock_session):
        """Test fallback doesn't produce double slashes in JIRA URL."""
        template = """Jira Issue: <PROJ-NNNN>"""

        git_context = {}

        with patch('devflow.git.pr_template.ConfigLoader') as mock_config_loader_class:
            mock_config = Mock()
            mock_config.jira.url = "https://jira.example.com/"  # trailing slash
            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = True
            mock_loader.load_config.return_value = mock_config
            mock_config_loader_class.return_value = mock_loader

            result = _fill_template_fallback(template, mock_session, git_context)

            assert "https://jira.example.com/browse/PROJ-12345" in result
            assert "//browse" not in result

    def test_fallback_populates_structured_template(self, structured_template):
        """Fallback should replace every applicable structured-template placeholder."""
        session = Mock()
        session.issue_key = "owner/repo#42"
        session.issue_tracker = "github"
        session.goal = "Fix the broken parser"

        git_context = {
            "commit_log": "fix: handle malformed input",
            "changed_files": ["src/parser.py", "tests/test_parser.py"],
            "commands_run": [{"command": "pytest tests/test_parser.py", "exit_code": 0}],
        }

        result = _fill_template_fallback(
            structured_template,
            session,
            git_context,
            agent_display_name="OpenCode",
        )

        assert "Closes owner/repo#42" in result
        assert "https://github.com/owner/repo/issues/42" in result
        assert "Fix the broken parser" in result
        assert "- [x] Bug fix" in result
        assert "- [x] This change has no security impact." in result
        assert "- [x] Tests added or updated where needed." in result
        assert "- [x] Related tests pass locally." in result
        assert "pytest tests/test_parser.py (exit code: 0)" in result
        assert "Assisted-by: OpenCode" in result
        assert "<!--" not in result
        assert "Select exactly one" not in result
        assert "Include relevant" not in result
        assert "# Record command evidence here" not in result

    def test_incomplete_ai_output_uses_structured_fallback(
        self, structured_template, tmp_path, monkeypatch
    ):
        """A successful AI call returning a skeleton must not be submitted unchanged."""
        monkeypatch.chdir(tmp_path)
        session = Mock()
        session.issue_key = "owner/repo#42"
        session.issue_tracker = "github"
        session.goal = "Fix the broken parser"
        session.agent_backend = "claude"
        session.model_profile = None
        session.active_conversation = None

        git_context = {
            "commit_log": "fix: handle malformed input",
            "changed_files": ["src/parser.py", "tests/test_parser.py"],
        }

        with patch("devflow.git.pr_template.ConfigLoader") as mock_config_loader_class:
            with patch("devflow.agent.factory.resolve_agent_backend", return_value="claude"):
                with patch("devflow.agent.create_agent_client") as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = structured_template
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    mock_loader = Mock()
                    mock_loader.config_file.exists.return_value = False
                    mock_config_loader_class.return_value = mock_loader

                    result = fill_pr_template_with_ai(
                        structured_template,
                        session,
                        tmp_path,
                        git_context,
                    )

        assert "Fix the broken parser" in result
        assert "- [x] Bug fix" in result
        assert "<!--" not in result
        assert "# Record command evidence here" not in result
        mock_agent.generate_text.assert_called_once()

    def test_headingless_ai_output_uses_structured_fallback(
        self, structured_template, tmp_path, monkeypatch
    ):
        """A one-line AI response must not replace a multi-section template."""
        monkeypatch.chdir(tmp_path)
        session = Mock()
        session.issue_key = "owner/repo#42"
        session.issue_tracker = "github"
        session.goal = "Fix the broken parser"
        session.agent_backend = "claude"
        session.model_profile = None
        session.active_conversation = None

        git_context = {
            "commit_log": "fix: handle malformed input",
            "changed_files": ["src/parser.py", "tests/test_parser.py"],
        }

        with (
            patch("devflow.git.pr_template.ConfigLoader") as mock_config_loader_class,
            patch("devflow.agent.factory.resolve_agent_backend", return_value="claude"),
            patch("devflow.agent.create_agent_client") as mock_create,
        ):
            mock_agent = Mock()
            mock_agent.generate_text.return_value = (
                "Test command evidence was not captured."
            )
            mock_agent.get_agent_name.return_value = "claude"
            mock_create.return_value = mock_agent

            mock_loader = Mock()
            mock_loader.config_file.exists.return_value = False
            mock_config_loader_class.return_value = mock_loader

            result = fill_pr_template_with_ai(
                structured_template,
                session,
                tmp_path,
                git_context,
            )

        assert result != "Test command evidence was not captured."
        assert "## Description" in result
        assert "## Related issue (if applicable)" in result
        assert "## Security impact" in result
        assert "## Testing" in result
        assert "## Commands run" in result
        assert "Fix the broken parser" in result
        assert "<!--" not in result
        mock_agent.generate_text.assert_called_once()

    def test_headingless_response_remains_valid_without_template_sections(self):
        """Short generated text remains supported when the template has no headings."""
        assert not _template_needs_fallback("Describe the change", "A short summary.")


class TestBackendDetectionInTemplates:
    """Tests for issue #541: PR templates must use get_issue_tracker_backend()
    instead of defaulting to 'jira' when session.issue_tracker is None."""

    def test_ai_filling_github_session_no_jira_label(self, sample_template, git_context, tmp_path, monkeypatch):
        """GitHub session should produce 'GitHub Issue:' context, not 'JIRA Issue:'."""
        monkeypatch.chdir(tmp_path)

        session = Mock()
        session.issue_key = "owner/repo#42"
        session.issue_tracker = None
        session.goal = "Fix login page"
        session.agent_backend = "claude"
        conversation = Mock()
        conversation.branch = "fix/login"
        session.active_conversation = conversation

        with patch('devflow.git.pr_template.ConfigLoader') as mock_cls:
            mock_config = Mock()
            mock_config.jira.url = "https://jira.example.com"
            loader = Mock()
            loader.config_file.exists.return_value = True
            loader.load_config.return_value = mock_config
            mock_cls.return_value = loader

            with patch('devflow.agent.factory.resolve_agent_backend', return_value="claude"):
                with patch('devflow.agent.create_agent_client') as mock_create:
                    mock_agent = Mock()
                    mock_agent.generate_text.return_value = "## Description\nFixed login page\n"
                    mock_agent.get_agent_name.return_value = "claude"
                    mock_create.return_value = mock_agent

                    fill_pr_template_with_ai(sample_template, session, tmp_path, git_context)

                    prompt_text = mock_agent.generate_text.call_args[0][0]
                    assert "GitHub Issue: owner/repo#42" in prompt_text
                    assert "JIRA Issue:" not in prompt_text

    def test_fallback_filling_github_session_no_jira_url(self):
        """Fallback for GitHub session should not inject JIRA URL."""
        session = Mock()
        session.issue_key = "owner/repo#99"
        session.issue_tracker = None
        session.goal = "Add dark mode"

        template = """## Description\n<!-- desc -->\nJira Issue: <PROJ-NNNN>\n"""

        with patch('devflow.git.pr_template.ConfigLoader') as mock_cls:
            mock_config = Mock()
            mock_config.jira.url = "https://jira.example.com"
            loader = Mock()
            loader.config_file.exists.return_value = True
            loader.load_config.return_value = mock_config
            mock_cls.return_value = loader

            result = _fill_template_fallback(template, session, {})

        assert "https://github.com/owner/repo/issues/99" in result
        assert "jira.example.com/browse/" not in result

    def test_fallback_filling_jira_session_still_works(self):
        """JIRA sessions should still get JIRA URL — no regression."""
        session = Mock()
        session.issue_key = "PROJ-12345"
        session.issue_tracker = "jira"
        session.goal = "Fix bug"

        template = """Jira Issue: <PROJ-NNNN>"""

        result = _fill_template_fallback(
            template, session, {},
            jira_url="https://jira.example.com"
        )

        assert "https://jira.example.com/browse/PROJ-12345" in result

    def test_fallback_filling_github_session_with_explicit_tracker(self):
        """Explicit issue_tracker='github' should work same as pattern-detected."""
        session = Mock()
        session.issue_key = "owner/repo#77"
        session.issue_tracker = "github"
        session.goal = "Add feature"

        template = """Jira Issue: <PROJ-NNNN>"""

        result = _fill_template_fallback(
            template, session, {},
            jira_url="https://jira.example.com"
        )

        assert "https://github.com/owner/repo/issues/77" in result
        assert "jira.example.com" not in result


@pytest.fixture
def classification_session(mock_session):
    """Isolate classification evidence from identifiers and mock attributes."""
    mock_session.issue_key = "ProductSecurity/project#42"
    mock_session.issue_tracker = "github"
    mock_session.issue_metadata = {}
    mock_session.model_profile = None
    mock_session.active_conversation = None
    return mock_session


class TestPrClassification:
    """Regression coverage for evidence-based, order-independent selections."""

    @pytest.mark.parametrize("reverse", [False, True])
    @pytest.mark.parametrize(
        "goal,commit,expected",
        [
            (
                "feat: add Resources submenu",
                "feat(tray): add Resources menu",
                "New feature",
            ),
            (
                "[Feature] Add publishing support",
                "feat: publish documents",
                "New feature",
            ),
            ("Fix broken parsing", "fix(parser): handle malformed input", "Bug fix"),
            (
                "Update documentation",
                "docs: explain configuration",
                "Documentation or workflow change",
            ),
            (
                "Update build workflow",
                "ci: update test matrix",
                "Documentation or workflow change",
            ),
            (
                "Refactor the renderer",
                "refactor: simplify rendering",
                "Refactoring or maintenance",
            ),
            (
                "Maintain dependencies",
                "chore: update dependencies",
                "Refactoring or maintenance",
            ),
            (
                "Fix credential exposure",
                "fix: redact secrets",
                "Security fix or detection change",
            ),
            (
                "Add permission validation",
                "feat: restrict access",
                "Security fix or detection change",
            ),
            (
                "Add security detection",
                "feat: detect vulnerabilities",
                "Security fix or detection change",
            ),
            (
                "Add prefix and suffix support",
                "feat: add prefix options",
                "New feature",
            ),
            ("Add error reporting feature", "feat: add error reports", "New feature"),
            ("Add workflow editor", "feat: add workflow editor", "New feature"),
            ("Add a non-security feature", "feat: add menu", "New feature"),
            ("Add menu; no security impact", "feat: add menu", "New feature"),
            (
                "Fix CVE-2026-12345",
                "fix: address CVE-2026-12345",
                "Security fix or detection change",
            ),
        ],
    )
    def test_supported_categories(
        self,
        structured_template,
        classification_session,
        goal,
        commit,
        expected,
        reverse,
    ):
        """Whole category labels must not collide through shared words."""
        classification_session.goal = f"ProductSecurity/project#42: {goal}"
        if reverse:
            labels = [
                "Bug fix",
                "New feature",
                "Security fix or detection change",
                "Documentation or workflow change",
                "Refactoring or maintenance",
            ]
            original = "\n".join(f"- [ ] {label}" for label in labels)
            structured_template = structured_template.replace(
                original, "\n".join(f"- [ ] {label}" for label in reversed(labels))
            )
            structured_template = structured_template.replace(
                "- [ ] This change has no security impact.\n"
                "- [ ] This change affects security behavior; describe the impact below.",
                "- [ ] This change affects security behavior; describe the impact below.\n"
                "- [ ] This change has no security impact.",
            )

        result = _fill_template_fallback(
            structured_template,
            classification_session,
            {"commit_log": commit, "changed_files": ["docs/security/fix.py"]},
            jira_url="",
        )

        category = result.split("## Type of change\n", 1)[1].split("## Security impact", 1)[0]
        assert f"- [x] {expected}" in category
        assert category.count("[x]") == 1
        security = result.split("## Security impact\n", 1)[1].split("## Testing", 1)[0]
        if expected == "Security fix or detection change":
            assert "- [x] This change affects security behavior" in security
            assert "- [ ] This change has no security impact." in security
            assert "Security behavior is implicated" in security
        else:
            assert "- [x] This change has no security impact." in security
            assert "Security behavior is implicated" not in security

    @pytest.mark.parametrize(
        "goal",
        [
            "security/project#42: Add Resources submenu",
            "ProductSecurity/project#42: Add Resources submenu",
            "Add Resources submenu https://security.example.com/fix/workflow",
            "Add Resources submenu (security/project)",
            "feat: add SECURITY.md",
            "feat: add credential.py",
            "feat: add C:\\security\\menu.py",
        ],
    )
    def test_identifiers_and_urls_are_not_evidence(
        self, classification_session, structured_template, goal
    ):
        """Repository names, URLs, and changed paths cannot classify a feature."""
        classification_session.goal = goal
        classification_session.issue_metadata = {
            "summary": "Add Resources submenu",
            "description": "See https://security.example.com/bug/workflow for context.",
        }
        result = _fill_template_fallback(
            structured_template,
            classification_session,
            {"changed_files": ["security/fixes/workflow.py", "docs/README.md"]},
            jira_url="",
        )
        assert "- [x] New feature" in result
        assert "- [x] Bug fix" not in result
        assert "- [x] This change has no security impact." in result

    @pytest.mark.parametrize(
        "goal",
        [
            "Adjust prefix and suffix",
            "Update behavior",
            "",
            "Fix and refactor rendering",
        ],
    )
    def test_insufficient_or_ambiguous_evidence_is_unresolved(self, classification_session, goal):
        """Unclear intent must not default to a feature or the first checkbox."""
        classification_session.goal = goal
        template = "## Type of change\n- [ ] Bug fix\n- [ ] New feature\n- [ ] Refactoring or maintenance\n"
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert "[x]" not in result
        assert "classification is unresolved" in result

    @pytest.mark.parametrize(
        "labels",
        [
            ["Option A", "Option B"],
            ["Bug fix or new feature", "Other"],
            ["New feature", "Feature"],
            ["New feature (or bug fix)", "Other"],
            ["New feature (Bug fix)", "Other"],
            ["New feature; or bug fix", "Other"],
        ],
    )
    def test_unknown_or_ambiguous_labels_are_unresolved(self, classification_session, labels):
        """No option is selected when labels have no unique category match."""
        classification_session.goal = "feat: add Resources menu"
        template = "## Type of change\n" + "\n".join(f"- [ ] {label}" for label in labels)
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert "[x]" not in result
        assert "classification is unresolved" in result

    @pytest.mark.parametrize(
        "goal,label",
        [
            ("fix: correct parsing", "**Bug fix** (corrects existing behavior)"),
            ("feat: add menu", "Enhancement"),
            ("docs: update guide", "Documentation"),
            ("refactor: simplify renderer", "Maintenance"),
            ("fix: prevent credential exposure", "Security fix"),
        ],
    )
    def test_explicit_category_aliases(self, classification_session, goal, label):
        """Known aliases and ordinary Markdown formatting remain supported."""
        classification_session.goal = goal
        template = f"## Type of change\n- [ ] Other\n- [ ] {label}\n"
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert f"- [x] {label}" in result
        assert "- [x] Other" not in result

    def test_intentional_selections_are_preserved(
        self, classification_session, structured_template
    ):
        """Fallback preserves existing selections even when inferred intent differs."""
        classification_session.goal = "feat: add menu"
        template = structured_template.replace("- [ ] Bug fix", "- [x] Bug fix")
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert "- [x] Bug fix" in result
        assert "- [ ] New feature" in result
        assert "classification is unresolved" in result

    def test_conflicting_preselections_require_review(self, classification_session):
        """Conflicting checkmarks are preserved but cannot pass as a resolved choice."""
        classification_session.goal = "feat: add menu"
        template = "## Type of change\n- [x] Bug fix\n- [x] New feature\n"
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert result.count("[x]") == 2
        assert "classification is unresolved" in result

    @pytest.mark.parametrize("preselected", [False, True])
    def test_security_uncertainty_does_not_claim_no_impact(
        self, classification_session, preselected
    ):
        """Unknown labels and conflicting existing choices need explicit review."""
        classification_session.goal = "fix: prevent credential exposure"
        label = "This change has no security impact." if preselected else "Option A"
        mark = "x" if preselected else " "
        template = f"## Security impact\n- [{mark}] {label}\n- [ ] Other\n"
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert f"- [{mark}] {label}" in result
        assert "Security-impact assessment is unresolved" in result
        assert "No security behavior change" not in result

    def test_unknown_evidence_leaves_security_unresolved(self, classification_session):
        """Absence of any classifiable context does not establish no impact."""
        classification_session.goal = ""
        template = (
            "## Security impact\n- [ ] This change has no security impact.\n"
            "- [ ] This change affects security behavior; describe the impact below.\n"
        )
        result = _fill_template_fallback(template, classification_session, {}, jira_url="")
        assert "[x]" not in result
        assert "Security-impact assessment is unresolved" in result

    @pytest.mark.parametrize("body", ["", "- [x] Option A\n- [ ] Other"])
    def test_unknown_security_assessment_never_claims_no_impact(self, classification_session, body):
        """Unknown checked labels and prose-only sections remain explicitly unresolved."""
        classification_session.goal = ""
        result = _fill_template_fallback(
            f"## Security impact\n{body}", classification_session, {}, jira_url=""
        )
        assert "Security-impact assessment is unresolved" in result
        assert "No security behavior change" not in result
        if body:
            assert "- [x] Option A" in result


class TestCheckboxOnlyAiOutput:
    """Checkbox selections count as completion, not empty template guidance."""

    @pytest.mark.parametrize("status", ["- [x] New feature", "Not applicable", "Not verified"])
    def test_completed_checkbox_section_is_accepted(self, status):
        """A checked item or explicit status can complete a checkbox-only section."""
        template = (
            "## Description\n<!-- Describe -->\n## Type of change\n- [ ] Bug fix\n- [ ] New feature"
        )
        response = f"## Description\nAdds a menu.\n## Type of change\n{status}"
        assert not _template_needs_fallback(template, response)

    def test_unselected_checkbox_section_still_needs_fallback(self):
        """Accepting selected options must not accept unchanged defaults."""
        template = "## Type of change\n- [ ] Bug fix\n- [ ] New feature"
        assert _template_needs_fallback(template, template)

    @pytest.mark.parametrize("mark", ["x", "X"])
    def test_preselected_checkbox_template_is_accepted(self, mark):
        """Existing selections can complete checkbox-only sections too."""
        template = f"## Description\n<!-- Describe -->\n## Type of change\n- [{mark}] New feature"
        response = template.replace("<!-- Describe -->", "Adds a menu.")
        assert not _template_needs_fallback(template, response)

    @pytest.mark.parametrize("source", ["agent", "api"])
    @pytest.mark.parametrize("complete", [False, True])
    def test_structured_ai_output_and_messages(
        self,
        classification_session,
        structured_template,
        tmp_path,
        capsys,
        source,
        complete,
    ):
        """Only accepted AI output gets an AI-success message, on either route."""
        classification_session.goal = "feat: add Resources menu"
        response = """## Description
Adds a Resources menu.
## Related issue (if applicable)
Closes owner/project#42
## Type of change
- [ ] Bug fix
- [x] New feature
- [ ] Security fix or detection change
- [ ] Documentation or workflow change
- [ ] Refactoring or maintenance
## Security impact
- [x] This change has no security impact.
- [ ] This change affects security behavior; describe the impact below.
## Testing
Not verified.
## Commands run
Not captured.
## Checklist
Not verified.
Assisted-by: Claude
"""
        if not complete:
            response = structured_template
        with (
            patch("devflow.git.pr_template.ConfigLoader") as loader,
            patch("devflow.agent.create_agent_client") as create,
            patch("devflow.git.pr_template._fill_template_with_api", return_value=response),
        ):
            loader.return_value.config_file.exists.return_value = False
            create.return_value.generate_text.return_value = response if source == "agent" else None
            create.return_value.get_agent_name.return_value = "Claude"
            result = fill_pr_template_with_ai(
                structured_template, classification_session, tmp_path, {}
            )
        output = capsys.readouterr().out
        assert "- [x] New feature" in result
        if complete:
            assert result == response.strip()
            assert "Template filled using AI" in output
            assert "deterministic" not in output
        else:
            assert "deterministic" in output
            assert "Template filled using AI" not in output

    @pytest.mark.parametrize(
        "failure", ["incomplete", "error", "timeout", "api_error", "missing_agent"]
    )
    @pytest.mark.parametrize("security", [False, True])
    def test_feature_and_security_classification_through_fallback_routes(
        self, classification_session, structured_template, tmp_path, failure, security
    ):
        """All failed/incomplete AI routes use the same correct classification."""
        goal = "Add permission validation" if security else "Add Resources menu"
        classification_session.goal = f"ProductSecurity/project#42: {goal}"
        with (
            patch("devflow.git.pr_template.ConfigLoader") as loader,
            patch("devflow.agent.create_agent_client") as create,
            patch(
                "devflow.git.pr_template._fill_template_with_api",
                side_effect=RuntimeError("API unavailable"),
            ),
        ):
            loader.return_value.config_file.exists.return_value = False
            agent = create.return_value
            if failure == "error":
                agent.generate_text.side_effect = RuntimeError("Unavailable")
            elif failure == "timeout":
                agent.generate_text.side_effect = subprocess.TimeoutExpired("agent", 45)
            elif failure == "missing_agent":
                agent.generate_text.side_effect = FileNotFoundError("Unavailable")
            else:
                agent.generate_text.return_value = (
                    structured_template if failure == "incomplete" else None
                )
            result = fill_pr_template_with_ai(
                structured_template,
                classification_session,
                tmp_path,
                {"commit_log": f"feat: {goal}", "changed_files": ["src/tray.py"]},
            )
        expected = "Security fix or detection change" if security else "New feature"
        assert f"- [x] {expected}" in result
        assert "- [x] Bug fix" not in result
        if security:
            assert "- [x] This change has no security impact." not in result
            assert "- [x] This change affects security behavior" in result
