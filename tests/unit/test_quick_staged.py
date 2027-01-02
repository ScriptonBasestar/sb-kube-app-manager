"""Exercise quick against an isolated index, including partially staged edits."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[2] / ".make" / "check_staged.py"


@pytest.mark.parametrize(
    ("staged", "working", "success"),
    [
        ("raise RuntimeError()\n", "syntax error!\n", True),
        ("broken =\n", "valid = 1\n", False),
        ("valid = 1  \n", "valid = 1\n", False),
    ],
)
def test_staged_python_only(tmp_path: Path, staged: str, working: str, success: bool) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True)
    path = tmp_path / "module with spaces.py"
    path.write_text(staged, encoding="utf-8")
    subprocess.run(["git", "add", "--", path.name], cwd=tmp_path, env=env, check=True)
    path.write_text(working, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-I", str(CHECK)], cwd=tmp_path, env=env, capture_output=True, check=False
    )
    assert (result.returncode == 0) is success, result.stderr
