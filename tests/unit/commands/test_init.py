"""Unit tests for init.py command.

Tests verify:
- Non-interactive mode initialization
- Directory structure creation
- Template rendering and file generation
- README.md creation
- .gitignore updates
- Error handling (template not found, existing files)
- Force flag behavior
"""

import re
import shlex
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from sbkube.cli import main
from sbkube.commands.init import InitCommand, cmd
from sbkube.utils.app_dir_resolver import resolve_app_dirs
from sbkube.utils.common_options import resolve_command_paths
from sbkube.utils.file_loader import load_config_file
from sbkube.utils.target_resolver import resolve_target


class TestInitNonInteractiveBasic:
    """Test non-interactive initialization with defaults."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_non_interactive_success(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test successful non-interactive init creates basic structure."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-project",
            interactive=False,
        )
        command.execute()

        # Assert - Directory structure created
        assert (tmp_path / "config").is_dir()
        assert (tmp_path / "values").is_dir()
        assert (tmp_path / "manifests").is_dir()

        # README.md created
        readme = tmp_path / "README.md"
        assert readme.exists()
        readme_content = readme.read_text()
        assert "test-project" in readme_content
        assert "SBKube" in readme_content

        # .gitignore updated
        gitignore = tmp_path / ".gitignore"
        assert gitignore.exists()
        gitignore_content = gitignore.read_text()
        assert ".sbkube/" in gitignore_content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_non_interactive_default_project_name(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test non-interactive init uses directory name as default project name."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name=None,  # Should use tmp_path.name
            interactive=False,
        )
        command.execute()

        # Assert
        readme = tmp_path / "README.md"
        assert readme.exists()
        readme_content = readme.read_text()
        # Project name should be directory name
        assert tmp_path.name in readme_content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_creates_config_files(self, mock_contexts, tmp_path: Path) -> None:
        """Test init creates unified sbkube.yaml by default."""
        # Arrange
        mock_contexts.return_value = (["minikube"], "minikube")

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="myapp",
            interactive=False,
        )
        command.execute()

        # Assert
        unified_file = tmp_path / "sbkube.yaml"
        assert unified_file.exists()

        # Check sbkube.yaml content
        unified_content = unified_file.read_text()
        assert "apiVersion: sbkube/v1" in unified_content
        assert "settings:" in unified_content
        assert "apps:" in unified_content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_creates_legacy_config_files_when_requested(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init creates legacy config files with config_format=legacy."""
        mock_contexts.return_value = (["minikube"], "minikube")

        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="myapp",
            interactive=False,
            config_format="legacy",
        )
        command.execute()

        assert (tmp_path / "config" / "config.yaml").exists()
        assert (tmp_path / "config" / "sources.yaml").exists()


class TestInitTemplateVariations:
    """Test different template types."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_with_basic_template(self, mock_contexts, tmp_path: Path) -> None:
        """Test initialization with basic template."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="basic-app",
            interactive=False,
        )
        command.execute()

        # Assert
        assert (tmp_path / "sbkube.yaml").exists()
        assert (tmp_path / "README.md").exists()


