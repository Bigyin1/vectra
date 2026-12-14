"""Create a starter RTL project without resolving dependencies or loading a recipe."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from string import Template

from .._internal.rtl.sources.paths import SOURCES_MANIFEST
from ..api.config import CONFIG_FILENAME
from ..api.records import Ref

_TEMPLATES = Path(__file__).with_name("rtl_project")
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


def _gitignore_additions(text: str) -> str:
    existing = {line.strip().removeprefix("/") for line in text.splitlines()}
    missing = [rule for rule in _IGNORED if rule not in existing]
    if not missing:
        return ""
    newline = "\r\n" if "\r\n" in text else "\n"
    prefix = newline if text and not text.endswith("\n") else ""
    return prefix + newline.join(missing) + newline


def _recipe(package: str, version: str) -> str:
    ref = Ref(f"{package}/{version}")
    if ref.team or ref.revision:
        raise ValueError(
            "Expected an RTL component name namespace.component and a version without a revision"
        )
    template = Template((_TEMPLATES / "conanfile.py.in").read_text(encoding="utf-8"))
    return template.substitute(name=ref.package_name, version=ref.version)


def initialize_project(root: Path, package: str | None, version: str) -> Iterator[str]:
    """Create missing project files and append local ignore rules."""
    ignore = root / ".gitignore"
    if ignore.is_symlink():
        raise ValueError(f"Cannot update a symbolic link: {ignore}")
    existing = ignore.read_bytes().decode("utf-8") if ignore.exists() else ""
    for filename in ("conanfile.py", SOURCES_MANIFEST, CONFIG_FILENAME):
        path = root / filename
        if path.exists():
            yield f"Kept {path}"
            continue
        if filename == "conanfile.py":
            content = _recipe(package or f"local.{root.name.lower()}", version)
        else:
            content = (_TEMPLATES / filename).read_text(encoding="utf-8")
        root.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
        yield f"Created {path}"
    addition = _gitignore_additions(existing)
    if addition:
        with ignore.open("ab") as stream:
            stream.write(addition.encode("utf-8"))
        yield f"Updated {ignore}"
