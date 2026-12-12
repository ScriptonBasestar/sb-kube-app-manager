"""Check SBKube's console entry point and direct model imports without loading the app."""

import ast
import tomllib
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def imports(node: ast.Import | ast.ImportFrom, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    module = resolve_name("." * node.level + (node.module or ""), package)
    return [module, *(f"{module}.{alias.name}" for alias in node.names)]


def main() -> None:
    with (ROOT / "pyproject.toml").open("rb") as stream:
        entry = tomllib.load(stream)["project"]["scripts"]["sbkube"]
    module, _, function = entry.partition(":")
    cli = ast.parse((ROOT / "sbkube/cli.py").read_text(encoding="utf-8"))
    if module != "sbkube.cli" or not any(
        isinstance(node, ast.FunctionDef) and node.name == function for node in cli.body
    ):
        raise SystemExit(f"Invalid sbkube console entry point: {entry}")

    models = sorted((ROOT / "sbkube/models").rglob("*.py"))
    if not models:
        raise SystemExit("Missing sbkube model sources")
    for path in models:
        package = ".".join(path.parent.relative_to(ROOT).parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for name in imports(node, package):
                    if name.split(".")[:2] in (
                        ["sbkube", "cli"],
                        ["sbkube", "commands"],
                    ):
                        raise SystemExit(
                            f"{path.relative_to(ROOT)}:{node.lineno}: model imports {name}"
                        )


if __name__ == "__main__":
    main()
