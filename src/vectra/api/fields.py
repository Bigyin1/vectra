"""Declarative fields for versioned package readers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Generic, TypeVar, overload

from .errors import InvalidPackage

if TYPE_CHECKING:
    from pathlib import Path

    from .package import Package


T = TypeVar("T", str, bool, int, float)


class Artifact:
    """A required file, optionally stored externally or under a different role."""

    def __init__(self, role: str | None = None, *, external: bool = False) -> None:
        self.role = role or ""
        self.external = external

    def __set_name__(self, owner: type[Package], name: str) -> None:
        self.role = self.role or name

    def _check_declaration(self, name: str, inherited: str | None) -> None:
        if inherited is not None and inherited != self.role:
            raise InvalidPackage(f"Cannot change inherited artifact {name!r}")

    @overload
    def __get__(self, instance: None, owner: type[Package]) -> Artifact: ...

    @overload
    def __get__(self, instance: Package, owner: type[Package]) -> Path: ...

    def __get__(self, instance: Package | None, owner: type[Package]) -> Path | Artifact:
        return self if instance is None else instance.file(self.role)


class Metadata(Generic[T]):
    """A required JSON scalar. Older compatible packages are checked on field access."""

    def __init__(self, kind: type[T]) -> None:
        self.kind: type[T] = kind

    def __set_name__(self, owner: type[Package], name: str) -> None:
        self.name = name

    @overload
    def __get__(self, instance: None, owner: type[Package]) -> Metadata[T]: ...

    @overload
    def __get__(self, instance: Package, owner: type[Package]) -> T: ...

    def __get__(self, instance: Package | None, owner: type[Package]) -> T | Metadata[T]:
        if instance is None:
            return self
        return self.read(instance.payload, str(instance.ref))

    def _check_declaration(self, inherited: Metadata[T] | None) -> None:
        if self.name == "outputs" or (inherited is not None and inherited.kind is not self.kind):
            raise InvalidPackage(f"Invalid metadata declaration for {self.name!r}")

    def read(self, payload: object, owner: str) -> T:
        if not isinstance(payload, Mapping) or self.name not in payload:
            raise InvalidPackage(f"{owner} is missing metadata {self.name!r}")
        value = payload[self.name]
        if type(value) is not self.kind:
            raise InvalidPackage(f"{owner} metadata {self.name!r} requires {self.kind.__name__}")
        return value
