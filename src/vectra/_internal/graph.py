"""Validation and projection of a native Conan graph, without package I/O."""

from __future__ import annotations

from functools import cached_property

from ..api.errors import InvalidPackage
from ..api.records import Ref
from .types import NativeGraph, NativePackage, declared_requirements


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

    def package(self, ref: Ref) -> NativePackage:
        package = self.native.root.conanfile.dependencies.host[str(ref.without_revision())]
        if ref.revision is not None and package.ref.repr_notime() != str(ref):
            raise InvalidPackage(f"Conan selected a different revision for {ref}")
        return package

    @cached_property
    def loaded_recipes(self) -> dict[str, NativePackage]:
        """Get the recipe instances already loaded by Conan for dependencies."""
        return {
            node.ref.repr_notime(): node.conanfile
            for node in self.native.nodes
            if node is not self.native.root and node.ref is not None
        }

    @cached_property
    def editable_references(self) -> frozenset[str]:
        return frozenset(
            node.conanfile.ref.repr_notime()
            for node in self.native.nodes
            if node.recipe == "Editable"
        )

    def binary_reference(self, ref: Ref) -> str:
        """Use Conan's binary selection for a package already in this graph."""
        return self.package(ref).pref.repr_notime()

    def validate_root(self, ref: Ref) -> None:
        native_ref = self.native.root.ref
        if native_ref is not None and native_ref.name is not None:
            package = self.native.root.conanfile
            if str(package.ref) != str(ref):
                raise InvalidPackage("Conan graph root differs from the requested reference")
            self._validate_package(package)
        elif any(package.ref.name == ref.package_name for package in self._packages):
            raise InvalidPackage(f"Dependency cycle through the local root {ref}")

    @staticmethod
    def _validate_package(package: NativePackage) -> None:
        if package.context != "host" or package.settings.dumps() or package.options.dumps():
            raise InvalidPackage("Configurable recipes and build dependencies are unsupported")
        if tuple(package.dependencies.build.values()):
            raise InvalidPackage("Build requirements are unsupported")
