"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING, ClassVar, TypeAlias, TypeVar

from typing_extensions import Self

from .. import timed
from .errors import InvalidPackage
from .recipes import PackageRecipe, StageRecipe
from .records import JSON, Record, Ref
from .rtl import RtlPackage
from .stages import StagePins, merge_pins

if TYPE_CHECKING:
    from .catalog import Catalog

__all__ = ["OutputKind", "StageContext", "StagePackage", "run_stage", "stage_graph"]

log = logging.getLogger(__name__)


def _key(name: str) -> str:
    """Use the declared value of string enums, including on Python 3.10."""
    return str(name.value) if isinstance(name, Enum) else name


class OutputKind(str, Enum):
    """Base enum for the logical file roles defined by a flow."""


class StagePackage:
    """A tool stage result with typed access to its published files."""

    stage: ClassVar[str]
    required_outputs: ClassVar[frozenset[OutputKind]]
    external_outputs: ClassVar[frozenset[OutputKind]] = frozenset()

    def __init__(self, record: Record) -> None:
        payload = record.payload
        if not isinstance(payload, Mapping) or record.stage != _key(self.stage):
            raise InvalidPackage(f"{record.ref} is not a result of stage {_key(self.stage)!r}")
        primary = record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{record.ref} is missing the primary reference")
        self._record = record
        self.primary_ref = primary
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self._record.selected_stages

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def file(self, kind: OutputKind) -> Path:
        """Return the packaged or external path for an output role."""
        name = self._outputs.get(kind.value)
        if isinstance(name, str):
            path = self.files.get(name)
            if path is not None:
                return path
        raise InvalidPackage(f"Package {self.ref} does not provide {kind.value}")


InputPackage: TypeAlias = Record | RtlPackage | StagePackage
PackageT = TypeVar("PackageT", bound=InputPackage)


@dataclass(frozen=True)
class StageContext(ABC):
    """Implement run() and declare the result package and the types of its inputs."""

    result: ClassVar[type[StagePackage]]
    parents: ClassVar[tuple[type[InputPackage], ...]]

    catalog: Catalog
    primary_ref: Ref
    upstream: Mapping[str, InputPackage]
    stage_dependencies: tuple[Record, ...]
    lockfile: Path

    @classmethod
    def from_recipe(cls, catalog: Catalog, recipe: PackageRecipe) -> Self:
        """Resolve the declared upstream and private dependencies once, without running a tool."""
        expected = _key(cls.result.stage)
        actual = _key(recipe.stage) if isinstance(recipe, StageRecipe) else None
        if not isinstance(recipe, StageRecipe) or actual != expected:
            raise InvalidPackage(f"Expected stage {expected!r}, got {actual!r}")
        parents = {
            _key(parent.stage if issubclass(parent, StagePackage) else recipe.primary_stage): parent
            for parent in cls.parents
        }
        if len(parents) != len(cls.parents) or recipe.upstream_refs.keys() != parents.keys():
            raise InvalidPackage(f"Stage {expected!r} requires upstream stages {tuple(parents)}")
        dependencies = recipe.dependency_packages(catalog)
        upstream = {
            name: _wrap(parent, dependencies[recipe.upstream_refs[name]])
            for name, parent in parents.items()
        }
        roots = {
            package.primary_ref if isinstance(package, StagePackage) else package.ref
            for package in upstream.values()
        }
        if len(roots) != 1:
            raise InvalidPackage("Stage inputs must share one primary release")
        private = tuple(dependencies[Ref(value)] for value in recipe.requires_packages)
        return cls(catalog, roots.pop(), upstream, private, recipe.lockfile)

    def upstream_package(self, package_type: type[PackageT]) -> PackageT:
        """Get the input matching a declared parent type."""
        matches = [item for item in self.upstream.values() if isinstance(item, package_type)]
        if len(matches) != 1:
            raise InvalidPackage(
                f"Expected one upstream {package_type.__name__}, found {len(matches)}"
            )
        return matches[0]

    @property
    def inherited_stages(self) -> Mapping[str, StagePins]:
        """Merge implementation choices already fixed by the upstream stages."""
        inherited: dict[str, StagePins] = {}
        for package in self.upstream.values():
            if isinstance(package, StagePackage):
                inherited = merge_pins(inherited, package.selected_stages)
        return inherited

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        """Override to publish the component implementations used by this stage."""
        return {}

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}

    @abstractmethod
    def run(self, directory: Path) -> dict[OutputKind, Path]:
        """Produce output files and return their roles and paths."""

    def execute(self, directory: Path) -> dict[OutputKind, Path]:
        """Run in the supplied directory and validate the declared outputs."""
        label = f"Running {_key(self.result.stage)} for primary {self.primary_ref}"
        with timed(label, logger=log):
            log.debug("Stage output directory: %s", directory)
            outputs = self.run(directory)
            self._validate_outputs(outputs)
        return outputs

    def _validate_outputs(self, outputs: Mapping[OutputKind, Path]) -> None:
        missing = self.result.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(role.value for role in missing))
            raise InvalidPackage(f"Stage {_key(self.result.stage)!r} is missing outputs: {names}")
        for role, path in outputs.items():
            if role in self.result.external_outputs:
                if not path.is_absolute():
                    raise InvalidPackage(
                        f"External output {role.value!r} requires an absolute path"
                    )
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role.value!r} is not a regular file: {path}")
        log.info("Validated %d outputs from %s", len(outputs), _key(self.result.stage))


def _wrap(parent: type[InputPackage], record: Record) -> InputPackage:
    if issubclass(parent, (StagePackage, RtlPackage)):
        return parent(record)
    return record


def stage_graph(*stages: type[StageContext]) -> dict[str, tuple[str, ...]]:
    """Build the MultiStageComponent graph from the same types used for execution."""
    graph = {}
    for stage in stages:
        key = _key(stage.result.stage)
        if key in graph:
            raise InvalidPackage(f"Duplicate stage {key!r}")
        graph[key] = tuple(
            _key(parent.stage) for parent in stage.parents if issubclass(parent, StagePackage)
        )
    return graph


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    stage: type[StageContext],
    *,
    publish: bool = False,
) -> dict[OutputKind, Path] | Record:
    """Keep local results under .build or explicitly publish the validated result."""
    context = stage.from_recipe(catalog, recipe)
    selected = context.selected_stages
    for name, pins in selected.items():
        log.info("Resolved stage inputs for %s: %s", name, pins.stages)
    if publish:
        return _publish_stage(recipe, context, selected)
    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{_key(stage.result.stage)}-", dir=build_root))
    return context.execute(directory)


def _stage_outputs(
    outputs: dict[OutputKind, Path], package_type: type[StagePackage]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind.value: f"{kind.value}/{path.name}" if qualify else path.name
        for kind, path in outputs.items()
    }
    files = {roles[kind.value]: path for kind, path in outputs.items()}
    external_names = frozenset(
        roles[kind.value] for kind in package_type.external_outputs if kind in outputs
    )
    return roles, files, external_names


def _publish_stage(
    recipe: PackageRecipe, context: StageContext, selected: Mapping[str, StagePins]
) -> Record:
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    with TemporaryDirectory(prefix="vectra-stage-") as temporary:
        directory = Path(temporary)
        outputs = context.execute(directory)
        roles, files, external_names = _stage_outputs(outputs, context.result)
        if any(files[name].is_relative_to(directory) for name in external_names):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return recipe.publish(
            context.catalog,
            files=files,
            payload={"outputs": roles},
            external_names=external_names,
            dependencies=requirements,
            selected_stages=selected,
        )
