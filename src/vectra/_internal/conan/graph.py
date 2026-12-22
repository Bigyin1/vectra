"""Validation and projection of a native Conan graph, without package I/O."""

from __future__ import annotations

from ...api.errors import InvalidPackage
from ...api.records import Ref
from .compat import dependency_identity
from .types import (
    NativeGraph,
    NativeNode,
    NativePackage,
    declared_requirements,
    is_editable,
    resolved_options,
)


class ResolvedConanGraph:
    """A native resolution with checked host dependencies and exact references."""

    def __init__(self, graph: NativeGraph) -> None:
        self.native = graph
        hosts = self._host_nodes()
        self.nodes: dict[Ref, NativeNode] = {}
        selected: dict[str, Ref] = {}
        for package in graph.root.conanfile.dependencies.host.topological_sort.values():
            self._validate_package(package)
            ref = Ref(package.ref.repr_notime())
            if selected.setdefault(ref._logical, ref) != ref:
                raise InvalidPackage(f"Conan selected multiple revisions for {ref._logical}")
            identity = dependency_identity(package)
            if identity not in hosts:
                raise InvalidPackage(f"Conan did not return the recipe for {ref}")
            node = hosts[identity]
            self.nodes[ref] = node
        if graph.options_conflicts:
            details = ", ".join(
                f"{ref} ({', '.join(options)})" for ref, options in graph.options_conflicts.items()
            )
            raise InvalidPackage(f"Incompatible Conan options for {details}")

    def _host_nodes(self) -> dict[int, NativeNode]:
        hosts = {}
        for node in self.native.nodes:
            for reference in declared_requirements(node.conanfile):
                Ref(reference)
            if node is not self.native.root and node.ref and node.conanfile.context == "host":
                hosts[id(node.conanfile)] = node
        return hosts

    def private_variants(self, roots: tuple[Ref, ...]) -> set[str]:
        """Find root options that would reconfigure a private package in a batch."""
        configured = {
            ref.package_name: options
            for ref in roots
            if (options := resolved_options(self.package(ref)))
        }
        if not configured:
            return set()
        return {
            node.ref.name
            for node in self.native.nodes
            if node.ref
            and node.ref.name in configured
            and resolved_options(node.conanfile) != configured[node.ref.name]
        }

    def install_options(self, roots: tuple[Ref, ...]) -> tuple[str, ...]:
        """Only replay the options of packages promoted to install roots."""
        return tuple(
            f"{ref.package_name}/*:{option}={value}"
            for ref in roots
            for option, value in resolved_options(self.package(ref)).items()
        )

    @property
    def editable_references(self) -> set[Ref]:
        return {ref for ref, node in self.nodes.items() if is_editable(node)}

    def package(self, ref: Ref) -> NativePackage:
        if ref not in self.nodes:
            raise InvalidPackage(f"Conan did not select the requested revision for {ref}")
        return self.nodes[ref].conanfile

    def validate_root(self, ref: Ref) -> None:
        native_ref = self.native.root.ref
        if native_ref is not None and native_ref.name is not None:
            package = self.native.root.conanfile
            if str(package.ref) != str(ref):
                raise InvalidPackage("Conan graph root differs from the requested reference")
            self._validate_package(package)
        elif any(key.package_name == ref.package_name for key in self.nodes):
            raise InvalidPackage(f"Dependency cycle through the local root {ref}")

    @staticmethod
    def _validate_package(package: NativePackage) -> None:
        if package.context != "host" or package.settings.dumps():
            raise InvalidPackage("Conan settings and build dependencies are unsupported")
        if tuple(package.dependencies.build.values()):
            raise InvalidPackage("Build requirements are unsupported")
