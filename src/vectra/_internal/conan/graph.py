"""Validation and projection of a native Conan graph, without package I/O."""

from __future__ import annotations

from functools import cached_property

from ...api.errors import InvalidPackage
from ...api.records import Ref
from .types import NativeGraph, NativePackage, declared_requirements, resolved_options


class ResolvedConanGraph:
    """A native resolution with checked host dependencies and exact references."""

    def __init__(self, graph: NativeGraph) -> None:
        self.native = graph
        for node in graph.nodes:
            # Graph nodes own the recipe; dependency interfaces expose only resolved data.
            for reference in declared_requirements(node.conanfile):
                Ref(reference)
        self._packages: dict[str, NativePackage] = {}
        for package in graph.root.conanfile.dependencies.host.topological_sort.values():
            self._validate_package(package)
            key = str(package.ref)
            previous = self._packages.setdefault(key, package)
            if previous is not package and previous.ref.repr_notime() != package.ref.repr_notime():
                raise InvalidPackage(f"Conan selected multiple revisions for {key}")
        if graph.options_conflicts:
            details = ", ".join(
                f"{ref} ({', '.join(options)})" for ref, options in graph.options_conflicts.items()
            )
            raise InvalidPackage(f"Incompatible Conan options for {details}")
        self._options = self._host_options()

    def _host_options(self) -> dict[str, dict[str, str]]:
        options: dict[str, dict[str, str]] = {}
        for node in self.native.nodes:
            if node is self.native.root or node.ref is None or node.conanfile.context != "host":
                continue
            current = resolved_options(node.conanfile)
            if options.setdefault(node.ref.name, current) != current:
                raise InvalidPackage(f"Incompatible Conan options for {node.ref.name}")
        return options

    @property
    def install_options(self) -> tuple[str, ...]:
        """Replay the resolved options when materializing this graph's inputs."""
        return tuple(
            f"{package}/*:{option}={value}"
            for package, options in self._options.items()
            for option, value in options.items()
        )

    @cached_property
    def references(self) -> tuple[str, ...]:
        return tuple(package.ref.repr_notime() for package in self._packages.values())

    @property
    def direct_references(self) -> tuple[str, ...]:
        return tuple(
            package.ref.repr_notime()
            for package in self.native.root.conanfile.dependencies.direct_host.values()
        )

    def package(self, ref: Ref) -> NativePackage:
        package = self._packages[str(ref.without_revision())]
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
        elif any(package.ref.name == ref.package_name for package in self._packages.values()):
            raise InvalidPackage(f"Dependency cycle through the local root {ref}")

    @staticmethod
    def _validate_package(package: NativePackage) -> None:
        if package.context != "host" or package.settings.dumps():
            raise InvalidPackage("Conan settings and build dependencies are unsupported")
        if tuple(package.dependencies.build.values()):
            raise InvalidPackage("Build requirements are unsupported")
