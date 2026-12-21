"""Propagate target requests through the Conan dependency graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from vectra.api.catalog import Graph
from vectra.api.diagnostics import section
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref

from ..metadata import check_rtl_schema, has_rtl_inputs, is_macro_package, rtl_kind_of
from ..model import MACRO_KINDS, MacroInput, RtlTarget, TargetOverride
from ..sources.manifest import SelectedTarget
from .component import ComponentSources, declared_sources, working_sources

if TYPE_CHECKING:
    from vectra.api.recipes import PackageRecipe

log = logging.getLogger("vectra." + __name__)


def select_components(
    graph: Graph,
    target: str | None,
    top: str | None,
    *,
    recipe: PackageRecipe | None,
    exclude_macros: bool,
) -> tuple[dict[Ref, ComponentSources], tuple[Ref, ...]]:
    log.info(
        "Collecting RTL sources for %s (target %s)",
        graph.root_ref,
        target if target is not None else RtlTarget.DEFAULT,
    )
    if recipe is None:
        check_rtl_schema(graph, graph.record)
    dependencies, macros = rtl_dependencies(graph, exclude_macros=exclude_macros)
    log.debug(
        "Selected %d RTL dependencies (exclude macros: %s)", len(dependencies), exclude_macros
    )
    materialized = _fetch_sources(graph, dependencies, include_root=recipe is None)
    root = (
        declared_sources(graph, materialized[graph.root_ref], target)
        if recipe is None
        else working_sources(recipe, target)
    )
    if top is not None:
        if root.fixed_top is not None and root.fixed_top != top:
            raise InvalidPackage(
                f"Hard macro or compiled memory {graph.root_ref} fixes RTL top {root.fixed_top!r}"
            )
        root = replace(root, fixed_top=top)
    root_targets = root.configuration.definition.dependency_targets
    if root_targets:
        _validate_root_targets(graph, root_targets, dependencies, exclude_macros=exclude_macros)
    return _select_sources(graph, materialized, root), macros


def _validate_root_targets(
    graph: Graph,
    root_targets: Mapping[str, str],
    dependencies: tuple[Record, ...],
    *,
    exclude_macros: bool,
) -> None:
    unknown = root_targets.keys() - {record.ref.package_name for record in dependencies}
    if unknown and exclude_macros:
        # A physical run may omit whole macro subtrees from the same manifest.
        all_rtl, _ = rtl_dependencies(graph, exclude_macros=False)
        unknown.difference_update(record.ref.package_name for record in all_rtl)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown RTL dependencies of {graph.root_ref}: {names}")


def _select_sources(
    graph: Graph, materialized: Mapping[Ref, Record], root: ComponentSources
) -> dict[Ref, ComponentSources]:
    root_targets = root.configuration.definition.dependency_targets
    requests: defaultdict[Ref, dict[Ref, str]] = defaultdict(dict)
    selections = {}
    for ref in graph.consumers_first:
        if ref == graph.root_ref:
            selected = root
        elif ref in requests:
            selected = _requested_sources(
                graph, materialized[ref], requests[ref], root_targets.get(ref.package_name)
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
            _request_dependency_targets(
                graph, ref, selected.configuration, requests, materialized=materialized
            )
    return dict(reversed(selections.items()))


def _requested_sources(
    graph: Graph, record: Record, requests: Mapping[Ref, str], root_target: str | None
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
            graph.root_ref,
            target,
            record.ref,
            local_target,
            item.requested_by,
            item.requested,
        )
    return replace(selected, overrides=overrides)


def _request_dependency_targets(
    graph: Graph,
    parent: Ref,
    selection: SelectedTarget,
    requests: defaultdict[Ref, dict[Ref, str]],
    *,
    materialized: Mapping[Ref, Record],
) -> None:
    children = {record.ref.package_name: record.ref for record in _rtl_children(graph, parent)}
    targets = selection.definition.dependency_targets
    if parent != graph.root_ref and (unknown := targets.keys() - children.keys()):
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown direct RTL dependencies of {parent}: {names}")
    for name, child in children.items():
        if child not in materialized:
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


def _fetch_sources(
    graph: Graph, dependencies: tuple[Record, ...], *, include_root: bool
) -> dict[Ref, Record]:
    refs = tuple(record.ref for record in dependencies)
    if include_root:
        refs = (*refs, graph.root_ref)
    return {record.ref: record for record in graph.get(refs, with_sources=True)}


def macro_dependencies(graph: Graph, refs: tuple[Ref, ...]) -> dict[Ref, MacroInput]:
    result = {}
    for ref in refs:
        kind = rtl_kind_of(graph.info(ref))
        if kind is None or kind not in MACRO_KINDS:
            raise InvalidPackage(f"Expected a physical component for {ref}")
        result[ref] = MacroInput(kind, graph.package_id(ref))
    return result


def rtl_dependencies(
    graph: Graph, *, exclude_macros: bool
) -> tuple[tuple[Record, ...], tuple[Ref, ...]]:
    records = graph.walk(
        (record.ref for record in _rtl_children(graph, graph.root_ref)),
        include=has_rtl_inputs,
        stop_at=is_macro_package if exclude_macros else None,
    )
    for record in records:
        check_rtl_schema(graph, record)
    macros = tuple(record.ref for record in records if is_macro_package(record))
    if exclude_macros:
        records = tuple(record for record in records if not is_macro_package(record))
    return records, macros


def _rtl_children(graph: Graph, ref: Ref) -> tuple[Record, ...]:
    return tuple(
        child
        for child in graph.dependencies(ref)
        if has_rtl_inputs(child)
        and (
            ref != graph.root_ref
            or child.ref.package_name not in graph.dev_inputs | graph.build_inputs
        )
    )
