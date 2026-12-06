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


def from_conan_reference(value: str) -> Ref:
    """Decode coordinates and a recipe revision, omitting transport timestamps."""
    return Ref(value.split("%", 1)[0])
