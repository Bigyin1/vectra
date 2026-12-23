"""Read the producer's output declaration only when its files are needed."""

from collections.abc import Mapping
from glob import has_magic, iglob
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import _read_yaml
from ..errors import InvalidPackage
from ..packages.recipe import _validate_packaged_name
from .inputs import PackageInput


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1)
    required: bool = True
    external: bool = False
    destination: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _expand_path(cls, value: object) -> object:
        return {"path": value} if isinstance(value, str) else value

    def _validate_paths(self, role: str) -> None:
        pattern = Path(self.path)
        if pattern.is_absolute() != self.external or ".." in pattern.parts:
            raise InvalidPackage(f"{role}: expected a relative output or absolute external path")
        if self.destination is not None:
            _validate_packaged_name(self.destination)
            if has_magic(self.path):
                raise InvalidPackage(f"{role}: destination requires a single file path")

    def files(self, root: Path, role: str, *, editable: bool) -> list[Path]:
        self._validate_paths(role)
        matches = (root / name for name in iglob(self.path, root_dir=root, recursive=True))
        files = sorted({path for path in matches if path.is_file()})
        if not files and self.required:
            # A workspace may declare a concrete file before its local build runs.
            if not editable or has_magic(self.path):
                raise InvalidPackage(f"Missing required artifact {role!r} matching {self.path}")
            files = [root / self.path]
        if not self.external and any(not p.resolve().is_relative_to(root) for p in files):
            raise InvalidPackage(f"{role}: output escapes project directory")
        return files

    def stored_name(self, root: Path, path: Path, role: str, index: int) -> str:
        if self.destination is not None:
            return Path(self.destination).as_posix()
        if self.external:
            return f"{role}/{index}/{path.name}"
        return path.relative_to(root).as_posix()


class _Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    artifacts: dict[str, _Selection] = Field(min_length=1)


def _load_manifest(root: Path, outputs: str | Mapping[str, object]) -> _Manifest:
    origin = root / outputs if isinstance(outputs, str) else root / "conanfile.py"
    try:
        data = _read_yaml(origin) if isinstance(outputs, str) else {"artifacts": outputs}
        return _Manifest.model_validate(data)
    except (OSError, ValueError) as error:
        raise InvalidPackage(f"Invalid outputs in {origin}: {error}") from error


def collect_outputs(
    record: PackageInput,
    directory: Path,
    outputs: str | Mapping[str, object],
    *,
    editable: bool = False,
) -> None:
    """Resolve the same named outputs from an inline mapping or a YAML manifest."""
    root = directory.resolve()
    manifest = _load_manifest(root, outputs)
    external = set()
    for role, selection in manifest.artifacts.items():
        if not role.strip() or "/" in role or role in (".", ".."):
            raise InvalidPackage(f"Invalid artifact role {role!r} in {record.ref}")
        names = record.roles[role] = []
        for output in selection.files(root, role, editable=editable):
            name = selection.stored_name(root, output, role, len(names))
            if name in record.files and (
                record.files[name] != output or selection.external != (name in external)
            ):
                raise InvalidPackage(f"Conflicting artifact path {name} in {record.ref}")
            if selection.external:
                external.add(name)
            record.files[name] = output
            names.append(name)
    record.external_names = frozenset(external)
