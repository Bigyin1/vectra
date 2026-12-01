"""Validation and projection of a native Conan graph, without package I/O."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cached_property
from pathlib import Path

from ..api.errors import InvalidPackage
from ..api.records import LocalRecord, Record, Ref
from .types import NativeGraph, NativePackage, declared_requirements

GraphData = tuple[tuple[LocalRecord | Record, ...], tuple[tuple[Ref, Ref], ...]]


class ResolvedConanGraph:
    """A native resolution with checked host dependencies and exact references."""

    def __init__(self, graph: NativeGraph) -> None:
        self.native = graph
        for node in graph.nodes:
            # Graph nodes own the recipe; dependency interfaces expose only resolved data.
            for reference in declared_requirements(node.conanfile):
                Ref(reference)
        self._packages = tuple(graph.root.conanfile.dependencies.host.topological_sort.values())
        for package in self._packages:
            self._validate_package(package)

    @cached_property
    def references(self) -> tuple[str, ...]:
        return tuple(package.ref.repr_notime() for package in self._packages)

    @property
    def direct_references(self) -> tuple[str, ...]:
        return tuple(
            package.ref.repr_notime()
            for package in self.native.root.conanfile.dependencies.direct_host.values()
        )

    def package_ref(self, ref: Ref) -> Ref:
        return Ref(self.package(ref).ref.repr_notime())

    def package(self, ref: Ref) -> NativePackage:
        package = self.native.root.conanfile.dependencies.host[str(ref.without_revision())]
        if ref.revision is not None and package.ref.repr_notime() != str(ref):
            raise InvalidPackage(f"Conan selected a different revision for {ref}")
        return package

    @cached_property
    def editable_references(self) -> frozenset[str]:
        return frozenset(
            node.conanfile.ref.repr_notime()
            for node in self.native.nodes
            if node.recipe == "Editable"
        )

    def recipe_directory(self, ref: Ref) -> Path:
        """Return the recipe folder already loaded for this exact graph node."""
        directory = self.package(ref).recipe_folder
        if directory is None:
            raise InvalidPackage(f"Conan did not provide the recipe directory for {ref}")
        return Path(directory)

    def binary_reference(self, ref: Ref) -> str:
        """Use Conan's binary selection for a package already in this graph."""
        for node in self.native.nodes:
            if node.ref is not None and node.ref.repr_notime() == str(ref) and node.package_id:
                binary = f"{ref}:{node.package_id}"
                return f"{binary}#{node.prev}" if node.prev else binary
        raise InvalidPackage(f"No binary coordinates for {ref}")

    def contains(self, ref: Ref) -> bool:
        if ref.revision is not None:
            return str(ref) in self.references
        return any(reference.split("#", 1)[0] == str(ref) for reference in self.references)

    def result(self, root: LocalRecord | Record, dependencies: tuple[Record, ...]) -> GraphData:
        package = self.native.root.conanfile
        native_ref = self.native.root.ref
        if native_ref is not None and native_ref.name is not None:
            if str(package.ref) != str(root.ref.without_revision()):
                raise InvalidPackage("Conan graph root differs from the requested reference")
            self._validate_package(package)
        if isinstance(root, LocalRecord) and any(
            record.ref.package_name == root.ref.package_name for record in dependencies
        ):
            raise InvalidPackage(f"Dependency cycle through the local root {root.ref}")
        records = {str(record.ref.without_revision()): record for record in (root, *dependencies)}
        return (
            tuple(sorted(records.values(), key=lambda record: record.ref)),
            self._edges(records, root),
        )

    def _edges(
        self, records: Mapping[str, LocalRecord | Record], root: LocalRecord | Record
    ) -> tuple[tuple[Ref, Ref], ...]:
        edges: set[tuple[Ref, Ref]] = set()
        packages = tuple((str(package.ref), package) for package in self._packages)
        if isinstance(root, LocalRecord):
            packages = ((str(root.ref), self.native.root.conanfile), *packages)
        for source, package in packages:
            for target in package.dependencies.direct_host.values():
                destination = str(target.ref)
                if source not in records or destination not in records:
                    raise InvalidPackage("Conan graph contains an unknown endpoint")
                edges.add((records[source].ref, records[destination].ref))
        return tuple(sorted(edges))

    @staticmethod
    def _validate_package(package: NativePackage) -> None:
        if package.context != "host" or package.settings.dumps() or package.options.dumps():
            raise InvalidPackage("Configurable recipes and build dependencies are unsupported")
        if tuple(package.dependencies.build.values()):
            raise InvalidPackage("Build requirements are unsupported")
