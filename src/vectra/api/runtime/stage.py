"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

from collections.abc import ItemsView, Iterator, KeysView, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, overload

from frozendict import deepfreeze, frozendict
from typing_extensions import Self, TypeVar

from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import upstream_history
from ..._internal.publication.inputs import PackageInput
from ..._internal.stages import StageLock, StagePins
from ..._internal.stages.local import result_directory, save_result
from ..errors import InvalidPackage
from ..package import Package
from ..recipes import StageRecipe
from ..records import JSON, Record, Ref
from .components import PrivatePackages
from .context import RecipeContext
from .definition import Stage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from .definition import StageResult


ResultT = TypeVar("ResultT", bound=Package)
DefaultT = TypeVar("DefaultT", default=None)


class Upstream(Mapping[str | Stage, Package]):
    """Direct inputs keyed by producer name or a typed stage."""

    def __init__(self, inputs: Mapping[str, Package] | None = None) -> None:
        self._inputs: Mapping[str, Package] = frozendict(inputs or {})

    def __iter__(self) -> Iterator[str]:
        return iter(self._inputs)

    def __len__(self) -> int:
        return len(self._inputs)

    def items(self) -> ItemsView[str, Package]:
        return self._inputs.items()

    def keys(self) -> KeysView[str]:
        return self._inputs.keys()

    @overload
    def __getitem__(self, key: Stage[ResultT]) -> ResultT: ...

    @overload
    def __getitem__(self, key: str) -> Package: ...

    def __getitem__(self, key: Stage | str) -> Package:
        if not isinstance(key, Stage):
            return self._inputs[key]
        package = self._inputs[key.name]
        key._check_result_type(type(package))
        return package

    @overload
    def get(self, key: Stage[ResultT], default: DefaultT = ..., /) -> ResultT | DefaultT: ...

    @overload
    def get(self, key: str | Stage, default: DefaultT = ..., /) -> Package | DefaultT: ...

    def get(
        self, key: Stage | str, default: DefaultT | None = None, /
    ) -> Package | DefaultT | None:
        return super().get(key, default)


@dataclass(frozen=True, kw_only=True)
class StageContext(RecipeContext):
    """Inputs and execution of one working stage, including a component's primary."""

    recipe: StageRecipe
    stage: Stage
    upstream: Upstream = field(default_factory=Upstream)
    _origin: object = field(default_factory=object, init=False, repr=False, compare=False)
    _inputs: PackageInput | None = field(default=None, repr=False)
    _resolved: Graph | None = field(default=None, repr=False)
    _lock: bytes | None = field(default=None, repr=False)
    _components_lock: bytes | None = field(default=None, repr=False)

    @property
    def is_primary(self) -> bool:
        return self._working_primary is not None

    @property
    def ref(self) -> Ref:
        """Coordinates of the result being produced."""
        return self.recipe._package_ref

    @property
    def recipe_dir(self) -> Path:
        return Path(self.recipe.recipe_folder)

    @property
    def lockfile(self) -> Path:
        return self.recipe.lockfile

    @cached_property
    def private(self) -> PrivatePackages:
        """Own requirements, excluding component dependencies of the primary."""
        graph = self._resolved or self.graph
        refs = tuple(graph.resolve_ref(Ref(value)) for value in self.recipe.requires_packages)
        if self.is_primary:
            refs = tuple(ref for ref in refs if not graph.info(ref).is_primary)
        return PrivatePackages(graph, refs)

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
        working = recipe if recipe.is_primary else None
        graph = record = None
        upstream = Upstream()
        if working is not None:
            primary = working._package_ref
        else:
            graph = recipe._resolve(catalog)
            record = upstream_history(recipe._publication_input(), graph)
            upstream = Upstream(
                {
                    stage.name: stage._load(graph, recipe.upstream_refs[stage.name])
                    for stage in recipe.upstream
                }
            )
            roots = {item.primary_ref for item in upstream.values()}
            primary_ref = next(iter(roots), None)
            if primary_ref is None or len(roots) != 1:
                raise InvalidPackage("Stage inputs must share one primary release")
            primary = primary_ref
        context = cls(
            catalog,
            primary,
            _working_primary=working,
            recipe=recipe,
            upstream=upstream,
            stage=recipe.stage,
            _inputs=record,
            _resolved=graph,
            _lock=lock,
            _components_lock=StageLock.read_bytes(recipe.stage_lockfile)
            if working is not None
            else None,
            **options,
        )

        context.validate_inputs()
        return context

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""

    def run(self, directory: Path | None = None) -> StageResult:
        """Run and validate the stage. The default directory also selects it for workspace use."""
        from tempfile import mkdtemp

        from .execution import _result_input

        producer = None
        if directory is None:
            producer = (self._resolved or self.graph)._package(self.ref)
            root = result_directory(producer) / "runs"
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{self.stage.name}-", dir=root))
        else:
            directory.mkdir(parents=True, exist_ok=True)
        try:
            result = self.stage._transform(self, directory)
            self._check_result(result)
            prepared = replace(
                result,
                outputs=frozendict(result.outputs),
                metadata=deepfreeze(dict(result.metadata)),
                external_outputs=frozenset(result.external_outputs),
                _origin=self._origin,
                _selected_stages=frozendict(self._selected_stages),
            )
            if producer is not None:
                record = _result_input(self, self.recipe._publication_input(), prepared)
                save_result(producer, self.stage.name, record)
            return prepared
        finally:
            # Cached packages remain available, including after a failed attempt.
            self._selected_stages.clear()

    def _check_result(self, result: StageResult) -> None:
        if result._origin is not None and result._origin is not self._origin:
            raise InvalidPackage("Publish this result through the context that ran the stage")
        self.stage._validate_result(result)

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
