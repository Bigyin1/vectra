"""Propagate target requests through the Conan dependency graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterator, Mapping

from ...errors import InvalidPackage
from ...packages.graph import Dependency, Graph
from ...packages.records import Ref
from ..sources.manifest import SelectedTarget
from .packages import PackageSources, declared_sources

log = logging.getLogger(__name__)


def _rtl_edges(graph: Graph, root: Ref) -> Iterator[tuple[Ref, dict[str, Ref]]]:
    """Visit RTL consumers before their inputs, including branches hidden by macro filters."""
    reachable = {root}
    for ref in graph.consumers_first:
        if ref in reachable:
            children = {
                item.ref.package_name: item.ref
                for item in graph.dependencies(ref)
                if "rtl" in item.pkg_types
            }
            reachable.update(children.values())
            yield ref, children


def select_packages(
    graph: Graph, root_ref: Ref, root: PackageSources, *, exclude_macros: bool
) -> tuple[dict[Ref, PackageSources], tuple[Ref, ...]]:
    log.info("Collecting RTL sources for %s (target %s)", root_ref, root.configuration.name)
    root_targets = root.configuration.definition.dependency_targets
    requests: defaultdict[Ref, dict[Ref, str]] = defaultdict(dict)
    selections = {}
    macros = []
    unknown = set(root_targets)
    for ref, children in _rtl_edges(graph, root_ref):
        unknown.difference_update(children)
        selected = root
        if ref != root_ref:
            if ref not in requests:
                continue
            dependency = graph.dependency(ref)
            macro = bool(
                {"hard-macro", "compiled-memory"}.intersection(dependency.record.pkg_types)
            )
            if macro:
                macros.append(ref)
            if exclude_macros and macro:
                continue
            selected = _requested_sources(
                root_ref,
                dependency,
                requests[ref],
                root_target=root_targets.get(ref.package_name),
            )
        selections[ref] = selected
        _request_dependency_targets(
            ref, selected.configuration, requests, children, is_root=ref == root_ref
        )

    _check_targets(root_ref, unknown, direct=False)
    return dict(reversed(selections.items())), tuple(reversed(macros))


def _requested_sources(
    root_ref: Ref,
    dependency: Dependency,
    requests: Mapping[Ref, str],
    *,
    root_target: str | None,
) -> PackageSources:
    """All consumers have submitted their requests before this component is visited."""
    record = dependency.record
    target = root_target or next(iter(requests.values()))
    conflicts = [(ref, value) for ref, value in requests.items() if value != target]
    if conflicts and root_target is None:
        details = ", ".join(f"{ref} requests {value!r}" for ref, value in requests.items())
        raise InvalidPackage(f"Conflicting RTL targets for {record.ref}: {details}")

    selected = declared_sources(dependency, target)
    for requester, requested in conflicts:
        log.warning(
            "Root %s selects RTL target %r for %s. %s requested %r.",
            root_ref,
            target,
            record.ref,
            requester,
            requested,
        )
    return selected


def _check_targets(parent: Ref, unknown: set[str], *, direct: bool) -> None:
    if unknown:
        scope = "direct RTL" if direct else "RTL"
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown {scope} dependencies of {parent}: {names}")


def _request_dependency_targets(
    parent: Ref,
    selection: SelectedTarget,
    requests: defaultdict[Ref, dict[Ref, str]],
    children: Mapping[str, Ref],
    *,
    is_root: bool,
) -> None:
    targets = selection.definition.dependency_targets
    if not is_root:
        _check_targets(parent, targets.keys() - children.keys(), direct=True)
    for name, child in children.items():
        requested = targets.get(name, selection.dependency_default)
        log.debug(
            "RTL dependency %s -> %s: target=%s override=%s",
            parent,
            child,
            requested,
            name in targets,
        )
        requests[child][parent] = requested
