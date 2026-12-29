"""Select each RTL dependency once, independently of its consumers."""

from __future__ import annotations

from ...packages.graph import Graph
from ...packages.records import Ref
from .packages import PackageSources, declared_sources


def select_packages(
    graph: Graph, root_ref: Ref, root: PackageSources, *, exclude_macros: bool
) -> tuple[dict[Ref, PackageSources], tuple[Ref, ...]]:
    """Follow active RTL paths only. Every dependency contributes its export."""
    selections = {root_ref: root}
    macros = []
    active = {item.ref for item in graph.dependencies(root_ref) if "rtl" in item.pkg_types}
    for ref in graph.consumers_first:
        if ref not in active:
            continue
        dependency = graph.dependency(ref)
        if {"hard-macro", "compiled-memory"}.intersection(dependency.record.pkg_types):
            macros.append(ref)
            if exclude_macros:
                continue
        selections[ref] = declared_sources(dependency, "export")
        active.update(item.ref for item in graph.dependencies(ref) if "rtl" in item.pkg_types)

    return dict(reversed(selections.items())), tuple(reversed(macros))
