"""Read inputs from one Conan graph shared by the tools in a context."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from tempfile import mkdtemp
from typing import TYPE_CHECKING, Any, TypeVar, cast

from frozendict import deepfreeze, frozendict
from typing_extensions import Self

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.publication.release import pin_dependencies, publish
from ..errors import Conflict, InvalidPackage
from ..package import Package
from ..recipes import PackageRecipe
from ..records import Record, Ref

if TYPE_CHECKING:
    from ..catalog import Catalog, Graph
    from .stage import Stage, StageResult

T = TypeVar("T", bound=Package)


class Dependencies(Mapping[str, Package]):
    """Direct inputs by name or exact result class. Fetch files only on demand."""

    def __init__(self, graph: Graph, *, upstream: bool) -> None:
        self._graph = graph
        self._packages: dict[Ref, Package] = {}
        self._group = "upstream" if upstream else "dependencies"
        names = graph._upstream_names
        direct = {item.ref.package_name: item.ref for item in graph.dependencies()}
        self._direct = {key: ref for key, ref in direct.items() if (key in names) == upstream}
        self._complete = len(self._direct) == len(direct)

    def __iter__(self) -> Iterator[str]:
        return iter(self._direct)

    def __len__(self) -> int:
        return len(self._direct)

    def __contains__(self, name: object) -> bool:
        return name in self._direct

    def _reader(self, ref: Ref) -> type[Package]:
        recipe = self._graph.loaded_recipe(ref)
        if isinstance(recipe, PackageRecipe) and recipe.stage is not None:
            return recipe.stage.result
        return Package

    def _load(self, refs: Iterable[Ref]) -> tuple[Package, ...]:
        """Check the selected contracts before fetching any of their contents."""
        selected = tuple(refs)
        readers = {ref: self._reader(ref) for ref in selected if ref not in self._packages}
        sources = []
        for ref, reader in readers.items():
            info = self._graph.info(ref)
            reader._check_input(info)
            if reader._source_policy != "none" and info.has_source:
                sources.append(ref)
        if sources:
            self._graph.get(tuple(sources), with_sources=True)
        for ref, reader in readers.items():
            self._packages[ref] = reader(self._graph.artifact(ref))
        return tuple(self._packages[ref] for ref in selected)

    def __getitem__(self, name: str) -> Package:
        return self._load((self._direct[name],))[0]

    def one(self, result: type[T], *, name: str | None = None) -> T:
        """Require one direct input. Ambiguity never selects an arbitrary package."""
        matches = [
            ref
            for key, ref in self._direct.items()
            if (name is None or key == name) and self._reader(ref) is result
        ]
        if len(matches) != 1:
            requested = f" named {name!r}" if name else ""
            raise InvalidPackage(
                f"{self._graph.root_ref} requires exactly one {result.__name__}{requested}. "
                f"Matches: {', '.join(map(str, matches)) or 'none'}. "
                f"Direct inputs in ctx.{self._group}: {', '.join(self._direct) or 'none'}"
            )
        return cast(T, self._load(matches)[0])

    def all(self, result: type[T]) -> tuple[T, ...]:
        """Get all direct packages declaring this result type."""
        matches = (ref for ref in self._direct.values() if self._reader(ref) is result)
        return cast(tuple[T, ...], self._load(matches))

    def topological(self) -> tuple[Package, ...]:
        """Read the closure of this group's direct inputs in dependency order."""
        if not self._direct:
            return ()
        if not self._complete:
            return self._load(item.ref for item in self._graph.walk(self._direct.values()))
        return self._load(
            ref for ref in self._graph.topological_refs if ref != self._graph.root_ref
        )

    def is_ancestor(self, ancestor: Ref, descendant: Ref) -> bool:
        """Check strict reachability in this graph, without fetching files."""
        graph = self._graph
        if ancestor == graph.root_ref:
            return False
        target = graph.resolve_ref(ancestor)
        children = graph.dependencies(
            None if descendant == graph.root_ref else graph.resolve_ref(descendant)
        )
        return any(item.ref == target for item in graph.walk(child.ref for child in children))


