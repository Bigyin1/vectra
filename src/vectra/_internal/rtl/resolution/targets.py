"""Select each RTL dependency once, independently of its consumers."""

from __future__ import annotations

from collections.abc import Iterator

from ...errors import InvalidPackage
from ...packages.graph import Graph
from ...packages.records import Ref
from .packages import PackageSources, declared_sources


def _rtl_edges(
    graph: Graph, root: Ref, override_names: set[str]
) -> Iterator[tuple[Ref, list[Ref]]]:
    """Visit consumers first, including branches pruned by --exclude-macros."""
    reachable = {root}
    for ref in graph.consumers_first:
        if ref in reachable:
            children = [item.ref for item in graph.dependencies(ref) if "rtl" in item.pkg_types]
            reachable.update(children)
            override_names.difference_update(child.package_name for child in children)
            yield ref, children
    if override_names:
        names = ", ".join(sorted(override_names))
        raise InvalidPackage(f"Unknown RTL dependencies of {root}: {names}")


def select_packages(
    graph: Graph, root_ref: Ref, root: PackageSources, *, exclude_macros: bool
) -> tuple[dict[Ref, PackageSources], tuple[Ref, ...]]:
    """Only the selected root can override a package's export target."""
    overrides = root.configuration.definition.dependency_targets
    selections = {root_ref: root}
    macros = []
    active: set[Ref] = set()
    for ref, children in _rtl_edges(graph, root_ref, set(overrides)):
        if ref == root_ref:
            active.update(children)
            continue
        if ref not in active:
            continue
        dependency = graph.dependency(ref)
        if {"hard-macro", "compiled-memory"}.intersection(dependency.record.pkg_types):
            macros.append(ref)
            if exclude_macros:
                continue
        target = overrides.get(ref.package_name, "export")
        selections[ref] = declared_sources(dependency, target)
        active.update(children)

    return dict(reversed(selections.items())), tuple(reversed(macros))
