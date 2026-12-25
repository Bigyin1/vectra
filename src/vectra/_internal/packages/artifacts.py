"""Artifact declarations shared by publication, inspection and installation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from frozendict import frozendict
from typing_extensions import TypedDict

from ..errors import InvalidPackage


class DirectoryRole(TypedDict):
    """A directory exposed as a single path to consumers."""

    directory: str


ArtifactRoles: TypeAlias = dict[str, list[str] | DirectoryRole]


class ArtifactData(TypedDict, total=False):
    """The artifact fields inside the vectra section of conandata.yml."""

    files: list[str]
    external_files: dict[str, str]
    roles: ArtifactRoles


def _validate_packaged_name(name: str) -> None:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise InvalidPackage("Artifact would escape the package directory")


def _validate_external_files(files: Mapping[str, Path], embedded: Iterable[str]) -> None:
    if files.keys() & embedded:
        raise InvalidPackage("An artifact name cannot be both packaged and external")
    for name, path in files.items():
        artifact = Path(name)
        if artifact.is_absolute() or not artifact.parts or ".." in artifact.parts:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        if not isinstance(path, Path) or not path.is_absolute():
            raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


@dataclass(frozen=True)
class Artifacts:
    """Published names and locations, independent of any local installation."""

    packaged: tuple[str, ...] = ()
    external: Mapping[str, Path] = field(default_factory=frozendict)
    roles: Mapping[str, tuple[str, ...] | str] = field(default_factory=frozendict, compare=False)

    def __post_init__(self) -> None:
        for name in self.packaged:
            _validate_packaged_name(name)
        _validate_external_files(self.external, self.packaged)
        object.__setattr__(self, "packaged", tuple(sorted(self.packaged)))
        object.__setattr__(self, "external", frozendict(self.external))
        object.__setattr__(self, "roles", frozendict(self.roles))

    @classmethod
    def declare(
        cls, files: Iterable[str], external: Mapping[str, Path], roles: ArtifactRoles
    ) -> Artifacts:
        return cls(
            tuple(files),
            external,
            {
                key: tuple(value) if isinstance(value, list) else value["directory"]
                for key, value in roles.items()
            },
        )

    @property
    def names(self) -> tuple[str, ...]:
        if not self.external:
            return self.packaged
        return tuple(sorted((*self.packaged, *self.external)))

    def metadata(self) -> ArtifactData:
        result: ArtifactData = {}
        if self.packaged:
            result["files"] = list(self.packaged)
        if self.external:
            result["external_files"] = {name: str(path) for name, path in self.external.items()}
        if self.roles:
            result["roles"] = {
                role: {"directory": selection} if isinstance(selection, str) else list(selection)
                for role, selection in self.roles.items()
            }
        return result

    def selections(self) -> Mapping[str, tuple[str, ...] | str]:
        return self.roles or {name: (name,) for name in (*self.packaged, *self.external)}

    def published(self) -> ArtifactRoles:
        """Show relative package paths and external locations without opening them."""
        return {
            role: {"directory": selection}
            if isinstance(selection, str)
            else [str(self.external.get(name, name)) for name in selection]
            for role, selection in self.selections().items()
        }

    def cached_files(self, root: Path, reference: str) -> dict[str, Path]:
        files = {name: root / name for name in self.packaged}
        for path in files.values():
            if not path.is_file():
                raise InvalidPackage(
                    f"Installed package {reference} is missing a declared file: {path}"
                )
        return files
