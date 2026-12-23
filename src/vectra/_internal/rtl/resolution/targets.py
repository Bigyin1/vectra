"""Propagate target requests through the Conan dependency graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import replace

from ....api.errors import InvalidPackage
from ....api.records import Record, Ref
from ...packages.graph import Graph
from ..metadata import has_rtl_inputs, is_macro
from ..model import RtlTarget, TargetOverride
from ..sources.manifest import SelectedTarget
from .component import ComponentSources, declared_sources

log = logging.getLogger(__name__)


def _rtl_edges(graph: Graph, root: Ref) -> Iterator[tuple[Ref, dict[str, Ref]]]:
    """Visit RTL consumers before their inputs, including branches hidden by macro filters."""
    reachable = {root}
    for ref in graph.consumers_first:
        if ref in reachable:
            children = {
                item.ref.package_name: item.ref
                for item in graph.dependencies(ref)
                if has_rtl_inputs(item)
            }
            reachable.update(children.values())
            yield ref, children


def select_components(
    graph: Graph, root_ref: Ref, root: ComponentSources, *, exclude_macros: bool
) -> tuple[dict[Ref, ComponentSources], tuple[Ref, ...]]:
    log.info(
        "Collecting RTL sources for %s (target %s)", root_ref, root.target or RtlTarget.DEFAULT
    )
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
            record = graph.info(ref)
            macro = is_macro(record)
            if macro:
                macros.append(ref)
            if exclude_macros and macro:
                continue
            selected = _requested_sources(
                graph,
                root_ref,
                record,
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
    graph: Graph,
    root_ref: Ref,
    record: Record,
    requests: Mapping[Ref, str],
    *,
    root_target: str | None,
) -> ComponentSources:
    """All consumers have submitted their requests before this component is visited."""
    target = root_target or next(iter(requests.values()))
    conflicts = [(ref, value) for ref, value in requests.items() if value != target]
    if conflicts and root_target is None:
        details = ", ".join(f"{ref} requests {value!r}" for ref, value in requests.items())
        raise InvalidPackage(f"Conflicting RTL targets for {record.ref}: {details}")

    selected = declared_sources(graph, record, target)
    if not conflicts:
        return selected
    local_target = selected.configuration.name
    overrides = tuple(
        TargetOverride(str(record.ref), str(ref), value, target, local_target)
        for ref, value in conflicts
    )
    for item in overrides:
        log.warning(
            "Root %s selects RTL target %r for %s (selected %r). %s requested %r.",
            root_ref,
            target,
            record.ref,
            local_target,
            item.requested_by,
            item.requested,
        )
    return replace(selected, overrides=overrides)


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
