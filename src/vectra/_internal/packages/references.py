"""Pure conversions between catalog coordinates and Conan references."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..errors import InvalidPackage

NAME_OR_VERSION = re.compile(r"[a-z0-9_][a-z0-9_+.-]{1,100}")
REVISION = re.compile(r"[a-z0-9]+")
_MAX_REFERENCE_LENGTH = 200


def validate_reference(reference: str) -> None:
    logical, separator, revision = reference.partition("#")
    name, version = logical.split("/")
    if len(logical) > _MAX_REFERENCE_LENGTH or not (
        NAME_OR_VERSION.fullmatch(name) and NAME_OR_VERSION.fullmatch(version)
    ):
        raise InvalidPackage("Reference exceeds Conan name/version constraints")
    if separator and (not REVISION.fullmatch(revision) or revision == "latest"):
        raise InvalidPackage(f"Invalid concrete recipe revision: {revision!r}")


@dataclass(frozen=True)
class Ref:
    """An exact Conan reference. The package name is opaque."""

    reference: str

    def __post_init__(self) -> None:
        try:
            validate_reference(self.reference)
        except (ValueError, InvalidPackage) as error:
            raise InvalidPackage(
                f"Expected name/version[#revision], got {self.reference!r}"
            ) from error

    @property
    def _logical(self) -> str:
        """Revision-independent key for graph lookups."""
        return self.reference.partition("#")[0]

    @property
    def package_name(self) -> str:
        return self.reference.partition("/")[0]

    @property
    def version(self) -> str:
        return self._logical.partition("/")[2]

    @property
    def revision(self) -> str | None:
        return self.reference.partition("#")[2] or None

    @classmethod
    def from_fields(cls, name: str, version: str, *, revision: str | None = None) -> Ref:
        ref = cls(f"{name}/{version}" + (f"#{revision}" if revision is not None else ""))
        if (ref.package_name, ref.version, ref.revision) != (name, version, revision):
            raise InvalidPackage("Reference separators must not occur within fields")
        return ref

    def __repr__(self) -> str:
        return f"Ref({str(self)!r})"

    def __str__(self) -> str:
        return self.reference

    def _sort_key(self) -> tuple[str, ...]:
        return self.package_name, self.version, self.revision or ""

    def __lt__(self, other: Ref) -> bool:
        if not isinstance(other, Ref):
            return NotImplemented
        return self._sort_key() < other._sort_key()

    def to_dict(self) -> dict[str, str]:
        """Serialize package coordinates."""
        coordinates = {"name": self.package_name, "version": self.version}
        if self.revision is not None:
            coordinates["revision"] = self.revision
        return coordinates

    def without_revision(self) -> Ref:
        """Return logical coordinates without a recipe revision."""
        return self if self.revision is None else Ref(self._logical)


def from_conan_reference(value: str) -> Ref:
    """Decode coordinates and a recipe revision, omitting transport timestamps."""
    return Ref(value.split("%", 1)[0])


def binary_recipe(reference: str) -> Ref:
    """Validate a full binary reference and return the exact owning recipe."""
    recipe, _, suffix = reference.partition(":")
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
