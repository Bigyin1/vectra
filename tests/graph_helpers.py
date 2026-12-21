"""Anonymous Conan consumers for tests of the dependency graph."""

from __future__ import annotations

from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from vectra._internal.conan import lockfile as locks
from vectra._internal.conan.graph import ResolvedConanGraph
from vectra._internal.packages.graph import Graph as ResolvedGraph
from vectra._internal.publication import PackageInput
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog


class Graph(ResolvedGraph):
    def __init__(
        self,
        catalog: Catalog,
        record: PackageInput | Ref,
        *,
        dependencies: tuple[Ref, ...] = (),
        lockfile: Path | None = None,
        recipe_file: Path | None = None,
    ) -> None:
        self.catalog = catalog
        lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        if isinstance(record, Ref):
            if dependencies:
                raise InvalidPackage("Published graph requirements come from its recipe")
            super().__init__(catalog, record, lockfile=lockfile)
            return
        if record.ref.revision is not None:
            raise InvalidPackage("A local package root must not specify a revision")
        if recipe_file is not None:
            super().__init__(catalog, record.ref, lockfile=lockfile, recipe_file=recipe_file)
            return
        if any(dependency.without_revision() == record.ref for dependency in dependencies):
            raise InvalidPackage("A consumer cannot depend on itself")
        graph = ResolvedConanGraph(
            catalog._client.graph(
                None if dependencies else Path(__file__).with_name("empty_consumer.txt"),
                requires=tuple(map(str, dependencies)),
                lockfile=lockfile,
                update=(
                    lockfile is None
                    and catalog._client.remote is not None
                    and any(dep.revision is None for dep in dependencies)
                ),
            )
        )
        self._initialize(catalog, record.ref, graph, lockfile=lockfile, mode="working")

    @property
    def requirements(self) -> tuple[Ref, ...]:
        return tuple(record.ref for record in self.dependencies())

    @cached_property
    def edges(self) -> tuple[tuple[Ref, Ref], ...]:
        return tuple(
            sorted((ref, dep.ref) for ref in self.consumers_first for dep in self.dependencies(ref))
        )

    def create_lockfile(self, path: str | Path) -> Path:
        output = Path(path).expanduser().resolve()
        locks.save_lockfile(self._resolved.native, output)
        return output
