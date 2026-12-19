"""Stage names and component result requests."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from typing_extensions import Self

from ...api.errors import InvalidPackage
from ..packages.references import Ref

if TYPE_CHECKING:
    from ...api.recipes import Component
    from ...api.runtime import Stage


def stage_map(stages: Iterable[Stage], label: str) -> dict[str, Stage]:
    """Preserve typed declarations while enforcing distinct names within each use."""
    from ...api.runtime import Stage

    result = {}
    for stage in stages:
        if not isinstance(stage, Stage):
            raise InvalidPackage(f"Expected a Stage object for {label}, got {stage!r}")
        if stage.name in result:
            raise InvalidPackage(f"Duplicate {label} stage {stage.name!r}")
        result[stage.name] = stage
    return result


def requested_results(requests: Mapping[str, Mapping[Stage, str]]) -> dict[str, dict[str, str]]:
    """Store result requests by stage name without serializing the flow."""
    from ...api.package import Package

    result = {}
    for name, stages in requests.items():
        if not stages:
            raise InvalidPackage(f"Specify at least one result for {name}")
        definitions = stage_map(stages, f"result for {name}")
        if any(not issubclass(stage.result, Package) for stage in stages):
            raise InvalidPackage(f"Expected downstream stages in component_results for {name}")
        result[name] = {key: stages[stage] for key, stage in definitions.items()}
    return result


@dataclass(frozen=True)
class ComponentStages:
    """Explicit requests for results of one exact primary configuration."""

    primary: Ref
    package_id: str
    packages: Mapping[str, str]
    results: Mapping[str, str]

    @classmethod
    def from_component(
        cls,
        component: Component,
        ref: Ref,
        package_id: str,
        results: Mapping[str, str],
    ) -> Self:
        """Map result names to published packages without reconstructing the producer graph."""
        primary = component.primary
        if primary.name in results:
            raise InvalidPackage(f"Primary stage {primary.name!r} cannot be a downstream result")
        return cls(
            ref,
            package_id,
            {key: component.package_name(ref.package_name, key) for key in results},
            results,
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

    def _check_packages(self) -> None:
        if len(set(self.packages.values())) != len(self.packages):
            raise InvalidPackage("Each stage needs distinct package coordinates")
        for package in self.packages.values():
            ref = Ref.from_fields(package, self.primary.version)
            if ref.package_name == self.primary.package_name:
                raise InvalidPackage(f"Invalid stage package {package} for {self.primary}")
