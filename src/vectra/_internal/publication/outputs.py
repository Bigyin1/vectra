"""Read the producer's output declaration only when its files are needed."""

from glob import iglob
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from ...api.errors import InvalidPackage
from ..yaml import UniqueKeyLoader
from .inputs import PackageInput


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1)
    required: bool = True
    external: bool = False


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    artifacts: dict[str, _Selection] = Field(min_length=1)


def _paths(root: Path, role: str, selection: _Selection) -> list[Path]:
    pattern = Path(selection.path)
    if pattern.is_absolute() != selection.external or ".." in pattern.parts:
        raise InvalidPackage(f"{role}: expected a relative output or absolute external path")
    matches = sorted({root / name for name in iglob(selection.path, root_dir=root, recursive=True)})
    files = [path for path in matches if path.is_file()]
    if not files and selection.required:
        raise InvalidPackage(f"Missing required artifact {role!r} matching {selection.path}")
    if not selection.external and any(not p.resolve().is_relative_to(root) for p in files):
        raise InvalidPackage(f"{role}: output escapes project directory")
    return files


def _load_schema(path: Path) -> _Schema:
    try:
        with path.open(encoding="utf-8") as stream:
            return _Schema.model_validate(yaml.load(stream, Loader=UniqueKeyLoader))  # noqa: S506
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise InvalidPackage(f"Invalid output schema {path}: {error}") from error


def collect_outputs(record: PackageInput, directory: Path, schema: str) -> None:
    """Store portable artifact names. Resolve external references on shared storage."""
    root = directory.resolve()
    path = root / schema
    spec = _load_schema(path)
    external = set()
    for role, selection in spec.artifacts.items():
        if not role.strip() or "/" in role or role in (".", ".."):
            raise InvalidPackage(f"Invalid artifact role {role!r} in {path}")
        names = record.roles[role] = []
        for output in _paths(root, role, selection):
            if selection.external:
                name = f"{role}/{len(names)}/{output.name}"
                external.add(name)
            else:
                name = output.relative_to(root).as_posix()
            if name in record.files and record.files[name] != output:
                raise InvalidPackage(f"Conflicting artifact path {name} in {path}")
            record.files[name] = output
            names.append(name)
    record.external_names = frozenset(external)
