"""Anonymous Conan consumers for tests of the dependency graph."""

from __future__ import annotations

from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from tests.fixture_publication import save_lockfile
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
        install: bool = False,
    ) -> None:
        self.catalog = catalog
        lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        if isinstance(record, Ref):
            if dependencies:
                raise InvalidPackage("Published graph requirements come from its recipe")
            super().__init__(catalog, record, lockfile=lockfile, install=install)
            return
        if record.ref.revision is not None:
            raise InvalidPackage("A local package root must not specify a revision")
        resolve = catalog._client.install if install else catalog._client.graph
        graph = ResolvedConanGraph(
            resolve(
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
        self._initialize(catalog, record.ref, graph, installed=install, working=True)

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
        save_lockfile(self._native.native, output)
        return output
