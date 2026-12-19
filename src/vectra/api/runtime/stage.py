"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, overload

from frozendict import frozendict
from typing_extensions import Self

from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import upstream_history
from ..._internal.publication.inputs import PackageInput
from ..._internal.stages import StagePins
from ..errors import InvalidPackage
from ..package import Package
from ..recipes import ComponentRecipe, StageRecipe
from ..records import JSON, Record, Ref
from .context import RecipeContext
from .definition import InputPackage, Stage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from .definition import StageResult


ResultT = TypeVar("ResultT", bound=InputPackage)
PackageT = TypeVar("PackageT")


class Upstream(frozendict[str, InputPackage]):
    """Direct inputs keyed by producer name, also accessible by their contract."""

    @overload
    def __getitem__(self, key: Stage[ResultT]) -> ResultT: ...

    @overload
    def __getitem__(self, key: str) -> InputPackage: ...

    def __getitem__(self, key: Stage | str) -> InputPackage:
        if isinstance(key, str):
            return super().__getitem__(key)
        package = super().__getitem__(key.name)
        key._check_reader(package)
        return package

    def one(self, package_type: type[PackageT]) -> PackageT:
        """Get the input matching a declared parent type."""
        matches = [item for item in self.values() if isinstance(item, package_type)]
        if len(matches) != 1:
            raise InvalidPackage(
                f"Expected one upstream {package_type.__name__}, found {len(matches)}"
            )
        package = matches[0]
        if isinstance(package, Package):
            package._check_contract(package_type)
        return package


@dataclass(frozen=True, kw_only=True)
class StageContext(RecipeContext):
    """Inputs and execution of one working stage, including a component's primary."""

    recipe: StageRecipe
    definition: Stage
    upstream: Upstream = field(default_factory=Upstream)
    _inputs: PackageInput | None = field(default=None, repr=False)
    _resolved: Graph | None = field(default=None, repr=False)
    _lock: bytes | None = field(default=None, repr=False)

    @property
    def is_primary(self) -> bool:
        return isinstance(self.recipe, ComponentRecipe)

    @property
    def ref(self) -> Ref:
        """Coordinates of the result being produced."""
        return self.recipe._package_ref

    @property
    def primary_ref(self) -> Ref:
        return self.primary if isinstance(self.primary, Ref) else self.primary._package_ref

    @property
    def recipe_dir(self) -> Path:
        return Path(self.recipe.recipe_folder)

    @property
    def lockfile(self) -> Path:
        return self.recipe.lockfile

    @cached_property
    def private(self) -> Mapping[str, Record]:
        """Own requirements, excluding component dependencies of the primary."""
        if not self.recipe.requires_packages:
            return frozendict()
        graph = self._resolved or self.graph
        refs = (Ref(value) for value in self.recipe.requires_packages)
        return frozendict(
            (ref.package_name, graph.artifact(ref))
            for ref in refs
            if not self.is_primary or not graph.info(ref).is_primary
        )

    @cached_property
    def options(self) -> Mapping[str, str]:
        """Resolved Conan options of this stage, including profile overrides."""
        graph = self._resolved or self.graph
        return frozendict(graph.options(self.ref))

    @cached_property
    def _graph(self) -> Graph:
        if self._resolved is None:
            return self.catalog.resolve(self.recipe)
        return self._resolved.for_component(self.primary_ref)

    @classmethod
    def _from_recipe(cls, catalog: Catalog, recipe: StageRecipe, **options: object) -> Self:
        """Capture a working invocation without running a transformation."""
        lock = recipe.lockfile.read_bytes() if recipe.lockfile.is_file() else None
        if isinstance(recipe, ComponentRecipe):
            return cls(
                catalog,
                recipe,
                recipe=recipe,
                definition=recipe.definition,
                upstream=Upstream(),
                _inputs=None,
                _resolved=None,
                _lock=lock,
                **options,
            )
        graph = recipe._resolve(catalog)
        record = upstream_history(recipe._publication_input(), graph)
        upstream = Upstream({stage.name: _load(recipe, graph, stage) for stage in recipe.upstream})
        roots = {item.primary_ref for item in upstream.values()}
        primary = next(iter(roots), None)
        if primary is None or len(roots) != 1:
            raise InvalidPackage("Stage inputs must share one primary release")
        return cls(
            catalog,
            primary,
            recipe=recipe,
            upstream=upstream,
            definition=recipe.definition,
            _inputs=record,
            _resolved=graph,
            _lock=lock,
            **options,
        )

    def run(self, directory: Path | None = None) -> StageResult:
        """Run once with these inputs and validate the prepared result."""
        from tempfile import mkdtemp

        if directory is None:
            root = self.recipe_dir / ".build"
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{self.definition.name}-", dir=root))
        else:
            directory.mkdir(parents=True, exist_ok=True)
        result = self.definition._transform(self, directory)
        self.definition._validate_result(result)
        return result

    def publish(self, result: StageResult | None = None) -> Record:
        """Publish prepared files against the inputs resolved for this context."""
        from .execution import _publish_stage

        return _publish_stage(self, result)

    @property
    def _inherited_stages(self) -> Mapping[str, StagePins]:
        return self._inputs.selected_stages if self._inputs else {}

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}


def _load(recipe: StageRecipe, graph: Graph, stage: Stage) -> InputPackage:
    ref = recipe.upstream_refs[stage.name]
    primary = recipe.component_recipe.definition
    producer = primary if stage.name == primary.name else stage
    package: InputPackage = producer._load(graph, ref)
    stage._check_reader(package)
    if recipe.definition.check_input:
        recipe.definition.check_input(package)
    return package