class TestInitGitignore:
    """Test .gitignore file creation and updates."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_creates_gitignore_if_missing(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init creates .gitignore if it doesn't exist."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        command.execute()

        # Assert
        gitignore = tmp_path / ".gitignore"
        assert gitignore.exists()
        content = gitignore.read_text()
        assert ".sbkube/" in content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_updates_existing_gitignore(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init appends to existing .gitignore."""
        # Arrange
        mock_contexts.return_value = (["default"], None)
        gitignore = tmp_path / ".gitignore"
        gitignore.write_text("*.pyc\n__pycache__/\n")

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        command.execute()

        # Assert
        content = gitignore.read_text()
        assert "*.pyc" in content  # Original content preserved
        assert ".sbkube/" in content  # New entry added

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_skips_duplicate_gitignore_entry(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init doesn't duplicate .sbkube/ in .gitignore."""
        # Arrange
        mock_contexts.return_value = (["default"], None)
        gitignore = tmp_path / ".gitignore"
        gitignore.write_text("*.pyc\n.sbkube/\n")

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        command.execute()

        # Assert
        content = gitignore.read_text()
        # Should only have one .sbkube/ entry
        assert content.count(".sbkube/") == 1


class TestInitCLICommand:
    """Test CLI command interface."""

    @patch("sbkube.commands.init.InitCommand")
    def test_cli_non_interactive_mode(self, mock_init_class) -> None:
        """Test CLI command in non-interactive mode."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(
                cmd,
                ["--non-interactive", "--name", "testapp", "--template", "basic"],
                obj={},
            )

        # Assert
        assert result.exit_code == 0
        # Verify InitCommand was called with correct parameters (base_dir will be cwd)
        call_args = mock_init_class.call_args[1]
        assert call_args["template_name"] == "basic"
        assert call_args["project_name"] == "testapp"
        assert call_args["interactive"] is False
        assert call_args["config_format"] == "unified"
        mock_command.execute.assert_called_once()

    @patch("sbkube.commands.init.InitCommand")
    def test_cli_default_template(self, mock_init_class) -> None:
        """Test CLI uses basic template by default."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(cmd, ["--non-interactive"], obj={})

        # Assert
        assert result.exit_code == 0
        assert mock_init_class.call_args[1]["template_name"] == "basic"
        assert mock_init_class.call_args[1]["config_format"] == "unified"

    @patch("sbkube.commands.init.InitCommand")
    def test_cli_custom_project_name(self, mock_init_class) -> None:
        """Test CLI with custom project name."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(
                cmd, ["--name", "my-custom-app", "--non-interactive"], obj={}
            )

        # Assert
        assert result.exit_code == 0
        assert mock_init_class.call_args[1]["project_name"] == "my-custom-app"
        assert mock_init_class.call_args[1]["config_format"] == "unified"

    @patch("sbkube.commands.init.InitCommand")
    def test_cli_legacy_config_format(self, mock_init_class) -> None:
        """Test CLI supports legacy config format option."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(
                cmd,
                ["--non-interactive", "--config-format", "legacy"],
                obj={},
            )

        # Assert
        assert result.exit_code == 0
        assert mock_init_class.call_args[1]["config_format"] == "legacy"


