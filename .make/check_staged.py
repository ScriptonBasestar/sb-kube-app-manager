"""Check staged whitespace and Python syntax without importing project code."""

import os
import subprocess


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def main() -> None:
    if git("ls-files", "--unmerged", "-z"):
        raise SystemExit("Resolve index conflicts before quick verification")
    subprocess.run(["git", "diff", "--cached", "--check"], check=True)
    # Raw records with renames disabled pair each header with one NUL-delimited path.
    records = git("diff", "--cached", "--no-abbrev", "--raw", "--no-renames", "-z")
    if not records:
        raise SystemExit("Stage changes before quick verification")
    fields = iter(records.rstrip(b"\0").split(b"\0"))
    for header, path in zip(fields, fields, strict=True):
        _, mode, _, oid, _ = header.split()
        if mode in (b"100644", b"100755") and path.endswith((b".py", b".pyi")):
            compile(git("cat-file", "blob", oid.decode("ascii")), os.fsdecode(path), "exec")


if __name__ == "__main__":
    main()
