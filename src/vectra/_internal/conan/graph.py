"""Validation and projection of a native Conan graph, without package I/O."""

from __future__ import annotations

from ...api.errors import InvalidPackage
from ...api.records import Ref
from ..publication.binary import pinned_runtime_names
from .types import (
    NativeGraph,
    NativeNode,
    NativePackage,
    declared_requirements,
    is_editable,
    missing_binary,
    resolved_options,
)


class ResolvedConanGraph:
    """A native resolution with checked host dependencies and exact references."""

    def __init__(self, graph: NativeGraph) -> None:
        self.native = graph
        self._options: dict[str, dict[str, str]] = {}
        hosts = self._host_nodes()
        self.nodes: dict[Ref, NativeNode] = {}
        selected: dict[str, Ref] = {}
        for package in graph.root.conanfile.dependencies.host.topological_sort.values():
            self._validate_package(package)
            ref = Ref(package.ref.repr_notime())
            if selected.setdefault(ref._logical, ref) != ref:
                raise InvalidPackage(f"Conan selected multiple revisions for {ref._logical}")
            if str(ref) not in hosts:
                raise InvalidPackage(f"Conan did not return the recipe for {ref}")
            node = hosts[str(ref)]
            if missing_binary(node) and pinned_runtime_names(node.conanfile.conan_data):
                raise InvalidPackage(
                    f"Missing Conan binary for {ref}:{node.pref.package_id}. "
                    "Check the selected profile and options."
                )
            self.nodes[ref] = node
        if graph.options_conflicts:
            details = ", ".join(
                f"{ref} ({', '.join(options)})" for ref, options in graph.options_conflicts.items()
            )
            raise InvalidPackage(f"Incompatible Conan options for {details}")

    def _host_nodes(self) -> dict[str, NativeNode]:
        """The graph owns the recipe instances, dependency interfaces only supply order."""
        hosts = {}
        for node in self.native.nodes:
            for reference in declared_requirements(node.conanfile):
                Ref(reference)
            if node is self.native.root or node.ref is None or node.conanfile.context != "host":
                continue
            current = resolved_options(node.conanfile)
            if self._options.setdefault(node.ref.name, current) != current:
                raise InvalidPackage(f"Incompatible Conan options for {node.ref.name}")
            hosts[node.ref.repr_notime()] = node
        return hosts

    @property
    def install_options(self) -> tuple[str, ...]:
        """Replay the resolved options when materializing this graph's inputs."""
        return tuple(
            f"{package}/*:{option}={value}"
            for package, options in self._options.items()
            for option, value in options.items()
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
