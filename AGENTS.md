# AGENTS.md

AI navigation hub for SBKube project. **Always load this file first.**

## Quick Navigation

| Query                  | Primary → Secondary                                                                                                   |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------- |
| **What/Why**           | [PRODUCT.md](PRODUCT.md) → [docs/00-product/](docs/00-product/)                                                       |
| **How/Implementation** | [ARCHITECTURE.md](ARCHITECTURE.md) → [docs/10-modules/sbkube/](docs/10-modules/sbkube/)                               |
| Architecture           | [ARCHITECTURE.md](ARCHITECTURE.md) → [docs/10-modules/sbkube/ARCHITECTURE.md](docs/10-modules/sbkube/ARCHITECTURE.md) |
| Commands               | [docs/02-features/commands.md](docs/02-features/commands.md) → `make help`                                            |
| Config schema          | [docs/03-configuration/config-schema.md](docs/03-configuration/config-schema.md)                                      |
| Migration              | [docs/03-configuration/migration-guide.md](docs/03-configuration/migration-guide.md)                                  |
| Testing                | [docs/04-development/testing.md](docs/04-development/testing.md)                                                      |
| Troubleshooting        | [docs/07-troubleshooting/README.md](docs/07-troubleshooting/README.md)                                                |
| Dev setup              | [docs/04-development/README.md](docs/04-development/README.md)                                                        |
| External AI ref        | [USAGE.md](USAGE.md) + `--format llm`                                                                                 |

**SSOT**: PRODUCT.md (무엇을/왜) + ARCHITECTURE.md (어떻게) → 하위 문서는 상세화만

## 1. Essential Project Info

- **Product**: SBKube - Kubernetes deployment automation CLI (k3s)
- **Tech Stack**: Python 3.14+, Click, Pydantic, SQLAlchemy, Rich
- **Package version**: [project metadata](pyproject.toml)
- **Core Workflow**: `prepare → build → template → deploy` (`sbkube apply -f sbkube.yaml`은 `template`을 뺀
  `prepare → build → deploy`)

```
sbkube/
├── cli.py          # Click entry point
├── commands/       # Command implementations
├── models/         # Pydantic models (config_model, sources_model, unified_config_model)
├── state/          # SQLAlchemy state management
├── utils/          # Utilities (base_command, output_manager, hook_executor)
└── validators/     # Validation logic

tests/              # unit/, integration/, e2e/, performance/
docs/               # Product-First: 00-product/ > 04-development/ > 10-modules/
```

## 2. Development Environment

### Package Management (Critical)

```bash
uv add package_name          # ✅ correct
uv add --group dev pkg       # ✅ dev dependency
uv run pytest tests/         # ✅ run with uv
pip install package_name     # ❌ PROHIBITED
```

### Verification

