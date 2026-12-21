"""Pure conversions between catalog coordinates and Conan references."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ...api.errors import InvalidPackage

TOKEN = re.compile(r"[a-z0-9_][a-z0-9_+.-]{1,100}")
REVISION = re.compile(r"[a-z0-9]+")
_MAX_REFERENCE_LENGTH = 200


@dataclass(frozen=True)
class Ref:
    """A Conan package name, an exact version and an optional recipe revision."""

    reference: str

    def __post_init__(self) -> None:
        name, _, version = self._logical.partition("/")
        _, marker, revision = self.reference.partition("#")
        invalid_revision = marker and (not REVISION.fullmatch(revision) or revision == "latest")
        if (
            not TOKEN.fullmatch(name)
            or not TOKEN.fullmatch(version)
            or len(self._logical) > _MAX_REFERENCE_LENGTH
            or invalid_revision
        ):
            raise InvalidPackage(f"Expected name/version[#revision], got {self.reference!r}")

        _, separator, stage = name.partition("--")
        if separator and (not stage or stage.startswith("-") or "--" in stage):
            raise InvalidPackage(f"Expected component--stage, got {name!r}")

    @property
    def component_name(self) -> str | None:
        """Return the common prefix of a component's stages, if declared."""
        name, separator, _ = self.package_name.partition("--")
        return name if separator else None

    @property
    def _logical(self) -> str:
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
    def for_stage(cls, component: str, stage: str, version: str) -> Ref:
        """Compose a component stage reference with an exact version or version#revision."""
        return cls(f"{component}--{stage}/{version}")

    @classmethod
    def from_fields(cls, name: str, version: str, *, revision: str | None = None) -> Ref:
        """Build a reference without interpreting separators inside the supplied fields."""
        ref = cls(f"{name}/{version}" + (f"#{revision}" if revision is not None else ""))
        if (ref.package_name, ref.version, ref.revision) != (name, version, revision):
            raise InvalidPackage("Reference separators must not occur within coordinate fields")
        return ref

    def __repr__(self) -> str:
        return f"Ref({str(self)!r})"

    def __str__(self) -> str:
        return self.reference

    def __lt__(self, other: Ref) -> bool:
        if not isinstance(other, Ref):
            return NotImplemented
        return (self.package_name, self.version, self.revision or "") < (
            other.package_name,
            other.version,
            other.revision or "",
        )

    def to_dict(self) -> dict[str, str]:
        result = {"name": self.package_name, "version": self.version}
        if self.revision is not None:
            result["revision"] = self.revision
        return result

    def without_revision(self) -> Ref:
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
