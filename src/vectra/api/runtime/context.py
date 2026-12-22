"""Read the inputs selected for one tool invocation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from frozendict import frozendict

from ..errors import InvalidPackage
from ..package import Interface, Package
from ..records import Record, Ref
from .dependencies import Dependencies

if TYPE_CHECKING:
    from ..catalog import Graph
    from ..recipes import PackageRecipe


@runtime_checkable
class _SourceVariables(Protocol):
    def source_variables_hook(self, directory: Path, /) -> Mapping[str, str]: ...


@dataclass(frozen=True, kw_only=True)
class Context:
    """Inputs shared by a transformation and development tools."""

    ref: Ref
    dev: bool = False
    parameters: Mapping[str, object] = field(default_factory=frozendict, repr=False)
    _resolve: Callable[[], Graph] = field(repr=False)
    _directory: Path | None = field(default=None, repr=False)
    _working: PackageRecipe | None = field(default=None, repr=False)

    @cached_property
    def _graph(self) -> Graph:
        """The shared Conan resolution for low-level queries and flow extensions."""
        return self._resolve()

    @property
    def recipe_dir(self) -> Path:
        """Directory of a working recipe. Published packages have no working tree."""
        if self._directory is None:
            raise InvalidPackage(f"{self.ref} has no working recipe directory")
        return self._directory

    @cached_property
    def package(self) -> Package:
        """Current project declaration or the selected release, with lazy file access."""
        if self._working is None:
            return self.dependencies._load((self.ref,), self._graph.reader)[0]
        project = self._working._publication_input()
        record = Record(
            self.ref,
            file_names=tuple(project.files),
            tags=frozenset(project.tags),
            interfaces=project.interfaces,
            payload=None if project.interfaces else project.payload,
            has_source=project.source is not None,
            options=self.options,
        )
        # A working declaration can lack data supplied by a future transformation.
        return Package(record._with_contents(files=project.files, source=project.source))

    def interface_type(self, package: Package, interface_id: str) -> type[Interface] | None:
        """Find the selected reader, including declarations on a multi-interface project."""
        if self._working and package.ref == self.ref:
            return next(
                (t for t in self._working.result_interfaces() if t.id == interface_id), None
            )
        return type(package).interface_type(interface_id)

    @property
    def working(self) -> bool:
        """True when the selected root is the project under development."""
        return self._working is not None

    def for_package(self, package: Package | Ref) -> Context:
        """Select a subtree without repeating the Conan resolution or download."""
        graph = self._graph.for_package(package)
        return Context(ref=graph.root_ref, _resolve=lambda: graph)

    def materialize(
        self, packages: Iterable[Package], *, sources: Iterable[Package] | None = None
    ) -> None:
        """Load exactly the selected packages, checking out only the requested sources."""
        items = tuple(packages)
        selected = self._materialization_refs(items)
        if sources is None:
            sources = (p for p in items if p.uses_sources)
        checkouts = {p.ref for p in sources}
        if checkouts.difference(p.ref for p in items):
            raise InvalidPackage("Requested sources must be part of the selection")
        self._graph._store.fetch(
            selected.values(), {selected[r] for r in checkouts if r in selected}
        )
        for package in items:
            if package.ref in selected:
                package._access.record = self._graph.artifact(selected[package.ref])
                package._access.load = None

    def _materialization_refs(self, packages: Iterable[Package]) -> dict[Ref, Ref]:
        selected = {}
        for package in packages:
            if self.working and package.ref == self.ref and package._access is self.package._access:
                continue
            selected[package.ref] = self._graph._selected_ref(package)
        return selected

    def source_directory(self, package: Package) -> Path | None:
        """Return the directory containing the recipe inside a materialized checkout."""
        if self.working and package.ref == self.ref:
            return self.recipe_dir if package.has_source else None
        if package.is_editable:
            project = self._graph._recipe(package.ref).project
            if project and not project.track_sources:
                return None
        if not package.has_source:
            return None
        return self._graph.recipe_source_directory(package._contents())

    def source_variables(
        self, package: Package, interface: type[Package], directory: Path
    ) -> Mapping[str, str]:
        """Run local path hooks in a working tree or use the consumer's reader."""
        owner: PackageRecipe | type[Package] | None = interface
        if self._working and package.ref == self.ref:
            owner = self._working
        elif package.is_editable:
            owner = self._graph._recipe(package.ref).project
        providers: tuple[object, ...] = (owner, type(package))
        for provider in providers:
            if isinstance(provider, _SourceVariables):
                return provider.source_variables_hook(directory)
        return {}

    @cached_property
    def options(self) -> Mapping[str, str]:
        """Conan options selected for this package."""
        return frozendict(self._graph.options(self.ref))

    @cached_property
    def dependencies(self) -> Dependencies:
        """Runtime dependencies of the package."""
        return Dependencies(self._graph, scope="runtime")

    @cached_property
    def build_inputs(self) -> Dependencies:
        """Build inputs in declaration order, private to this recipe."""
        return Dependencies(self._graph, scope="build")

    @cached_property
    def dev_inputs(self) -> Dependencies:
        """Inputs enabled only for development tools."""
        return Dependencies(self._graph, scope="dev")

    def built_from(
        self, result: Package | Ref, source: Package | Ref, *, direct: bool = False
    ) -> bool:
        """Match a recorded build ancestor, optionally requiring a direct build edge."""
        return self._graph._built_from(result, source, direct=direct)

    def require_pinned_inputs(self, *results: type[Package]) -> None:
        """Require direct build inputs for inherited pins of the specified formats."""
        missing = [
            f"{selection.pin} via {selection.source}"
            for selection in self._graph._inherited_pins()
            if any(result._matches(selection.pin) for result in results)
            and selection.pin.ref.package_name not in self.build_inputs
        ]
        if missing:
            raise InvalidPackage(
                f"{self.ref} requires these pinned packages as direct build inputs: "
                + ", ".join(missing)
            )

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""
