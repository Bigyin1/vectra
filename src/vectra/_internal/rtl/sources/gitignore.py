"""Read just the worktree's per-directory Git ignore rules during RTL discovery."""

from __future__ import annotations

from os import fsdecode
from pathlib import Path
from subprocess import CalledProcessError, run

from ....api.errors import InvalidPackage


def ignored_paths(root: Path) -> frozenset[Path]:
    """List ignored untracked files and directory roots relative to this checkout."""
    checkout = next((path for path in (root, *root.parents) if (path / ".git").exists()), None)
    if checkout is None:
        return frozenset()
    try:
        result = run(
            [  # noqa: S607 - Use the same Git on PATH as Conan.
                "git",
                "ls-files",
                "-z",
                "--others",
                "--ignored",
                "--directory",
                "--exclude-per-directory=.gitignore",
            ],
            cwd=checkout,
            capture_output=True,
            check=True,
        )
    except CalledProcessError as error:
        reason = fsdecode(error.stderr).strip()
        raise InvalidPackage(f"Cannot read Git ignore rules in {root}: {reason}") from error
    except OSError as error:
        raise InvalidPackage(f"Cannot read Git ignore rules in {root}: {error}") from error
    paths = (checkout / fsdecode(path) for path in result.stdout.split(b"\0") if path)
    return frozenset(path for path in paths if path.is_relative_to(root))
