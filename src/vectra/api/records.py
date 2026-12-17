"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import copy
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from frozendict import deepfreeze, frozendict

from .._internal.packages.references import Ref
from .errors import InvalidPackage

if TYPE_CHECKING:
    from .stages import StageLock, StagePins

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


class ComponentKind(str, Enum):
    """Kinds of primary hardware component packages."""

    SOFT_IP = "soft-ip"
    HARD_MACRO = "hard-macro"
    TECHLIB = "techlib"
    COMPILED_MEMORY = "compiled-memory"

    @property
    def is_macro(self) -> bool:
        """Whether the component supplies a fixed physical implementation."""
        return self in (ComponentKind.HARD_MACRO, ComponentKind.COMPILED_MEMORY)


def _validate_lineage(
    ref: Ref,
    primary_ref: Ref | None,
    *,
    stage: str | None,
    component: str | None,
    primary: bool,
) -> None:
    if primary_ref is not None:
        if not isinstance(primary_ref, Ref) or primary_ref.revision is None:
            raise InvalidPackage("A result requires an exact primary package reference")
        if component != primary_ref.package_name:
            raise InvalidPackage(f"{ref} belongs to {component}, got upstream {primary_ref}")
    if stage is not None or component is not None:
        _validate_stage(ref, stage, component, primary=primary)


def _validate_stage(ref: Ref, stage: str | None, component: str | None, *, primary: bool) -> None:
    if primary or not isinstance(stage, str) or not stage or not isinstance(component, str):
        raise InvalidPackage(f"Expected a stage and its owning component for {ref}")
    if Ref.from_fields(component, ref.version).package_name == ref.package_name:
        raise InvalidPackage(f"Stage {stage} cannot reuse its primary name {component}")


def _component_metadata(
    kind: ComponentKind | None, component: str | None, stage: str | None
) -> dict[str, JSON]:
    result: dict[str, JSON] = {}
    if kind is not None:
        result["component_kind"] = kind.value
    if stage is not None:
        result.update(stage=stage, component=component)
    return result


def _validate_external_files(files: Mapping[str, Path], embedded: Iterable[str]) -> None:
    if files.keys() & embedded:
        raise InvalidPackage("An artifact name cannot be both packaged and external")
    for name, path in files.items():
        artifact = Path(name)
        if artifact.is_absolute() or not artifact.parts or ".." in artifact.parts:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        if not isinstance(path, Path) or not path.is_absolute():
            raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


