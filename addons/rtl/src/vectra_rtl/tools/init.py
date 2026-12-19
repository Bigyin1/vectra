"""Create a starter RTL project without resolving dependencies or loading a recipe."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Annotated

import typer

from vectra.api.config import CONFIG_FILENAME
from vectra.api.records import Ref
from vectra.tools.common.context import command_errors
from vectra_rtl._internal.sources.paths import SOURCES_MANIFEST

_TEMPLATES = Path(__file__).with_name("templates")
_IGNORED = (
    "conanws.yml",
    "conanws.py",
    "conanws/",
    ".conan-home/",
    ".venv/",
    "__pycache__/",
    ".build/",
    ".vectra/reports/",
    "vectra.log",
)


@dataclass(frozen=True)
class RtlInitContext:
    """Requested coordinates and absolute paths from one RTL project initialization.

    Existing recipes are never loaded. Only files created by Vectra during this
    invocation appear in created_files.
    """

    project_dir: Path
    package: str
    version: str
    created_files: frozenset[Path]


def _gitignore_additions(text: str) -> str:
    existing = {line.strip().removeprefix("/") for line in text.splitlines()}
    missing = [rule for rule in _IGNORED if rule not in existing]
    if not missing:
        return ""
    newline = "\r\n" if "\r\n" in text else "\n"
    prefix = newline if text and not text.endswith("\n") else ""
    return prefix + newline.join(missing) + newline


def _recipe(package: str, version: str) -> str:
    ref = Ref.from_fields(package, version)
    template = Template((_TEMPLATES / "conanfile.py.in").read_text(encoding="utf-8"))
    return template.substitute(name=ref.package_name, version=ref.version)


def _create_templates(root: Path, package: str, version: str) -> set[Path]:
    created: set[Path] = set()
    for filename in ("conanfile.py", SOURCES_MANIFEST, CONFIG_FILENAME):
        path = root / filename
        if path.exists():
            typer.echo(f"Kept {path}")
            continue
        if filename == "conanfile.py":
            content = _recipe(package, version)
        else:
            content = (_TEMPLATES / filename).read_text(encoding="utf-8")
        root.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
        created.add(path)
        typer.echo(f"Created {path}")
    return created


def initialize_project(root: Path, package: str | None, version: str) -> RtlInitContext:
    """Create missing project files and append local ignore rules."""
    ignore = root / ".gitignore"
    if ignore.is_symlink():
        raise ValueError(f"Cannot update a symbolic link: {ignore}")
    new_ignore = not ignore.exists()
    existing = "" if new_ignore else ignore.read_bytes().decode("utf-8")
    package = package or f"local-{root.name.lower()}"
    created = _create_templates(root, package, version)
    addition = _gitignore_additions(existing)
    if addition:
        with ignore.open("ab") as stream:
            stream.write(addition.encode("utf-8"))
        if new_ignore:
            created.add(ignore)
        typer.echo(f"Updated {ignore}")
    return RtlInitContext(root, package, version, frozenset(created))


def add_init_rtl_project_command(
    app: typer.Typer,
    *,
    name: str = "init",
    post_init: Callable[[RtlInitContext], None] | None = None,
) -> None:
    """Register RTL initialization without requiring a Conan profile.

    Run post_init after the standard files are ready, including on repeat runs.
    Use created_files to customize new templates without overwriting user edits.
    """

    @app.command(name)
    def init_rtl_project(
        package: Annotated[
            str | None, typer.Argument(help="Conan package name (default local-<directory>).")
        ] = None,
        *,
        version: Annotated[str, typer.Option(help="Initial Conan version.")] = "0.1.0",
        project_dir: Annotated[
            Path, typer.Option(file_okay=False, help="RTL project directory.")
        ] = Path("."),
    ) -> None:
        """Create an RTL recipe, source manifest and project settings."""
        with command_errors():
            project = initialize_project(project_dir.resolve(), package, version)
            if post_init is not None:
                post_init(project)
            typer.echo(
                "Next, review the files and run the flow's lock command in the project directory."
            )
