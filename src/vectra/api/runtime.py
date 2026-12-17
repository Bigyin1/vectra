"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING, ClassVar, TypeAlias, TypeVar

from typing_extensions import Self

from .. import timed
from .._internal.packages.graph import Graph
from .context import RecipeContext, RtlContext
from .errors import InvalidPackage
from .outputs import OutputKind, StagePackage
from .recipes import PackageRecipe, RtlRecipe, StageRecipe
from .records import JSON, Record, Ref
from .rtl import BuildContext, RtlPackage, SourceList, _prepared_sources
from .stages import StagePins, merge_pins, stage_key, validate_inputs

if TYPE_CHECKING:
    from .catalog import Catalog

__all__ = ["OutputKind", "RecipeContext", "RtlContext", "StageContext", "StagePackage", "run_stage"]

log = logging.getLogger(__name__)


InputPackage: TypeAlias = Record | RtlPackage | StagePackage
PackageT = TypeVar("PackageT", bound=InputPackage)


@dataclass(frozen=True)
class StageContext(RecipeContext, ABC):
    """Run a tool using the input and result types declared by its recipe."""

    recipe: ClassVar[type[StageRecipe]]
    primary: Ref
    upstream: Mapping[str, InputPackage]
    stage_dependencies: tuple[Record, ...]
    lockfile: Path

    @cached_property
    def _graph(self) -> Graph:
        return Graph(self.catalog, self.primary_ref, lockfile=self.lockfile)

    @property
    def primary_ref(self) -> Ref:
        return self.primary

    @classmethod
    def from_recipe(cls, catalog: Catalog, recipe: PackageRecipe) -> Self:
        """Resolve the declared upstream and private dependencies once, without running a tool."""
        expected = stage_key(cls.recipe.stage)
        actual = stage_key(recipe.stage) if isinstance(recipe, StageRecipe) else None
        if not isinstance(recipe, cls.recipe) or actual != expected:
            raise InvalidPackage(f"Expected stage {expected!r}, got {actual!r}")
        groups = cls.recipe.input_types()
        validate_inputs(
            expected, tuple(tuple(group) for group in groups), recipe.upstream_refs.keys()
        )
        parents = {
            key: parent
            for group in groups
            for key, parent in group.items()
            if key in recipe.upstream_refs
        }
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

    def primary_sources(self, *, target: str, exclude_macros: bool = False) -> SourceList:
        """Read a direct RTL input using the same graph as its physical dependencies."""
        rtl = self.upstream_package(RtlPackage)
        return _prepared_sources(
            self.catalog,
            rtl.ref,
            None,
            target,
            context=BuildContext(),
            config=None,
            exclude_macros=exclude_macros,
            graph=self._graph,
        )

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}

    @abstractmethod
    def run(self, directory: Path) -> dict[OutputKind, Path]:
        """Produce output files and return their roles and paths."""

    def execute(self, directory: Path) -> dict[OutputKind, Path]:
        """Run in the supplied directory and validate the declared outputs."""
        label = f"Running {stage_key(self.recipe.stage)} for primary {self.primary_ref}"
        with timed(label, logger=log):
            log.debug("Stage output directory: %s", directory)
            outputs = self.run(directory)
            self._validate_outputs(outputs)
        return outputs

    def _validate_outputs(self, outputs: Mapping[OutputKind, Path]) -> None:
        missing = self.recipe.result.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(role.value for role in missing))
            raise InvalidPackage(
                f"Stage {stage_key(self.recipe.stage)!r} is missing outputs: {names}"
            )
        for role, path in outputs.items():
            if role in self.recipe.result.external_outputs:
                if not path.is_absolute():
                    raise InvalidPackage(
                        f"External output {role.value!r} requires an absolute path"
                    )
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role.value!r} is not a regular file: {path}")
        log.info("Validated %d outputs from %s", len(outputs), stage_key(self.recipe.stage))


def _wrap(parent: type[PackageRecipe], record: Record) -> InputPackage:
    if issubclass(parent, StageRecipe):
        return parent.result(record)
    if issubclass(parent, RtlRecipe):
        return RtlPackage(record)
    return record


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    stage: type[StageContext],
    *,
    publish: bool = False,
) -> dict[OutputKind, Path] | Record:
    """Keep local results under .build or explicitly publish the validated result."""
    context = stage.from_recipe(catalog, recipe)
    if publish:
        return _publish_stage(recipe, context)
    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{stage_key(stage.recipe.stage)}-", dir=build_root))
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


def _publish_stage(recipe: PackageRecipe, context: StageContext) -> Record:
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    with TemporaryDirectory(prefix="vectra-stage-") as temporary:
        directory = Path(temporary)
        outputs = context.execute(directory)
        roles, files, external_names = _stage_outputs(outputs, context.recipe.result)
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
            selected_stages=context.selected_stages,
        )
