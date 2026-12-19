"""Stage input contracts and component result requests."""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from typing_extensions import Self

from ..._internal.packages.references import Ref
from ..errors import InvalidPackage
from .lock import LockedStages, StagePins

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..recipes import ComponentRecipe
    from ..records import Record
    from ..runtime import Stage


InputGroups = tuple[tuple[str, ...], ...]


def stage_key(name: str | Stage) -> str:
    """Use a string enum's value also on Python 3.10."""
    if not isinstance(name, str):
        from ..runtime import Stage

        if not isinstance(name, Stage):
            raise InvalidPackage(f"Expected a stage or stage name, got {name!r}")
        return name.name
    return str(name.value) if isinstance(name, Enum) else name


def validate_inputs(stage: str, groups: InputGroups, actual: Set[str]) -> None:
    matched = [actual & set(group) for group in groups]
    if (
        len(actual) != len(groups)
        or any(len(group) != 1 for group in matched)
        or {name for group in matched for name in group} != actual
    ):
        expected = tuple(" or ".join(group) for group in groups)
        raise InvalidPackage(
            f"Stage {stage!r} requires upstream stages {expected}, got {tuple(actual)}"
        )


@dataclass(frozen=True)
class ComponentStages:
    """Explicit requests for results of one exact primary configuration."""

    primary: Ref
    package_id: str
    packages: Mapping[str, str]
    results: Mapping[str, str]
    definitions: Mapping[str, Stage] = field(default_factory=dict, repr=False)

    @classmethod
    def from_recipe(
        cls,
        recipe: type[ComponentRecipe],
        ref: Ref,
        package_id: str,
        results: Mapping[str, str],
    ) -> Self:
        """Map result names to published packages without reconstructing the producer graph."""
        definitions = {s.name: s for s in recipe.stages}
        return cls(
            ref,
            package_id,
            {key: recipe.package_name(ref.package_name, key) for key in definitions},
            results,
            definitions,
        )

    def __post_init__(self) -> None:
        if not self.primary.revision:
            raise InvalidPackage(f"Stage selection needs a published primary: {self.primary}")
        self._check_packages()
        if not self.results:
            raise InvalidPackage(f"Specify at least one result for {self.primary}")
        if unknown := self.results.keys() - self.packages.keys():
            raise InvalidPackage(f"Unknown stages for {self.primary}: {sorted(unknown)}")
        for stage, version in self.results.items():
            if not isinstance(version, str) or Ref(f"{self.packages[stage]}/{version}").revision:
                raise InvalidPackage(f"Expected a stage version for {stage}, got {version}")

    def producer(self, kind: type, pins: StagePins) -> Stage:
        """Prefer explicitly requested results to matching predecessors."""
        choices = [s for s in self.definitions.values() if issubclass(s.result, kind)]
        matches = [s for s in choices if s.name in self.results] or [
            s for s in choices if s.name in pins.stages
        ]
        if not matches:
            names = " or ".join(s.name for s in choices)
            raise InvalidPackage(f"Missing stage {names} for {self.primary}")
        if len(matches) != 1:
            raise InvalidPackage(
                f"Ambiguous {kind.__name__} for {self.primary}: {[s.name for s in matches]}. "
                "Select a specific stage with ComponentStages.result()"
            )
        return matches[0]

    def result(
        self,
        catalog: Catalog,
        stage: str | Stage | None = None,
        *,
        lock: LockedStages | None = None,
    ) -> Record:
        """Fetch one requested result or a specific published predecessor."""
        if stage is None:
            if len(self.results) != 1:
                raise InvalidPackage(f"Specify a stage for {self.primary}: {list(self.results)}")
            stage = next(iter(self.results))
        pins = catalog.resolve_stages(self, lock=lock, partial=True)
        return pins.result(catalog, stage_key(stage))

    def _check_packages(self) -> None:
        if len(set(self.packages.values())) != len(self.packages):
            raise InvalidPackage("Each stage needs distinct package coordinates")
        for package in self.packages.values():
            ref = Ref.from_fields(package, self.primary.version)
            if ref.package_name == self.primary.package_name:
                raise InvalidPackage(f"Invalid stage package {package} for {self.primary}")
