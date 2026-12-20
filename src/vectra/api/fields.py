"""Declarative fields for versioned package readers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Generic, TypeVar, cast, overload

from .errors import InvalidPackage

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import BaseModel

    from .package import Package
    from .records import JSON


T = TypeVar("T", bound="str | bool | int | float | BaseModel")


class Artifact:
    """A required file, optionally stored externally or under a different role."""

    def __init__(self, role: str | None = None, *, external: bool = False) -> None:
        self.role = role or ""
        self.external = external

    def __set_name__(self, owner: type[Package], name: str) -> None:
        self.role = self.role or name

    def _check_declaration(self, name: str, inherited: Artifact | None) -> None:
        if inherited is not None and (inherited.role, inherited.external) != (
            self.role,
            self.external,
        ):
            raise InvalidPackage(f"Cannot change inherited artifact {name!r}")

    @overload
    def __get__(self, instance: None, owner: type[Package]) -> Artifact: ...

    @overload
    def __get__(self, instance: Package, owner: type[Package]) -> Path: ...

    def __get__(self, instance: Package | None, owner: type[Package]) -> Path | Artifact:
        return self if instance is None else instance.file(self.role)


class Metadata(Generic[T]):
    """A required scalar or Pydantic model, validated on write and on field access."""

    def __init__(self, kind: type[T]) -> None:
        self._model: type[BaseModel] | None = None
        if kind not in (str, bool, int, float):
            from pydantic import BaseModel

            if not isinstance(kind, type) or not issubclass(kind, BaseModel) or kind is BaseModel:
                raise InvalidPackage("Metadata requires a scalar type or a Pydantic model subclass")
            self._model = kind
        self.kind = kind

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

    def _serialize(self, values: Mapping[str, object], owner: str) -> JSON:
        """Accept model instances in create(), then validate the stored JSON representation."""
        value = values.get(self.name)
        if self._model is not None and type(value) is self._model:
            try:
                value = value.model_dump(
                    mode="json", by_alias=True, round_trip=True, warnings="error"
                )
            except ValueError as exc:
                raise InvalidPackage(f"{owner} metadata {self.name!r}: {exc}") from exc
            values = {self.name: value}
        self.read(values, owner)
        return cast("JSON", value)

    def read(self, payload: object, owner: str) -> T:
        if not isinstance(payload, Mapping) or self.name not in payload:
            raise InvalidPackage(f"{owner} is missing metadata {self.name!r}")
        value = payload[self.name]
        if self._model is not None:
            try:
                # Frozen catalog arrays are tuples. JSON validation restores array semantics.
                return cast(T, self._model.model_validate_json(json.dumps(value, allow_nan=False)))
            except (TypeError, ValueError) as exc:
                raise InvalidPackage(f"{owner} metadata {self.name!r}: {exc}") from exc
        if type(value) is not self.kind:
            raise InvalidPackage(f"{owner} metadata {self.name!r} requires {self.kind.__name__}")
        return value
