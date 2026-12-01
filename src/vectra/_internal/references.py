"""Pure conversions between catalog coordinates and Conan references."""

from __future__ import annotations

import re

from ..api.errors import InvalidPackage
from ..api.records import Ref

NAME_PART = re.compile(r"[a-z0-9_-]+")
VERSION = re.compile(r"[a-z0-9_][a-z0-9_+.-]{1,100}")
REVISION = re.compile(r"[a-z0-9]+")
_MAX_NAME_LENGTH = 101
_MAX_REFERENCE_LENGTH = 200


def parse_package_name(name: str) -> list[str]:
    fields = name.split(".")
    if len(fields) not in (2, 4):
        raise InvalidPackage("Expected two or four package name fields")
    if name.startswith("-") or not all(NAME_PART.fullmatch(part) for part in fields):
        raise InvalidPackage("Package name requires lowercase tokens separated by dots")
    if len(name) > _MAX_NAME_LENGTH:
        raise InvalidPackage("Reference exceeds Conan name constraints")
    return fields


def to_conan_reference(ref: Ref) -> str:
    """Encode an exact canonical reference."""
    if not isinstance(ref, Ref):
        raise InvalidPackage("This operation requires a Ref with an exact version")
    if len(f"{ref.package_name}/{ref.version}") > _MAX_REFERENCE_LENGTH or not VERSION.fullmatch(
        ref.version
    ):
        raise InvalidPackage("Reference exceeds Conan name/version constraints")
    if ref.revision is not None and (
        not REVISION.fullmatch(ref.revision) or ref.revision == "latest"
    ):
        raise InvalidPackage(f"Invalid concrete recipe revision: {ref.revision!r}")
    return str(ref)


def from_conan_reference(value: str) -> Ref:
    """Decode coordinates and a recipe revision, omitting transport timestamps."""
    return Ref(value.split("%", 1)[0])
