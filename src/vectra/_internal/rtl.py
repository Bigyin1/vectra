"""RTL release metadata and the roots of bundled simulation models."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, model_validator
from typing_extensions import Self

from ..api.errors import InvalidPackage
from ..api.records import ComponentKind, LocalRecord, Record

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"
Name = Annotated[str, StringConstraints(min_length=1)]


class RtlConfiguration(BaseModel):
    """The top and variant chosen when a component release is published."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["soft-ip", "hard-macro", "techlib", "compiled-memory"]
    top: Name | None = None
    variant: Name | None = None

    @property
    def is_macro(self) -> bool:
        return self.kind in ("hard-macro", "compiled-memory")

    @model_validator(mode="after")
    def require_macro_top(self) -> Self:
        if self.is_macro and self.top is None:
            raise ValueError("A hard macro requires a fixed RTL top")
        return self

    @classmethod
    def from_payload(cls, payload: object) -> RtlConfiguration | None:
        if not isinstance(payload, Mapping) or "rtl" not in payload:
            return None
        try:
            value = payload["rtl"]
            return cls.model_validate(dict(value) if isinstance(value, Mapping) else value)
        except ValidationError as error:
            raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def is_packaged_rtl(record: LocalRecord | Record) -> bool:
    """Identify a technology or memory primary with models distributed as artifacts."""
    if record.component_kind not in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return False
    if isinstance(record, LocalRecord):
        return record.primary_ref is None
    return record.primary_ref == record.ref
