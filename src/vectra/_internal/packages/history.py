"""Typed Conan identities and the portable build history of one result."""

from __future__ import annotations

from collections.abc import Mapping
from graphlib import TopologicalSorter

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_serializer, field_validator

from ...api.errors import InvalidPackage
from .metadata import package_tags
from .references import Ref


class PackageIdentity(BaseModel):
    """The recipe revision and configuration used for a build, excluding PREV."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    ref: Ref
    package_id: str = Field(pattern=r"^[a-z0-9]+$")

    @field_validator("ref", mode="before")
    @classmethod
    def _exact_ref(cls, value: object) -> Ref:
        if isinstance(value, str):
            value = Ref(value)
        if not isinstance(value, Ref) or value.revision is None:
            raise ValueError("Build history requires an exact recipe revision")
        return value

    @field_serializer("ref")
    def _serialize_ref(self, ref: Ref) -> str:
        return str(ref)

    def __str__(self) -> str:
        return f"{self.ref}:{self.package_id}"


class Pin(PackageIdentity):
    interfaces: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    _normalize_tags = field_validator("tags")(package_tags)


class BuildInput(PackageIdentity):
    direct: StrictBool


class PinStep(BaseModel):
    """Where one build declared a pin or inherited it from direct build inputs."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    declared: StrictBool = False
    via: tuple[str, ...] = ()


# The publishing recipe has no revision until Conan exports it. Its own
# step uses "." and gets the exact binary identity at the next build edge.
PinSources = dict[str, PinStep]


def _validate_sources(steps: PinSources, inputs: set[str]) -> None:
    if "." not in steps or steps.keys() - inputs - {"."}:
        raise ValueError("Invalid pin source")
    for step in steps.values():
        if set(step.via) - inputs or not (step.declared or step.via):
            raise ValueError("Invalid pin source edge")
    # An absent predecessor step denotes an older release without provenance.
    TopologicalSorter({key: step.via for key, step in steps.items()}).prepare()


class History(BaseModel):
    """One validated entry per pin name and per distinct build identity."""

    model_config = ConfigDict(frozen=True)
    pins: tuple[Pin, ...] = ()
    build_inputs: tuple[BuildInput, ...] = ()
    pin_sources: dict[str, PinSources] = {}

    @classmethod
    def read(cls, data: Mapping[str, object], owner: Ref) -> History:
        if {"upstream_pins", "pin_schemas", "built_with", "direct_build_inputs"} & data.keys():
            raise InvalidPackage(f"Obsolete build history for {owner}. Republish this package.")
        try:
            history = cls.model_validate(data)
            history._validate()
        except (ValueError, InvalidPackage) as error:
            raise InvalidPackage(f"Invalid build history for {owner}: {error}") from error
        return history

    def _validate(self) -> None:
        if len({pin.ref.package_name for pin in self.pins}) != len(self.pins):
            raise ValueError("Duplicate pin")
        keys = {(item.ref, item.package_id) for item in self.build_inputs}
        if len(keys) != len(self.build_inputs):
            raise ValueError("Duplicate build input")
        if self.pin_sources.keys() - {pin.ref.package_name for pin in self.pins}:
            raise ValueError("Unknown pin in pin_sources")
        identities = {str(item) for item in self.build_inputs}
        for steps in self.pin_sources.values():
            _validate_sources(steps, identities)

    def contains(self, ref: Ref, package_id: str | None, *, direct: bool) -> bool:
        return any(
            item.ref == ref
            and (not direct or item.direct)
            and (package_id is None or item.package_id == package_id)
            for item in self.build_inputs
        )

    def export(self) -> dict[str, object]:
        return self.model_dump(mode="json", exclude_defaults=True)
