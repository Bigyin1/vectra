"""Propagate target requests through the Conan dependency graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace

from vectra.api.diagnostics import section
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra_rtl.providers import RtlSelection

from ..model import TargetOverride
from .adapter import RtlGraph

log = logging.getLogger("vectra." + __name__)


def select_components(
    graph: RtlGraph,
    root: RtlSelection,
    top: str | None,
) -> tuple[dict[Ref, RtlSelection], tuple[TargetOverride, ...]]:
    if top is not None:
        if root.fixed_top is not None and root.fixed_top != top:
            raise InvalidPackage(f"Package {graph.root_ref} fixes RTL top {root.fixed_top!r}")
        root = replace(root, fixed_top=top)
    overrides: list[TargetOverride] = []
    requests: defaultdict[Ref, dict[Ref, str]] = defaultdict(dict)
    selections = {}
    for ref in reversed(tuple(graph.components)):
        if ref == graph.root_ref:
            selected = root
        elif ref in requests:
            selected, conflicts = _requested_sources(
                graph, ref, requests[ref], root.dependency_targets.get(ref.package_name)
            )
            overrides.extend(conflicts)
        else:
            continue
        with section(
            log,
            "RTL component %s: selected=%s dependency default=%s",
            ref,
            selected.name,
            selected.dependency_default,
        ):
            selections[ref] = selected
            _request_dependency_targets(graph, ref, selected, requests)
    return dict(reversed(selections.items())), tuple(overrides)


def _requested_sources(
    graph: RtlGraph, ref: Ref, requests: Mapping[Ref, str], root_target: str | None
) -> tuple[RtlSelection, tuple[TargetOverride, ...]]:
    """All consumers have submitted their requests before this component is visited."""
    target = root_target or next(iter(requests.values()))
    conflicts = [(ref, value) for ref, value in requests.items() if value != target]
    if conflicts and root_target is None:
        details = ", ".join(f"{ref} requests {value!r}" for ref, value in requests.items())
        raise InvalidPackage(f"Conflicting RTL targets for {ref}: {details}")

    selected = graph.select(ref, target)
    if not conflicts:
        return selected, ()
    local_target = selected.name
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
    return selected, overrides


def _request_dependency_targets(
    graph: RtlGraph,
    parent: Ref,
    selection: RtlSelection,
    requests: defaultdict[Ref, dict[Ref, str]],
) -> None:
    children = graph.children[parent]
    targets = selection.dependency_targets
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
