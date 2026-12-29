"""Select each dependency with a manifest once, independently of its consumers."""

from __future__ import annotations

from ...packages.graph import Graph
from ...packages.records import Ref
from .packages import PackageSources, declared_sources, dependency_manifest


def select_packages(
    graph: Graph, root_ref: Ref, root: PackageSources, *, exclude_macros: bool
) -> tuple[dict[Ref, PackageSources], tuple[Ref, ...]]:
    """Stop at packages without a manifest. Each active dependency exports once."""
    selections = {root_ref: root}
    macros = []
    active = {item.ref for item in graph.dependencies(root_ref)}
    for ref in graph.consumers_first:
        if ref not in active:
            continue
        dependency = graph.dependency(ref)
        path = dependency_manifest(dependency)
        if path is None:
            continue
        if {"hard-macro", "compiled-memory"}.intersection(dependency.record.pkg_types):
            macros.append(ref)
            if exclude_macros:
                continue
        selections[ref] = declared_sources(dependency, path, "export")
        active.update(item.ref for item in graph.dependencies(ref))

    return dict(reversed(selections.items())), tuple(reversed(macros))
