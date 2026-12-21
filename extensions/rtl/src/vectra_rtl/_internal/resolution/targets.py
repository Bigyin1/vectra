"""Propagate target requests through the Conan dependency graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace

from vectra.api.diagnostics import section
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref

from ..model import RtlTarget, TargetOverride
from ..sources.manifest import SelectedTarget
from .adapter import RtlGraph
from .component import ComponentSources

log = logging.getLogger("vectra." + __name__)


def select_components(graph: RtlGraph, top: str | None) -> dict[Ref, ComponentSources]:
    root = graph.components[graph.root_ref]
    if top is not None:
        if root.fixed_top is not None and root.fixed_top != top:
            raise InvalidPackage(
                f"Hard macro or compiled memory {graph.root_ref} fixes RTL top {root.fixed_top!r}"
            )
        root = replace(root, fixed_top=top)
    return _select_sources(graph, root)


def _select_sources(graph: RtlGraph, root: ComponentSources) -> dict[Ref, ComponentSources]:
    root_targets = root.configuration.definition.dependency_targets
    requests: defaultdict[Ref, dict[Ref, str]] = defaultdict(dict)
    selections = {}
    for ref in reversed(tuple(graph.components)):
        if ref == graph.root_ref:
            selected = root
        elif ref in requests:
            selected = _requested_sources(
                graph, ref, requests[ref], root_targets.get(ref.package_name)
            )
        else:
            continue
        with section(
            log,
            "RTL component %s: root=%s requested=%s selected=%s dependency default=%s",
            ref,
            selected.root,
            selected.target or RtlTarget.DEFAULT,
            selected.configuration.name,
            selected.configuration.dependency_default,
        ):
            selections[ref] = selected
            _request_dependency_targets(graph, ref, selected.configuration, requests)
    return dict(reversed(selections.items()))


def _requested_sources(
    graph: RtlGraph, ref: Ref, requests: Mapping[Ref, str], root_target: str | None
) -> ComponentSources:
    """All consumers have submitted their requests before this component is visited."""
    target = root_target or next(iter(requests.values()))
    conflicts = [(ref, value) for ref, value in requests.items() if value != target]
    if conflicts and root_target is None:
        details = ", ".join(f"{ref} requests {value!r}" for ref, value in requests.items())
        raise InvalidPackage(f"Conflicting RTL targets for {ref}: {details}")

    selected = replace(graph.components[ref], target=target)
    if not conflicts:
        return selected
    local_target = selected.configuration.name
    overrides = tuple(
        TargetOverride(str(ref), str(parent), value, target, local_target)
        for parent, value in conflicts
    )
    for item in overrides:
        log.warning(
            "Root %s selects RTL target %r for %s (selected %r). %s requested %r.",
            graph.root_ref,
            target,
            ref,
            local_target,
            item.requested_by,
            item.requested,
        )
    return replace(selected, overrides=overrides)


def _request_dependency_targets(
    graph: RtlGraph,
    parent: Ref,
    selection: SelectedTarget,
    requests: defaultdict[Ref, dict[Ref, str]],
) -> None:
    children = graph.children[parent]
    targets = selection.definition.dependency_targets
    if parent != graph.root_ref and (unknown := targets.keys() - children.keys()):
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown direct RTL dependencies of {parent}: {names}")
    for name, child in children.items():
        if child not in graph.components:
            continue
        requested = targets.get(name, selection.dependency_default)
        log.debug(
            "RTL dependency %s -> %s: target=%s override=%s",
            parent,
            child,
            requested,
            name in targets,
        )
        requests[child][parent] = requested
