"""Pinned stage binaries and primary-owned lock snapshots."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal, TypeVar

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import Self

from ..._internal.packages.references import Ref, binary_recipe
from ..._internal.yaml import UniqueKeyLoader
from ..errors import Conflict, InvalidPackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..records import Record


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


class StagePins(BaseModel):
    """The primary identity and exact stage binaries in one compatible history."""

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
            self._validate_stage(root, name, binary)
        return self

    @staticmethod
    def _validate_stage(root: Ref, name: str, binary: str) -> None:
        if not name or stage_ref(binary).package_name == root.package_name:
            raise ValueError(f"Invalid stage {name} for {root}: {binary}")

    def with_stage(self, name: str, binary: str) -> Self:
        """Extend a published history without replacing an earlier selection."""
        self._validate_stage(Ref(self.primary), name, binary)
        return self.model_copy(update={"stages": merge_pins(self.stages, {name: binary})})

    def check_versions(self, constraints: Mapping[str, str], *, partial: bool = True) -> None:
        """Validate exact versions, allowing pending stages in a partial snapshot."""
        for name, version in constraints.items():
            if partial and name not in self.stages:
                continue
            if name not in self.stages or (
                version != "latest" and stage_ref(self.stages[name]).version != version
            ):
                raise Conflict(
                    f"Locked selection for {self.primary} conflicts with {name}/{version}"
                )

    def merge(self, other: StagePins) -> StagePins:
        if (self.primary, self.package_id) != (other.primary, other.package_id):
            raise Conflict(f"Incompatible primary configurations: {self} and {other}")
        return self.model_copy(update={"stages": merge_pins(self.stages, other.stages)})

    def result(self, catalog: Catalog, stage: str) -> Record:
        """Fetch just one selected binary, bypassing editable substitutions."""
        if stage not in self.stages:
            raise InvalidPackage(
                f"Missing stage {stage} for {self.primary}. "
                "Check component_results or run stage-lock --update"
            )
        return catalog.get(self.stages[stage])


class LockedStages(BaseModel):
    """A primary configuration and its published or pending results."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    primary: str
    package_id: str
    stages: dict[str, str | None]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if "" in self.stages:
            raise ValueError("Empty stage name")
        self.pins()
        return self

    def pins(self) -> StagePins:
        return StagePins(
            primary=self.primary,
            package_id=self.package_id,
            stages={name: ref for name, ref in self.stages.items() if ref is not None},
        )

    def require(self, name: str) -> StagePins:
        if name not in self.stages:
            raise Conflict(f"Stage {name} is not declared in components.lock for {self.primary}")
        if self.stages[name] is None:
            raise InvalidPackage(
                f"{name} for {self.primary} was unavailable when locked. "
                "Run stage-lock --update in the primary project and republish it."
            )
        return self.pins()


class StageLock(BaseModel):
    """The snapshot owned by a primary recipe."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[2] = 2
    components: dict[str, LockedStages]

    @classmethod
    def _load_if_present(cls, path: Path) -> Self | None:
        try:
            return cls.load(path)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise InvalidPackage(f"Cannot read stage lock {path}: {error}") from error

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
