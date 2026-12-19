"""Pinned stage binaries and primary-owned lock snapshots."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal, TypeVar

import yaml  # type: ignore[import-untyped]
from frozendict import frozendict
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)
from typing_extensions import Self

from ...api.errors import Conflict, InvalidPackage
from ..packages.references import Ref, binary_recipe
from ..yaml import UniqueKeyLoader

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ...api.records import Record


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


class _Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @field_validator("stages", "components", check_fields=False)
    @classmethod
    def _freeze(cls, value: Mapping[str, T]) -> Mapping[str, T]:
        return frozendict(value)

    @field_serializer("stages", "components", check_fields=False)
    def _serialize(self, value: Mapping[str, object]) -> dict[str, object]:
        return dict(value)


class StagePins(_Snapshot):
    """The primary identity and exact stage binaries in one compatible history."""

    primary: str
    package_id: str = Field(pattern=r"^[a-z0-9]+$")
    stages: Mapping[str, str]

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
        return self._extend({name: binary})

    def check_versions(self, constraints: Mapping[str, str]) -> None:
        """Validate exact versions, allowing pending stages in a partial snapshot."""
        for name, version in constraints.items():
            if name not in self.stages:
                continue
            if version != "latest" and stage_ref(self.stages[name]).version != version:
                raise Conflict(
                    f"Locked selection for {self.primary} conflicts with {name}/{version}"
                )

    def merge(self, other: StagePins) -> StagePins:
        if (self.primary, self.package_id) != (other.primary, other.package_id):
            raise Conflict(f"Incompatible primary configurations: {self} and {other}")
        return self._extend(other.stages)

    def _extend(self, stages: Mapping[str, str]) -> Self:
        merged = merge_pins(self.stages, stages)
        return self.model_copy(update={"stages": frozendict(merged)})

    def consumed(self, name: str, record: Record) -> StagePins:
        """Keep exactly the result read by a tool and its published predecessors."""
        lineage = record._metadata.lineage
        if lineage is None:
            raise InvalidPackage(f"Missing stage lineage for {record.ref}")
        if self.merge(lineage) != self:
            raise Conflict(f"History of {record.ref} exceeds the selection for {self.primary}")
        return lineage.with_stage(name, self.stages[name])

    def require_binaries(self, catalog: Catalog) -> None:
        """Check availability of the entire history before saving or publishing it."""
        from ..conan.registry import require_binary

        for binary in self.stages.values():
            require_binary(catalog._client, binary)

    def result(
        self,
        catalog: Catalog,
        stage: str,
        *,
        with_sources: bool = False,
        check: Callable[[Record], None] | None = None,
    ) -> Record:
        """Fetch just one selected binary, bypassing editable substitutions."""
        if stage not in self.stages:
            raise InvalidPackage(
                f"Missing stage {stage} for {self.primary}. "
                "Check component_results or run stage-lock --update"
            )
        return catalog._get_binary(self.stages[stage], with_sources=with_sources, check=check)


def merge_selections(
    left: Mapping[str, StagePins], right: Mapping[str, StagePins]
) -> dict[str, StagePins]:
    """Two tools may have used different results of the same component."""
    merged = dict(left)
    for name, pins in right.items():
        merged[name] = left[name].merge(pins) if name in left else pins
    return merged


class LockedStages(_Snapshot):
    """A primary configuration and its published or pending results."""

    primary: str
    package_id: str
    stages: Mapping[str, str | None]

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


class StageLock(_Snapshot):
    """The snapshot owned by a primary recipe."""

    version: Literal[2] = 2
    components: Mapping[str, LockedStages]

    @classmethod
    def _load_if_present(cls, path: Path) -> Self | None:
        data = cls.read_bytes(path)
        return cls.parse(path, data) if data is not None else None

    @staticmethod
    def read_bytes(path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise InvalidPackage(f"Cannot read stage lock {path}: {error}") from error

    @classmethod
    def load(cls, path: Path) -> Self:
        return cls.parse(path, path.read_bytes())

    @classmethod
    def parse(cls, path: Path, content: bytes) -> Self:
        try:
            data = yaml.load(content.decode("utf-8"), Loader=UniqueKeyLoader)  # noqa: S506 - safe loader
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
