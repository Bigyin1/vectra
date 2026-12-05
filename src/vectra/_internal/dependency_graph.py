"""Resolved dependencies, a working local root, ordering and lockfiles."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from ..api.errors import InvalidPackage
from ..api.records import LocalRecord, Record, Ref

if TYPE_CHECKING:
    from ..api.catalog import Catalog


@dataclass(init=False)
class Graph:
    """Resolve a package with Conan and optionally use an existing lockfile."""

    _records: tuple[LocalRecord | Record, ...]
    _dependencies: tuple[tuple[Ref, Ref], ...]

    def __init__(
        self,
        catalog: Catalog,
        record: LocalRecord | Ref,
        *,
        dependencies: tuple[Ref, ...] = (),
        lockfile: Path | None = None,
        recipe_file: Path | None = None,
    ) -> None:
        lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        self._catalog = catalog
        if isinstance(record, Ref):
            if dependencies:
                raise InvalidPackage("Published graph requirements come from its recipe")
            self._package = catalog._package(record).resolved_graph(lockfile)
        else:
            local = catalog._local_package(record, dependencies, lockfile, recipe_file=recipe_file)
            self._package = local.resolved
        self._records, self._dependencies = self._package.result
        self._root_ref = self._package.record.ref
        self._index = {record.ref: record for record in self._records}

    @property
    def catalog(self) -> Catalog:
        return self._catalog

    @property
    def record(self) -> LocalRecord | Record:
        """Return the working local root, or immutable metadata of a published root."""
        record = self._package.record
        if record.ref != self._root_ref:
            raise InvalidPackage("Local root coordinates changed; create a new Graph")
        return record

    @property
    def records(self) -> tuple[LocalRecord | Record, ...]:
        """Return records with the same working local root as record and info()."""
        _ = self.record
        return self._records

    def info(self, ref: Ref) -> LocalRecord | Record:
        """Read resolved metadata or the working local root, without package I/O."""
        ref = self._package.resolve_ref(ref)
        _ = self.record
        return self._index[ref]

    def dependencies(self, ref: Ref | None = None) -> tuple[Record, ...]:
        """Read direct dependencies of a node without fetching package contents."""
        root = self.record.ref
        selected = root if ref is None else self._package.resolve_ref(ref)
        records = []
        for target in self._neighbors[selected]:
            record = self._index[target]
            if isinstance(record, Record):
                records.append(record)
        return tuple(records)

    def artifact(self, ref: Ref | None = None) -> Record:
        """Fetch only the selected artifact, or the root's if omitted."""
        return self._package.artifact(ref)

    @property
    def requirements(self) -> tuple[Ref, ...]:
        return tuple(self._neighbors[self._root_ref])

    def create_lockfile(self, path: str | Path) -> Path:
        """Save the resolved graph through Conan."""
        return self._package.create_lockfile(path)

    def get(self, refs: tuple[Ref, ...] | None = None) -> tuple[Record, ...]:
        """Fetch files for the given references or all resolved packages in Conan order."""
        return self._get(refs, with_sources=False)

    def get_with_sources(self, refs: tuple[Ref, ...] | None = None) -> tuple[Record, ...]:
        """Fetch files and sources for the given references or all resolved packages."""
        return self._get(refs, with_sources=True)

    def _get(self, refs: tuple[Ref, ...] | None, *, with_sources: bool) -> tuple[Record, ...]:
        _ = self.record
        selected = self._package.topological_refs if refs is None else refs
        return self._package.fetch(selected, with_sources=with_sources)

    @property
    def consumers_first(self) -> tuple[Ref, ...]:
        """Return the root and its dependencies in reverse Conan topological order."""
        return tuple(dict.fromkeys((self.record.ref, *reversed(self._package.topological_refs))))

    @property
    def edges(self) -> tuple[tuple[Ref, Ref], ...]:
        """Direct dependency links selected by Conan."""
        _ = self.record
        return self._dependencies

    @cached_property
    def _neighbors(self) -> dict[Ref, list[Ref]]:
        neighbors: dict[Ref, list[Ref]] = {ref: [] for ref in self._index}
        for source, target in self._dependencies:
            neighbors[source].append(target)
        return neighbors
