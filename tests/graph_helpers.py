"""Anonymous Conan consumers for tests of the dependency graph."""

from __future__ import annotations

from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from tests.fixture_publication import save_lockfile
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.graph import Graph as ResolvedGraph
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput

if TYPE_CHECKING:
    from vectra._internal.packages.catalog import Catalog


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
        local = None
        consumer = None
        if isinstance(record, Ref):
            if dependencies:
                raise InvalidPackage("Published graph requirements come from its recipe")
            dependencies = (record,)
        else:
            local = record.ref
            if local.revision is not None:
                raise InvalidPackage("A local package root must not specify a revision")
            if not dependencies:
                consumer = Path(__file__).with_name("empty_consumer.txt")
        resolve = catalog._client.install if install else catalog._client.graph
        self._native = resolve(
            consumer,
            requires=tuple(map(str, dependencies)),
            lockfile=lockfile,
            update=(
                lockfile is None
                and catalog._client.remote is not None
                and any(dep.revision is None for dep in dependencies)
            ),
        )
        super().__init__(catalog._client, self._native, local=local, installed=install)

    @property
    def record(self) -> Record:
        return self.info(self.root_ref)

    @cached_property
    def records(self) -> tuple[Record, ...]:
        return tuple(self.info(ref) for ref in sorted(self.consumers_first) if ref != self._local)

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
        save_lockfile(self._native, output)
        return output
