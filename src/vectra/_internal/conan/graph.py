"""Read the host dependencies selected by Conan."""

from __future__ import annotations

from collections.abc import Iterator

from ..errors import InvalidPackage
from ..packages.records import Ref
from .types import (
    NativeDependencies,
    NativeGraph,
    NativeNode,
    NativePackage,
    NativeRequirement,
    declared_requirements,
)


def test_requirement_args(*, dev: bool) -> tuple[str, ...]:
    """Only the project under development can contribute test requirements."""
    return (
        "--conf:host",
        "~&:tools.graph:skip_test=True",
        "--conf:host",
        f"&:tools.graph:skip_test={not dev}",
        "--conf:build",
        "*:tools.graph:skip_test=True",
    )


def input_scope(requirement: NativeRequirement) -> str:
    """Describe an edge, not the package it points to."""
    if requirement.build:
        return "tool"
    if requirement.test:
        return "dev"
    return "runtime" if requirement.visible else "build"


def host_inputs(
    package: NativePackage, *, direct: bool = False, public_only: bool = False
) -> NativeDependencies:
    """Use Conan's host selection, including active tests of the working recipe."""
    traits = {"build": False, "skip": False}
    if direct:
        traits["direct"] = True
    if public_only:
        traits.update(visible=True, test=False)
    return package.dependencies.filter(traits)


def host_requirements(graph: NativeGraph) -> Iterator[str]:
    """Keep revision pins for update detection. Conan omits them in serialized edges."""
    for node in graph.nodes:
        if node.conanfile.context == "host":
            yield from declared_requirements(node.conanfile)


def validate_graph(graph: NativeGraph) -> None:
    """Check Vectra constraints on the graph selected by Conan."""
    if graph.options_conflicts:
        details = ", ".join(
            f"{ref} ({', '.join(options)})" for ref, options in graph.options_conflicts.items()
        )
        raise InvalidPackage(f"Incompatible Conan options for {details}")
    for node in graph.nodes:
        if node.conanfile.context == "host":
            _validate_requirements(node.conanfile)
    for package in host_inputs(graph.root.conanfile).values():
        _validate_package(package)


def _validate_requirements(package: NativePackage) -> None:
    # Serialization retains ranges from requirements() but drops explicit revisions.
    # Check the pins in the recipe as well, including recorded publication metadata.
    for reference in declared_requirements(package):
        if "#" in reference:
            Ref(reference)
    for requirement in package.requires.serialize():
        if not requirement["build"]:
            Ref(requirement["require"])


def validate_root(graph: NativeGraph, root: Ref) -> None:
    validate_graph(graph)
    if graph.root.ref is not None and graph.root.ref.name is not None:
        if str(graph.root.ref) != str(root):
            raise InvalidPackage("Conan graph root differs from the requested reference")
        _validate_package(graph.root.conanfile)
    elif any(
        dep.ref.name == root.package_name for dep in host_inputs(graph.root.conanfile).values()
    ):
        raise InvalidPackage(f"Dependency cycle through the local root {root}")


def host_nodes(
    graph: NativeGraph, *, direct: bool = False
) -> Iterator[tuple[NativeRequirement, NativeNode]]:
    """Pair Conan's dependency order with the loaded recipe and editable status."""
    # Only index the consumer's own edges. Private branches elsewhere in graph.nodes
    # can contain skipped copies of the same ref. Conan may also alias requirement keys.
    nodes = {
        dep.node.ref: dep.node for edge, dep in graph.root.transitive_deps.items() if not edge.build
    }
    selected = host_inputs(graph.root.conanfile, direct=direct)
    if not direct:
        selected = selected.topological_sort
    for requirement, package in selected.items():
        yield requirement, nodes[package.ref]


def _validate_package(package: NativePackage) -> None:
    if package.settings.dumps():
        raise InvalidPackage("Conan settings are unsupported for Vectra host packages")