@dataclass(frozen=True, kw_only=True)
class RecipeContext:
    """A read-only view of the inputs of a published or working package."""

    catalog: Catalog
    ref: Ref

    @cached_property
    def graph(self) -> Graph:
        return self.catalog.resolve(self.ref)

    @cached_property
    def dependencies(self) -> Dependencies:
        """Regular requirements and any enabled development inputs."""
        return Dependencies(self.graph, upstream=False)

    @cached_property
    def upstream(self) -> Dependencies:
        """Direct results from earlier stages, selected explicitly by the recipe."""
        return Dependencies(self.graph, upstream=True)


@dataclass(frozen=True, kw_only=True)
class StageContext(RecipeContext):
    """The working package, its resolved inputs and any flow-specific tools."""

    recipe: PackageRecipe
    dev: bool = False
    _declared_stage: Stage | None = field(repr=False)
    _origin: object = field(default_factory=object, init=False, repr=False, compare=False)
    _lock: bytes | None = field(default=None, repr=False)

    @property
    def stage(self) -> Stage:
        if self._declared_stage is None:
            raise InvalidPackage(f"{self.ref} has no declared stage")
        return self._declared_stage

    @property
    def recipe_dir(self) -> Path:
        return Path(self.recipe.recipe_folder)

    @property
    def lockfile(self) -> Path:
        return self.recipe.lockfile

    @cached_property
    def options(self) -> Mapping[str, str]:
        return frozendict(self.graph.options(self.ref))

    @cached_property
    def graph(self) -> Graph:
        return self.recipe._resolve(self.catalog, dev=self.dev)

    @classmethod
    def _from_recipe(cls, catalog: Catalog, recipe: PackageRecipe, **options: Any) -> Self:
        """Capture a working invocation without running a transformation."""
        lock = recipe.lockfile.read_bytes() if recipe.lockfile.is_file() else None
        context = cls(
            catalog=catalog,
            ref=recipe._package_ref,
            recipe=recipe,
            _declared_stage=recipe.stage,
            _lock=lock,
            **options,
        )
        context.validate_inputs()
        return context

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""

    def run(self, directory: Path | None = None) -> StageResult:
        """Run once with these inputs and validate the prepared result."""
        if directory is None:
            root = self.recipe_dir / ".build"
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{self.stage.name}-", dir=root))
        else:
            directory.mkdir(parents=True, exist_ok=True)
        result = self.stage._transform(self, directory)
        self._check_result(result)
        self.stage.result._validate_outputs(
            self.stage.name, result.outputs, result.metadata, result.external_outputs
        )
        return replace(
            result,
            outputs=frozendict(result.outputs),
            metadata=deepfreeze(dict(result.metadata)),
            external_outputs=self.stage.result._external_roles | result.external_outputs,
            _origin=self._origin,
        )

    def _check_result(self, result: StageResult) -> None:
        if result._origin is not None and result._origin is not self._origin:
            raise InvalidPackage("Publish this result through the context that ran the stage")
        reader = self._declared_stage.result if self._declared_stage else Package
        if result._package is not None and result._package is not reader:
            raise InvalidPackage(f"Expected {reader.__name__}, got {result._package.__name__}")
        if "outputs" in result.metadata:
            raise InvalidPackage("Stage metadata reserves the outputs key")

    def publish(self, result: StageResult | None = None) -> Record:
        """Publish prepared files against the inputs resolved for this context."""
        if self.dev:
            raise InvalidPackage("Cannot publish from a development context")
        if self.recipe.stage is not self._declared_stage:
            raise Conflict("The recipe stage changed during the run. Open a new context.")
        if result is not None:
            self._check_result(result)
        record = self.recipe._publication_input(result)
        if self._declared_stage is not None:
            self.stage._prepare_files(record, generated=result is not None)
        self.recipe._prepare_publication_files(record.files, record.external_names)
        if not self.lockfile.is_file() or self.lockfile.read_bytes() != self._lock:
            raise Conflict(f"{self.lockfile} changed during the stage. Run the stage again.")
        validate_release_lockfile(self.lockfile)
        direct = self.recipe._references
        dependencies = pin_dependencies(self.graph, direct) if direct else ()
        return publish(
            self.catalog,
            self.recipe_dir / "conanfile.py",
            record,
            dependencies=dependencies,
            lockfile=self.lockfile,
        )
