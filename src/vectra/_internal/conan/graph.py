"""Read the host dependencies selected by Conan."""

from __future__ import annotations

from collections.abc import Iterator

from ...api.errors import InvalidPackage
from ...api.records import Ref
from .types import NativeGraph, NativeNode, NativePackage, declared_requirements


def validate_graph(graph: NativeGraph) -> None:
    """Check Vectra constraints on the graph selected by Conan."""
    if graph.options_conflicts:
        details = ", ".join(
            f"{ref} ({', '.join(options)})" for ref, options in graph.options_conflicts.items()
        )
        raise InvalidPackage(f"Incompatible Conan options for {details}")
    for node in graph.nodes:
        for reference in declared_requirements(node.conanfile):
            Ref(reference)
    for package in graph.root.conanfile.dependencies.host.values():
        _validate_package(package)


def validate_root(graph: NativeGraph, root: Ref) -> None:
    validate_graph(graph)
    if graph.root.ref is not None and graph.root.ref.name is not None:
        if str(graph.root.ref) != str(root):
            raise InvalidPackage("Conan graph root differs from the requested reference")
        _validate_package(graph.root.conanfile)
    elif any(
        dep.ref.name == root.package_name for dep in graph.root.conanfile.dependencies.host.values()
    ):
        raise InvalidPackage(f"Dependency cycle through the local root {root}")


def host_nodes(graph: NativeGraph, *, direct: bool = False) -> Iterator[NativeNode]:
    """Pair Conan's dependency order with the loaded recipe and editable status."""
    nodes = {
        node.ref: node
        for node in graph.nodes
        if node is not graph.root and node.conanfile.context == "host"
    }
    dependencies = graph.root.conanfile.dependencies
    selected = dependencies.direct_host if direct else dependencies.host.topological_sort
    for package in selected.values():
        yield nodes[package.ref]


def _validate_package(package: NativePackage) -> None:
    if package.context != "host" or package.settings.dumps():
        raise InvalidPackage("Conan settings and build dependencies are unsupported")
    if tuple(package.dependencies.build.values()):
        raise InvalidPackage("Build requirements are unsupported")