Use the [CI declaration](dva.yml) and the
[developer guide](docs/04-development/README.md#ci-%ED%91%9C%EC%A4%80-%EC%A7%84%EC%9E%85%EC%A0%90). Check the test
environment and cluster prerequisites there before selecting a gate. For targeted tests see the
[test guide](docs/04-development/testing.md).

### .sbkube Working Directory

- [EnhancedBaseCommand](sbkube/utils/base_command.py) uses the directory containing `sources.yaml` when found, otherwise
  `BASE_DIR`.
- Contents: `charts/`, `repos/`, `build/`, `rendered/`
- Git: never commit (`.gitignore`)

## 3. Architecture Patterns

### Config Format

Use unified `sbkube.yaml`. Follow the [schema and examples](docs/03-configuration/config-schema.md) for Helm charts such
as `chart: grafana/grafana` and the [migration guide](docs/03-configuration/migration-guide.md) for older split
configuration.

### Key Models

| File                                    | Models                                               |
| --------------------------------------- | ---------------------------------------------------- |
| `sbkube/models/unified_config_model.py` | `UnifiedConfig`, `UnifiedSettings`, `PhaseReference` |
| `sbkube/models/config_model.py`         | `SBKubeConfig`, `AppConfig`                          |
| `sbkube/models/sources_model.py`        | `SourceScheme`, `HelmRepoScheme`                     |

**Pydantic `extra="forbid"`**: 모든 모델은 불명확한 필드 거부 → 정확한 필드명 사용 필수

### Command Pattern

Every entry point is a Click command; some delegate to helper classes (`ApplyCommand`, `ValidateCommand`,
`Workspace*Command`) that do not inherit a base class. Only `init` inherits `BaseCommand` (alias of
`EnhancedBaseCommand`, `sbkube/utils/base_command.py`), which provides:

- `self.formatter` → `OutputFormatter` (human/llm/json/yaml)
- `self.hook_executor` → `HookExecutor`
- `self.config_manager` → `ConfigManager`

### Output Format & Log Level

Global options available on **all subcommands** (via `@global_options` decorator):

```bash
# --format: group-level OR subcommand-level
sbkube --format llm apply            # group-level (before subcommand)
sbkube apply --format llm            # subcommand-level (after subcommand)
sbkube --format json apply --format llm  # subcommand overrides group → llm

# --log-level: explicit log level
sbkube apply --log-level debug       # explicit debug level
sbkube apply -v                      # verbose shorthand (INFO)
sbkube apply -vv                     # verbose shorthand (VERBOSE/DEBUG)

# CONFLICT: --log-level + -v → UsageError (즉시 종료)
sbkube apply --log-level debug -v    # ❌ Error: cannot use together
```

**Rule**: 상호 배타적 옵션이 동시 지정되면 `click.UsageError`로 즉시 종료. 추측 실행 금지.

### Errors

Follow the [SbkubeError hierarchy](sbkube/exceptions.py). Handle `None` for unknown error types from
[get_error_suggestions](sbkube/utils/error_suggestions.py).

## 4. AI Agent Guidelines

### Starting Work

1. **PRODUCT.md** → what/why overview
1. **ARCHITECTURE.md** → how/implementation
1. **Source code** → specific implementation

### Code Change Checklist

1. Follow the
   [source change checklist](docs/04-development/README.md#%EC%BD%94%EB%93%9C-%EB%B3%80%EA%B2%BD-%EC%A0%90%EA%B2%80) for
   quick unit and type checks.
1. Update docs if behavior changed
1. Pydantic model changes → update tests + JSON schema

### New Feature

1. Define a Click command in `sbkube/commands/`; inherit `EnhancedBaseCommand` only if you want its helpers (formatter,
   hooks, config loading), as `init.py` does
1. Use the global `--format` option / OutputFormatter for output
1. Register in `cli.py` + `SbkubeGroup.COMMAND_CATEGORIES`
1. Write tests (success + error cases)
1. Document in `docs/02-features/commands.md`

### Test Patterns

```python
# OutputManager mocking
from sbkube.utils.output_manager import OutputManager
output = MagicMock(spec=OutputManager)

# Integration test marking
@pytest.mark.integration
def test_deploy_with_cluster(): ...

# Flexible assertions (Korean/English)
assert ("App directory not found" in result.output
        or "설정 파일을 찾을 수 없습니다" in result.output)

```

### AI Response Style

- **즉시 실행**: "적용할까요?" 금지 → 바로 실행
- **자동 테스트 갱신**: 코드 수정 시 관련 테스트도 함께 수정
- **Python 문법**: indent/syntax 오류 절대 금지

## 5. Critical Rules

| Rule            | Requirement                                                   |
| --------------- | ------------------------------------------------------------- |
| Package manager | `uv` only (no `pip`, no `requirements.txt`)                   |
| Python version  | 3.14+ strict                                                  |
| Temp files      | `tmp/` or `tmp/scripts/` only                                 |
| Build artifacts | `build/`, `tmp/bin/`, `dist/` only                            |
| Push workflow   | Follow global worktree, push, integration, and cleanup policy |
| Auto-commit     | ✅ allowed                                                    |
| Docs language   | AI context: English / User-facing: Korean                     |

Pass `output: OutputManager` to the [build helpers](sbkube/commands/build.py) that require it.