class Record:
    """Package metadata and, when fetched, its local files and source checkout."""

    def __init__(  # noqa: PLR0913 - Explicit keyword-only record metadata.
        self,
        ref: Ref,
        payload: JSON = None,
        *,
        file_names: tuple[str, ...] = (),
        has_source: bool = False,
        component_kind: ComponentKind | None = None,
        primary_ref: Ref | None = None,
        primary: bool = False,
        stage: str | None = None,
        component: str | None = None,
        stage_constraints: Mapping[str, Mapping[str, str]] | None = None,
        stage_lock: StageLock | None = None,
        lineage: StagePins | None = None,
        selected_stages: Mapping[str, StagePins] | None = None,
        _external_files: Mapping[str, Path] | None = None,
        _is_editable: bool = False,
    ) -> None:
        if component_kind is not None and not isinstance(component_kind, ComponentKind):
            raise InvalidPackage("Expected a ComponentKind")
        _validate_lineage(ref, primary_ref, primary=primary, stage=stage, component=component)
        self._stage = stage
        self._component = component
        self._component_kind = component_kind
        self._primary_ref = primary_ref
        self._primary = primary or (component_kind is not None and stage is None)
        self.stage_constraints = frozendict(
            {name: frozendict(stages) for name, stages in (stage_constraints or {}).items()}
        )
        self.stage_lock = stage_lock
        self._lineage = lineage
        self._selected_stages = frozendict(selected_stages or {})
        self._ref = ref
        self._payload: JSON = deepfreeze(json.loads(json.dumps(payload, allow_nan=False)))
        self._packaged_names = tuple(sorted(file_names))
        self._external_files: Mapping[str, Path] = frozendict(_external_files or {})
        _validate_external_files(self._external_files, self._packaged_names)
        self._file_names = tuple(sorted((*self._packaged_names, *self._external_files)))
        self._has_source = has_source
        self._files: Mapping[str, Path] | None = None
        self._source: Path | None = None
        self._binary_ref: str | None = None
        self._is_editable = _is_editable

    @property
    def stage(self) -> str | None:
        """Flow-defined result key. Primary and resource packages have no stage."""
        return self._stage

    @property
    def component(self) -> str | None:
        """Owning primary name, also available on editable results."""
        return self.ref.package_name if self.is_primary else self._component

    @property
    def lineage(self) -> StagePins | None:
        """Exact primary configuration and earlier results used by this stage."""
        return self._lineage

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        """Child implementations frozen by this stage and its parents."""
        return self._selected_stages

    @property
    def ref(self) -> Ref:
        return self._ref

    @property
    def payload(self) -> JSON:
        return self._payload

    @property
    def component_kind(self) -> ComponentKind | None:
        """Kind of the component that owns this package, when declared."""
        return self._component_kind

    @property
    def primary_ref(self) -> Ref | None:
        """Primary package reference, with an exact revision for a published result."""
        if self._primary_ref is not None:
            return self._primary_ref
        return self.ref if self._primary else None

    @property
    def is_primary(self) -> bool:
        """Only primary packages may publish a new revision of a component version."""
        return self.primary_ref == self.ref

    @property
    def file_names(self) -> tuple[str, ...]:
        return self._file_names

    @property
    def has_source(self) -> bool:
        return self._has_source

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

    def _identity(
        self,
    ) -> tuple[
        Ref, JSON, tuple[str, ...], bool, Mapping[str, Path], ComponentKind | None, Ref | None
    ]:
        return (
            self.ref,
            self.payload,
            self.file_names,
            self.has_source,
            self._external_files,
            self.component_kind,
            self.primary_ref,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Record):
            return NotImplemented
        return (
            self._identity(),
            self.stage,
            self.component,
            self.lineage,
            self.selected_stages,
            self.stage_constraints,
            self.stage_lock,
        ) == (
            other._identity(),
            other.stage,
            other.component,
            other.lineage,
            other.selected_stages,
            other.stage_constraints,
            other.stage_lock,
        )

    __hash__ = None  # type: ignore[assignment]

    @property
    def source(self) -> Path | None:
        """The available checkout, including a working directory selected by Conan."""
        return self._source

    @property
    def binary_ref(self) -> str | None:
        """The full Conan reference for fetched artifacts, including the binary revision."""
        return self._binary_ref

    @property
    def files(self) -> Mapping[str, Path]:
        """Available paths to package artifacts, keyed by their published names."""
        return self._files if self._files is not None else frozendict()

    @property
    def is_editable(self) -> bool:
        """Whether Conan selected a working directory instead of a cached package."""
        return self._is_editable

    def _with_contents(
        self,
        *,
        files: Mapping[str, Path] | None = None,
        source: Path | None = None,
        is_editable: bool = False,
        binary_ref: str | None = None,
    ) -> Record:
        paths = files or {}
        if set(self._packaged_names) != paths.keys():
            raise ValueError("Installed files must match the declared file names")
        if source is not None and not self.has_source:
            raise ValueError("The package declares no SCM source")
        record = copy(self)
        record._files = frozendict({**paths, **self._external_files})
        record._source = source
        record._is_editable = is_editable
        record._binary_ref = binary_ref
        return record

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result: dict[str, JSON] = {
            "ref": self.ref.to_dict(),
            "payload": self.payload,
            "file_names": self.file_names,
            "has_source": self.has_source,
        }
        result.update(_component_metadata(self.component_kind, self.component, self.stage))
        if self.primary_ref is not None:
            result["primary_ref"] = self.primary_ref.to_dict()
        from .stages.lock import stage_metadata

        result.update(
            stage_metadata(
                self.lineage, self.selected_stages, self.stage_constraints, self.stage_lock
            )
        )
        if self._files is not None:
            result["files"] = {name: str(path) for name, path in self._files.items()}
            result["is_editable"] = self.is_editable
        if self.binary_ref is not None:
            result["binary_ref"] = self.binary_ref
        if self.source is not None:
            result["source"] = str(self.source)
        return result


__all__ = [
    "JSON",
    "ComponentKind",
    "Record",
    "Ref",
]
