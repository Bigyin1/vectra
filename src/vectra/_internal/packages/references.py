"""Pure conversions between catalog coordinates and Conan references."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ...api.errors import InvalidPackage

NAME_PART = re.compile(r"[a-z0-9_-]+")
VERSION = re.compile(r"[a-z0-9_][a-z0-9_+.-]{1,100}")
REVISION = re.compile(r"[a-z0-9]+")
_MAX_NAME_LENGTH = 101
_MAX_REFERENCE_LENGTH = 200


def _validate_package_name(name: str) -> None:
    fields = name.split(".")
    if len(fields) not in (2, 4):
        raise InvalidPackage("Expected two or four package name fields")
    if name.startswith("-") or not all(NAME_PART.fullmatch(part) for part in fields):
        raise InvalidPackage("Package name requires lowercase tokens separated by dots")
    if len(name) > _MAX_NAME_LENGTH:
        raise InvalidPackage("Reference exceeds Conan name constraints")


def validate_reference(reference: str) -> None:
    logical, separator, revision = reference.partition("#")
    name, version = logical.split("/")
    _validate_package_name(name)
    if len(logical) > _MAX_REFERENCE_LENGTH or not VERSION.fullmatch(version):
        raise InvalidPackage("Reference exceeds Conan name/version constraints")
    if separator and (not REVISION.fullmatch(revision) or revision == "latest"):
        raise InvalidPackage(f"Invalid concrete recipe revision: {revision!r}")


@dataclass(frozen=True)
class Ref:
    """An exact Conan recipe reference with Vectra component and stage coordinates."""

    reference: str

    def __post_init__(self) -> None:
        try:
            validate_reference(self.reference)
        except (ValueError, InvalidPackage) as error:
            raise InvalidPackage(
                f"Expected namespace.component[.team.type]/version[#revision], "
                f"got {self.reference!r}"
            ) from error

    @property
    def _logical(self) -> str:
        """Revision-independent key for graph lookups."""
        return self.reference.partition("#")[0]

    @property
    def package_name(self) -> str:
        return self.reference.partition("/")[0]

    @property
    def component_name(self) -> str:
        """Namespace-qualified component, shared by its primary and stage results."""
        return f"{self.namespace}.{self.component}"

    def require_primary_name(self) -> None:
        if self.team is not None:
            raise InvalidPackage(
                f"Expected a two-part primary name (namespace.component), got {self}. "
                f"Use {self.component_name} with the primary version."
            )

    @property
    def namespace(self) -> str:
        return self.package_name.split(".", 1)[0]

    @property
    def component(self) -> str:
        return self.package_name.split(".", 2)[1]

    @property
    def team(self) -> str | None:
        stage = self.package_name.split(".")[2:]
        return stage[0] if stage else None

    @property
    def type(self) -> str | None:
        stage = self.package_name.split(".")[2:]
        return stage[1] if stage else None

    @property
    def version(self) -> str:
        return self._logical.partition("/")[2]

    @property
    def revision(self) -> str | None:
        return self.reference.partition("#")[2] or None

    @classmethod
    def from_fields(  # noqa: PLR0913, PLR0917 - One argument per coordinate.
        cls,
        namespace: str,
        component: str,
        team: str | None = None,
        type: str | None = None,
        version: str | None = None,
        *,
        revision: str | None = None,
    ) -> Ref:
        """Construct from separate coordinates using the same canonical text parser."""

        if version is None:
            raise InvalidPackage("A reference requires a version")
        if (team is None) != (type is None):
            raise InvalidPackage("Specify both team and type or omit both")
        name = f"{namespace}.{component}"
        if team is not None:
            name = f"{name}.{team}.{type}"
        reference = f"{name}/{version}"
        if revision is not None:
            reference = f"{reference}#{revision}"
        ref = cls(reference)
        if ref._identity != (namespace, component, team, type, version, revision):
            raise InvalidPackage("Reference separators must not occur within coordinate fields")
        return ref

    @property
    def _identity(self) -> tuple[str, str, str | None, str | None, str, str | None]:
        return (
            self.namespace,
            self.component,
            self.team,
            self.type,
            self.version,
            self.revision,
        )

    def __repr__(self) -> str:
        return f"Ref({str(self)!r})"

    def __str__(self) -> str:
        return self.reference

    def _sort_key(self) -> tuple[str, ...]:
        return tuple(part or "" for part in self._identity)

    def __lt__(self, other: Ref) -> bool:
        if not isinstance(other, Ref):
            return NotImplemented
        return self._sort_key() < other._sort_key()

    def to_dict(self) -> dict[str, str]:
        """Serialize package coordinates."""
        coordinates = {
            "namespace": self.namespace,
            "component": self.component,
            "version": self.version,
        }
        if self.team is not None and self.type is not None:
            coordinates.update(team=self.team, type=self.type)
        if self.revision is not None:
            coordinates["revision"] = self.revision
        return coordinates

    def without_revision(self) -> Ref:
        """Return logical coordinates without a recipe revision."""
        return self if self.revision is None else Ref(self._logical)


def from_conan_reference(value: str) -> Ref:
    """Decode coordinates and a recipe revision, omitting transport timestamps."""
    return Ref(value.split("%", 1)[0])


def binary_recipe(recipe: str, suffix: str) -> Ref:
    """Validate a full binary reference and return the exact owning recipe."""
    package_id, _, revision = suffix.partition("#")
    ref = Ref(recipe)
    if (
        ref.revision is None
        or not REVISION.fullmatch(package_id)
        or not REVISION.fullmatch(revision)
        or revision == "latest"
    ):
        raise InvalidPackage("Expected name/version#RREV:package_id#PREV")
    return ref
