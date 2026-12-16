# Contributing to SBKube

> **Quick Reference**: How to contribute to SBKube
>
> **For Complete Details**: See [Development Guide](docs/04-development/README.md) and
> [Coding Standards](docs/04-development/coding-standards.md)

Thank you for your interest in contributing to SBKube! This document provides essential guidelines for getting started.

______________________________________________________________________

## Quick Start

### Prerequisites

- **Python 3.14+** (required)
- **uv** package manager (recommended)
- **Git**
- **kubectl** (for testing)
- **helm** v3.x (for testing)

### Development Setup

Follow the [development guide](docs/04-development/README.md#ci-%ED%91%9C%EC%A4%80-%EC%A7%84%EC%9E%85%EC%A0%90) for the
locked test environment and the [project metadata](pyproject.toml) for the package version. After activating the
environment, check `sbkube version`.

______________________________________________________________________

## Development Workflow

### 1. Making Changes

Work on a feature branch. Use the
[source change checklist](docs/04-development/README.md#%EC%BD%94%EB%93%9C-%EB%B3%80%EA%B2%BD-%EC%A0%90%EA%B2%80) before
committing.

### 2. Code Quality

See the [quality targets](.make/lint.mk) for checks and optional fixes. Review any changes made by automatic formatting.

**Code quality tools:**

- **ruff**: Linting and formatting
- **mypy**: Static type checking
- **bandit**: Security scanning
- **pytest**: Test framework

### 3. Testing

See the [test guide](docs/04-development/testing.md) for categories and [test targets](.make/test.mk) for commands. Use
a dedicated cluster for end-to-end tests.

**Writing tests:**

- Place unit tests in `tests/unit/`
- Place integration tests in `tests/integration/`
- Use pytest fixtures for common setup
- Mark slow/integration tests: `@pytest.mark.integration`

______________________________________________________________________

## Contribution Guidelines

### Code Style

**Follow existing patterns:**

- **Type hints**: All functions must have type annotations
- **Docstrings**: Public functions need clear docstrings
- **Error handling**: Use specific exceptions, not bare `except`
- **Naming**: `snake_case` for functions/variables, `PascalCase` for classes

**Example:**

```python
def deploy_helm_app(
    app_name: str,
    chart_path: Path,
    namespace: str,
    output: OutputManager,
) -> bool:
    """Deploy a Helm application to Kubernetes.

    Args:
        app_name: Name of the application
        chart_path: Path to Helm chart directory
        namespace: Target Kubernetes namespace
        output: Output manager for user feedback

    Returns:
        True if deployment succeeded, False otherwise

    Raises:
        HelmExecutionError: If Helm command fails
    """
    # Implementation...
```

### Commit Message Format

We follow Conventional Commits:

```
<type>(<scope>): <subject>

<body>

<footer>
```

**Types:**

- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation changes
- `test`: Test additions/changes
- `refactor`: Code refactoring
- `chore`: Build process or auxiliary tool changes

**Example:**

```
feat(commands): add check-updates command for Helm chart version checking

Implements semantic version comparison and interactive config.yaml updates.
Supports --all flag to check all releases and --update-config for
interactive updates.

Closes #123
```

### Pull Request Process

1. **Fork the repository** on GitHub
1. **Create a feature branch** from `master`
1. **Make your changes** with clear commits
1. **Run tests** using the [testing guide](docs/04-development/testing.md)
1. **Push to your fork**: `git push origin feature/my-feature`
1. **Create Pull Request** on GitHub

**PR Requirements:**

- ✅ All tests, lint and type checks pass
- ✅ Documentation updated if needed
- ✅ Changelog entry added (if user-facing)

______________________________________________________________________

## Project Structure

### Key Directories

```
sbkube/
├── cli.py              # CLI entry point
├── commands/           # Command implementations
├── models/             # Pydantic models
├── state/              # SQLAlchemy state management
├── utils/              # Utilities
└── validators/         # Validation logic

tests/
├── unit/               # Unit tests
├── integration/        # Integration tests
└── e2e/                # End-to-end tests

docs/
├── 00-product/         # Product documentation
├── 02-features/        # Feature guides
├── 04-development/     # Development guides
└── ...

examples/               # Example configurations
```

### Important Files

- `pyproject.toml`: Project metadata and dependencies
- `ruff.toml`: Linting configuration
- `Makefile`: Development commands
- `.pre-commit-config.yaml`: Pre-commit hooks

______________________________________________________________________

## Making Specific Contributions

### Adding a New Command

1. Create command file in `sbkube/commands/`
1. Define a Click command; optionally inherit `EnhancedBaseCommand` for its helpers, as `init.py` does (other commands
   may delegate to plain helper classes)
1. Register in `sbkube/cli.py`
1. Add to command categories in `SbkubeGroup`
1. Document in `docs/02-features/commands.md`
1. Write tests in `tests/unit/commands/`

**Example skeleton:**

```python
from sbkube.utils.base_command import EnhancedBaseCommand

class MyCommand(EnhancedBaseCommand):
    def __init__(self, base_dir=".", app_config_dir="config"):
        super().__init__(
            base_dir=base_dir,
            app_config_dir=app_config_dir,
            output_format="human",
        )

    def execute(self) -> int:
        """Execute the command logic."""
        # Implementation...
        return 0
```

### Adding a New App Type

1. Create Pydantic model in `sbkube/models/config_model.py`
1. Add deployer function in `sbkube/commands/deploy.py`
1. Update `deploy_app()` dispatcher
1. Document in `docs/02-features/application-types.md`
1. Add examples in `examples/app-types/`
1. Write comprehensive tests

### Improving Documentation

Documentation is highly valued! Areas to improve:

- Typo fixes and clarifications
- Usage examples
- Troubleshooting guides
- Architecture explanations
- Tutorial additions

**Documentation structure:**

- Root documents (PRODUCT.md, USAGE.md, etc.): High-level overviews
- `docs/` directory: Detailed documentation
- Code comments: Implementation details

______________________________________________________________________

## Development Commands Reference

See the [Makefile](Makefile) for native targets and [CI declaration](dva.yml) for supervised checks. The
[developer guide](docs/04-development/README.md#ci-%ED%91%9C%EC%A4%80-%EC%A7%84%EC%9E%85%EC%A0%90) describes how to
inspect the selected plan.

______________________________________________________________________

## Getting Help

### Communication Channels

- **GitHub Issues**: Bug reports and feature requests
- **GitHub Discussions**: Questions and ideas
- **Pull Requests**: Code contributions

### Reporting Bugs

When reporting bugs, please include:

- SBKube version (`sbkube version`)
- Python version (`python --version`)
- Operating system
- Steps to reproduce
- Expected vs actual behavior
- Relevant logs (use `--verbose`)

**Template:**

````markdown
## Bug Description
[Clear description of the issue]

## Environment
- SBKube version: 0.9.1
- Python version: 3.14.0
- OS: Ubuntu 22.04
- Kubernetes: k3s v1.28.0

## Steps to Reproduce
1. Run `sbkube apply`
2. ...

## Expected Behavior
[What should happen]

## Actual Behavior
[What actually happened]

## Logs
```bash
$ sbkube --verbose apply
[Paste logs here]
````

```

### Requesting Features

Feature requests should include:
- **Use case**: Why is this needed?
- **Proposed solution**: How should it work?
- **Alternatives considered**: Other approaches?
- **Additional context**: Examples, screenshots, etc.

---

## Code of Conduct

### Our Standards

- **Be respectful** and inclusive
- **Provide constructive feedback**
- **Focus on the best for the community**
- **Show empathy** towards others

### Unacceptable Behavior

- Harassment or discriminatory language
- Trolling or insulting comments
- Public or private harassment
- Publishing others' private information

---

## Release Process

(For maintainers)

1. Update version in `pyproject.toml`
2. Update `CHANGELOG.md` with release notes
3. Create git tag: `git tag v0.X.Y`
4. Build package: `uv build`
5. Upload to PyPI: `twine upload dist/*`
6. Create GitHub release with notes

---

## Recognition

Contributors will be acknowledged in:
- CHANGELOG.md release notes
- GitHub contributors page
- Project README (for significant contributions)

---

## License

By contributing to SBKube, you agree that your contributions will be licensed under the MIT License.

---

## Related Documentation

- **Development Guide**: [docs/04-development/README.md](docs/04-development/README.md)
- **Coding Standards**: [docs/04-development/coding-standards.md](docs/04-development/coding-standards.md)
- **Testing Guide**: [docs/04-development/testing.md](docs/04-development/testing.md)
- **Architecture**: [ARCHITECTURE.md](ARCHITECTURE.md)
- **Architecture**: [ARCHITECTURE.md](ARCHITECTURE.md)

---

**Thank you for contributing to SBKube!** 🎉

Your contributions help make Kubernetes deployment automation better for everyone.

---

**Document Version**: 1.0
**Last Updated**: 2025-12-01
**SBKube Version**: [project metadata](pyproject.toml)
```