class TestInitErrors:
    """Test error handling scenarios."""

    def test_init_with_invalid_template(self, tmp_path: Path) -> None:
        """Test init fails gracefully with invalid template."""
        # Act & Assert
        with pytest.raises(ValueError) as exc_info:
            command = InitCommand(
                base_dir=str(tmp_path),
                template_name="nonexistent-template",
                project_name="test",
                interactive=False,
            )
            command.execute()

        assert "템플릿" in str(exc_info.value) or "template" in str(exc_info.value).lower()

    @pytest.mark.skip(reason="Directory creation failure is hard to test reliably")
    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_directory_creation_failure(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test handling of directory creation errors."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Create a file where we expect a directory
        config_file = tmp_path / "config"
        config_file.write_text("blocking file")

        # Act & Assert
        with pytest.raises((FileExistsError, OSError)):
            command = InitCommand(
                base_dir=str(tmp_path),
                template_name="basic",
                project_name="test",
                interactive=False,
            )
            command.execute()


class TestInitForceFlag:
    """Test force flag behavior."""

    @pytest.mark.skip(reason="File existence check behavior is complex to test")
    @patch("sbkube.commands.init.click.confirm")
    @patch("sbkube.commands.init.InitCommand")
    def test_cli_existing_files_without_force(
        self, mock_init_class, mock_confirm
    ) -> None:
        """Test CLI prompts for confirmation when files exist."""
        # Arrange
        mock_confirm.return_value = False  # User declines overwrite

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            # Create existing config.yaml
            config_dir = Path.cwd() / "config"
            config_dir.mkdir(parents=True)
            (config_dir / "config.yaml").write_text("existing")

            result = runner.invoke(cmd, ["--non-interactive"], obj={})

        # Assert
        assert result.exit_code == 0
        # InitCommand should not be called when user declines
        mock_init_class.assert_not_called()

    @pytest.mark.skip(reason="File existence check behavior is complex to test")
    @patch("sbkube.commands.init.InitCommand")
    def test_cli_force_flag_skips_confirmation(self, mock_init_class) -> None:
        """Test --force flag bypasses file existence check."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            # Create existing config.yaml
            config_dir = Path.cwd() / "config"
            config_dir.mkdir(parents=True)
            (config_dir / "config.yaml").write_text("existing")

            result = runner.invoke(cmd, ["--force", "--non-interactive"], obj={})

        # Assert
        assert result.exit_code == 0
        # InitCommand should be called even with existing files
        mock_init_class.assert_called_once()
        mock_command.execute.assert_called_once()


class TestInitKubeconfigDetection:
    """Test kubeconfig and context detection."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_detects_current_context(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init detects and uses current kubeconfig context."""
        # Arrange
        mock_contexts.return_value = (
            ["dev", "staging", "production"],
            "staging",  # Current context
        )

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        command.execute()

        # Assert
        unified_file = tmp_path / "sbkube.yaml"
        assert unified_file.exists()
        sources_content = unified_file.read_text()
        # Should reference the current context
        assert "context:" in sources_content or "staging" in sources_content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_handles_no_kubeconfig(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test init handles missing kubeconfig gracefully."""
        # Arrange
        mock_contexts.return_value = ([], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        command.execute()

        # Assert - Should still create files with default context
        assert (tmp_path / "sbkube.yaml").exists()


class TestInitTemplateRendering:
    """Test template rendering and error handling."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_template_rendering_missing_file(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test handling of missing template files during rendering."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        # Initialize template_vars first
        command._collect_project_info()

        # Mock template to raise error
        with patch.object(command, "_render_single_template") as mock_render:
            mock_render.side_effect = FileNotFoundError("Template not found")

            # Assert
            with pytest.raises(FileNotFoundError):
                command._render_templates()

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_template_rendering_permission_error(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test handling of permission errors during template rendering."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )
        # Initialize template_vars first
        command._collect_project_info()

        # Mock environment to simulate permission error
        with patch("sbkube.commands.init.Environment") as mock_env_class:
            mock_env = MagicMock()
            mock_env_class.return_value = mock_env
            mock_template = MagicMock()
            mock_env.get_template.return_value = mock_template
            mock_template.render.side_effect = PermissionError("Permission denied")

            # Assert
            with pytest.raises(PermissionError):
                command._render_templates()


class TestInitGitignoreErrors:
    """Test gitignore update error handling."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_gitignore_write_permission_error(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test handling of permission errors when updating .gitignore."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Create read-only .gitignore
        gitignore = tmp_path / ".gitignore"
        gitignore.write_text("*.pyc\n")
        gitignore.chmod(0o444)  # Read-only

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test",
            interactive=False,
        )

        # Should not raise, just log warning
        try:
            command.execute()
        finally:
            # Cleanup: restore write permission
            gitignore.chmod(0o644)

        # Assert - Should still create other files
        assert (tmp_path / "sbkube.yaml").exists()
        assert (tmp_path / "README.md").exists()


class TestInitCLIErrors:
    """Test CLI-level error handling."""

    @patch("sbkube.commands.init.InitCommand")
    def test_cli_command_execution_error(self, mock_init_class) -> None:
        """Test CLI handles command execution errors."""
        # Arrange
        mock_command = MagicMock()
        mock_init_class.return_value = mock_command
        mock_command.execute.side_effect = RuntimeError("Execution failed")

        # Act
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(cmd, ["--non-interactive"], obj={})

        # Assert
        assert result.exit_code == 1
        assert "초기화 실패" in result.output or "Execution failed" in result.output


class TestInitReadmeContent:
    """Test README.md content generation."""

    @patch("sbkube.utils.cli_check.get_available_contexts")
    @patch.object(InitCommand, "_collect_project_info")
    def test_init_readme_without_environments(
        self, mock_collect, mock_contexts, tmp_path: Path
    ) -> None:
        """Test README generation when environments are disabled."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-no-env",
            interactive=False,
        )

        # Mock _collect_project_info to set create_environments=False
        def set_no_env():
            command.template_vars = {
                "project_name": "test-no-env",
                "namespace": "test-no-env",
                "app_name": "test-no-env",
                "app_type": "helm",
                "create_environments": False,  # Disabled
                "use_grafana": True,
                "use_prometheus": False,
                "kubeconfig": "~/.kube/config",
                "kubeconfig_context": "default",
                "cluster": "test-no-env-cluster",
            }

        mock_collect.side_effect = set_no_env
        command.execute()

        # Assert
        readme = tmp_path / "README.md"
        assert readme.exists()
        content = readme.read_text()
        assert "test-no-env" in content
        # Should not mention environment configs
        assert "config-*.yaml" not in content

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_readme_with_environments(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """Test README generation includes environment section."""
        # Arrange
        mock_contexts.return_value = (["default"], None)

        # Act
        command = InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-with-env",
            interactive=False,
            config_format="legacy",
        )
        command.execute()

        # Assert
        readme = tmp_path / "README.md"
        content = readme.read_text()
        assert "test-with-env" in content
        # Should mention environment configs
        assert "config-*.yaml" in content or "환경별 설정" in content

    @pytest.mark.parametrize("config_format", ["unified", "legacy"])
    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_readme_commands_match_generated_project(
        self,
        mock_contexts,
        config_format: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Every README command parses and finds the config that init generated."""
        # Arrange
        mock_contexts.return_value = (["default"], None)
        InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-commands",
            interactive=False,
            config_format=config_format,
        ).execute()
        monkeypatch.chdir(tmp_path)

        # Act
        content = (tmp_path / "README.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```bash\n(.*?)```", content, re.DOTALL)
        commands = [
            shlex.split(line)[1:]
            for block in blocks
            for line in block.splitlines()
            if line.startswith("sbkube ")
        ]

        # Assert
        names = {name for name, *_ in commands}
        assert {"prepare", "build", "template", "deploy"} <= names
        for name, *args in commands:
            # Raises click.UsageError for an unknown option or a missing file.
            params = main.commands[name].make_context(name, list(args)).params
            if name == "apply":
                # apply only accepts the unified config.
                config_path = resolve_target(
                    target=params["target"],
                    config_file=params["config_file"],
                    base_dir=tmp_path,
                ).config_file
            else:
                paths = resolve_command_paths(
                    target=params.get("target"),
                    config_file=params.get("config_file"),
                    base_dir=".",
                    app_config_dir_name=None,
                    config_file_name="config.yaml",
                    sources_file_name="sources.yaml",
                )
                (app_dir,) = resolve_app_dirs(
                    paths.base_dir,
                    paths.app_config_dir_name,
                    paths.config_file_name,
                    paths.sources_file_name,
                )
                config_path = app_dir / paths.config_file_name
            config = load_config_file(config_path)
            if params.get("app_name"):
                assert params["app_name"] in config["apps"]
            if params.get("phase_name"):
                assert params["phase_name"] in config.get("phases", {})

        # A dry run does not pull charts, so each block must prepare first.
        for block in blocks:
            if "--dry-run" in block:
                assert "sbkube prepare" in block.split("--dry-run")[0]

    @pytest.mark.parametrize(
        ("config_format", "expected"),
        [
            (
                "unified",
                [
                    "sbkube prepare -f sbkube.yaml",
                    "sbkube apply -f sbkube.yaml --dry-run",
                    "sbkube apply -f sbkube.yaml",
                ],
            ),
            ("legacy", ["sbkube validate", "sbkube prepare"]),
        ],
    )
    @patch("sbkube.commands.init.logger")
    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_next_steps_match_config_format(
        self,
        mock_contexts,
        mock_logger,
        config_format: str,
        expected: list[str],
        tmp_path: Path,
    ) -> None:
        """Next steps list the commands for the chosen format in a working order."""
        mock_contexts.return_value = (["default"], None)
        InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-steps",
            interactive=False,
            config_format=config_format,
        ).execute()

        messages = [str(call.args[0]) for call in mock_logger.info.call_args_list]
        steps = re.findall(r"^ +\d\. (sbkube [ -~]+)", "\n".join(messages), re.MULTILINE)
        assert [step.split(",")[0] for step in steps] == expected

    @patch("sbkube.utils.cli_check.get_available_contexts")
    def test_init_readme_has_no_dead_relative_links(
        self, mock_contexts, tmp_path: Path
    ) -> None:
        """README links only to files that exist in the generated project."""
        mock_contexts.return_value = (["default"], None)
        InitCommand(
            base_dir=str(tmp_path),
            template_name="basic",
            project_name="test-links",
            interactive=False,
        ).execute()

        content = (tmp_path / "README.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\((?!https?://)([^)]+)\)", content)
        assert [link for link in links if not (tmp_path / link).exists()] == []
