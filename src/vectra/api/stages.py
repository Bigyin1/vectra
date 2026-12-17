"""Frozen choices for a component and its published stage results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal, TypeVar

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import Self

from .._internal.packages.references import Ref, binary_recipe
from .._internal.yaml import UniqueKeyLoader
from .errors import Conflict, InvalidPackage

if TYPE_CHECKING:
    from .catalog import Catalog
    from .records import JSON, Record


def stage_ref(binary: str) -> Ref:
    """Extract the exact recipe coordinates from a full binary reference."""
    recipe, _, suffix = binary.partition(":")
    return binary_recipe(recipe, suffix)


T = TypeVar("T")


def merge_pins(left: Mapping[str, T], right: Mapping[str, T]) -> dict[str, T]:
    for key in left.keys() & right.keys():
        if left[key] != right[key]:
            raise Conflict(f"Incompatible selections for {key}: {left[key]} and {right[key]}")
    return {**left, **right}


@dataclass(frozen=True)
class StageRequest:
    """Stage keys and corresponding Conan names are supplied by the flow."""

    primary: Ref
    package_id: str
    requested: str
    packages: Mapping[str, str]
    constraints: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.primary.revision:
            raise InvalidPackage(f"Stage selection needs a published primary: {self.primary}")
        self._check_packages()
        self._check_constraints()

    def _check_packages(self) -> None:
        if len(set(self.packages.values())) != len(self.packages):
            raise InvalidPackage("Each stage needs distinct package coordinates")
        for package in self.packages.values():
            ref = Ref(f"{package}/{self.primary.version}")
            if not ref.type or (ref.namespace, ref.component) != (
                self.primary.namespace,
                self.primary.component,
            ):
                raise InvalidPackage(f"Invalid stage package {package} for {self.primary}")

    def _check_constraints(self) -> None:
        unknown = ({self.requested} | self.constraints.keys()) - self.packages.keys()
        if unknown:
            raise InvalidPackage(f"Unknown stages for {self.primary}: {sorted(unknown)}")
        for stage, version in self.constraints.items():
            ref = Ref(f"{self.packages[stage]}/{version}")
            if ref.revision:
                raise InvalidPackage(f"Expected a stage version for {stage}, got {version}")


class StagePins(BaseModel):
    """The RTL identity and exact stage binaries in one compatible history."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    primary: str
    package_id: str = Field(pattern=r"^[a-z0-9]+$")
    stages: dict[str, str]

    @model_validator(mode="after")
    def _check(self) -> Self:
        root = Ref(self.primary)
        if not root.revision:
            raise ValueError(f"Expected an exact primary reference: {root}")
        for name, binary in self.stages.items():
            ref = stage_ref(binary)
            if (
                not name
                or not ref.type
                or (ref.namespace, ref.component) != (root.namespace, root.component)
            ):
                raise ValueError(f"Invalid stage {name} for {root}: {binary}")
        return self

    def merge(self, other: StagePins) -> StagePins:
        if (self.primary, self.package_id) != (other.primary, other.package_id):
            raise Conflict(f"Incompatible primary configurations: {self} and {other}")
        return self.model_copy(update={"stages": merge_pins(self.stages, other.stages)})

    def result(self, catalog: Catalog, stage: str) -> Record:
        """Fetch just one selected binary, bypassing editable substitutions."""
        if stage not in self.stages:
            raise InvalidPackage(f"Missing stage {stage} for {self.primary}")
        return catalog.get(self.stages[stage])


def stage_metadata(lineage: StagePins | None, macros: Mapping[str, StagePins]) -> dict[str, JSON]:
    data: dict[str, JSON] = {}
    if lineage:
        data["lineage"] = lineage.model_dump(mode="json")
    if macros:
        data["macro_selections"] = {name: p.model_dump(mode="json") for name, p in macros.items()}
    return data


class StageLock(BaseModel):
    """Exact choices for all hard macros used by a consumer."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    components: dict[str, StagePins]

    @classmethod
    def load(cls, path: Path) -> Self:
        try:
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)  # noqa: S506 - safe loader
            if not isinstance(data, dict) or "version" not in data:
                raise ValueError("Missing version")
            return cls.model_validate(data)
        except (ValueError, yaml.YAMLError, InvalidPackage) as error:
            raise InvalidPackage(f"Invalid stage lock {path}: {error}") from error

    def save(self, path: Path) -> None:
        text = yaml.safe_dump(self.model_dump(mode="json"), sort_keys=True)
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
            temporary = Path(out.name)
            out.write(text)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class StagePlan:
    """Resolve all macro choices once per consumer invocation."""

    requests: Mapping[str, StageRequest]
    path: Path
    inherited: Mapping[str, StagePins] = field(default_factory=dict)

    def pins(self, *, update: bool = False) -> Mapping[str, StagePins]:
        if update or not self.path.exists():
            return self.inherited
        locked = StageLock.load(self.path).components
        if locked.keys() != self.requests.keys():
            raise Conflict(f"Macro set differs from {self.path}. Run stage-lock --update")
        return merge_pins(locked, self.inherited)

    def resolve(self, catalog: Catalog, *, update: bool = False) -> StageLock:
        locked = self.pins(update=update)
        return StageLock(
            components={
                name: catalog.resolve_stages(request, lock=locked.get(name))
                for name, request in self.requests.items()
            }
        )
