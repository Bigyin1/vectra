"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from ...api.errors import InvalidPackage
from ...api.records import ComponentKind, LocalRecord, Record

Name = Annotated[str, StringConstraints(min_length=1)]


class RtlConfiguration(BaseModel):
    """The top and target chosen when a component release is published."""

    model_config = ConfigDict(extra="forbid", strict=True)

    top: Name | None = None
    target: Name | None = None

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
