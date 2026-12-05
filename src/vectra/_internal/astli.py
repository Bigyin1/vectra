"""Invoke the Astli executable on a Vectra-selected HDL candidate filelist."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from ..api.errors import InvalidPackage

_UNRESOLVED = {"unknown-definition", "unknown-package"}
_FILELIST_ESCAPE = re.compile(r"""\\([\s'"\\#])""")


def ordered_files(
    directory: Path,
    candidates: tuple[Path, ...],
    *,
    top: str,
    incdirs: tuple[Path, ...],
    defines: tuple[str, ...],
) -> tuple[Path, ...]:
    """Trim and order the candidates using the same include paths and macros as the EDA tool."""
    executable = shutil.which("astli", path=str(Path(sys.executable).parent))
    executable = executable or shutil.which("astli")
    if executable is None:
        raise InvalidPackage("Install Vectra with the 'rtl' extra or put astli on PATH")
    filelist = directory / "candidates.f"
    environment = _write_candidates(filelist, candidates)
    args = [executable, "files", "--offline", "--diag", "json", "--emit", "files"]
    args.extend(("-f", str(filelist), "--top", top, "--order"))
    for incdir in incdirs:
        args.extend(("-I", str(incdir)))
    for define in defines:
        args.extend(("-D", define))
    try:
        result = subprocess.run(  # noqa: S603 - Astli runs directly with an argument vector.
            args, env=environment, capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise InvalidPackage(f"Could not run Astli: {error}") from error
    _check_diagnostics(result, top)
    return tuple(Path(_FILELIST_ESCAPE.sub(r"\1", line)) for line in result.stdout.splitlines())


def _write_candidates(filelist: Path, candidates: tuple[Path, ...]) -> dict[str, str] | None:
    environment = None
    lines = []
    for index, candidate in enumerate(candidates):
        path = str(candidate)
        if "\n" in path or "\r" in path:
            raise InvalidPackage(f"Astli filelist cannot represent path {path!r}")
        if "$" in path:
            if environment is None:
                environment = dict(os.environ)
            name = f"VECTRA_ASTLI_SOURCE_{index}"
            environment[name] = path
            path = f"${{{name}}}"
        lines.append(shlex.quote(path))
    filelist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return environment


def _check_diagnostics(result: subprocess.CompletedProcess[str], top: str) -> None:
    messages = []
    for line in result.stderr.splitlines():
        if not line.startswith("{"):
            if result.returncode:
                messages.append(line)
            continue
        diagnostic = json.loads(line)
        if result.returncode or diagnostic.get("code") in _UNRESOLVED:
            path = diagnostic.get("path")
            location = f"{path}: " if path else ""
            messages.append(f"{location}{diagnostic['message']}")
            messages.extend(diagnostic.get("notes", []))
    if result.returncode or messages:
        raise InvalidPackage(f"Astli could not resolve {top!r}:\n" + "\n".join(messages))
