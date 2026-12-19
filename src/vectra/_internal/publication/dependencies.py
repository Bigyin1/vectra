"""Check the exact revisions and common primary release used by a publication."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..packages.graph import Graph
from ..stages import StagePins
from ..stages.lock import merge_selections
from .inputs import PackageInput


def pin_dependencies(
    record: PackageInput,
    graph: Graph | None,
    declared: tuple[Ref, ...],
    *,
    dependencies: tuple[Ref, ...] | None,
) -> tuple[Ref, ...]:
    """Check that the tool used the inputs named in the immutable Conan graph."""
    if graph is None:
        if declared or dependencies or record.upstream or record.selected_stages:
            raise InvalidPackage("Cannot publish dependencies without a resolved graph")
        return ()
    resolved = _locked_inputs(graph, declared, dependencies)
    if record.upstream and record.lineage is None:
        raise InvalidPackage("A published stage needs a verified upstream history")
    if record.selected_stages:
        _check_selections(graph, _owner(record, graph), record.selected_stages)
    return resolved


def _owner(record: PackageInput, graph: Graph) -> PackageInput | Record:
    if record.primary:
        return record
    if record.primary_ref is None:
        raise InvalidPackage("Only stages can report consumed stage results")
    return graph.info(record.primary_ref)


def upstream_history(record: PackageInput, graph: Graph) -> PackageInput:
    """Resolve the common history once before downloading artifacts or running tools."""
    parents = {key: graph.info(ref) for key, ref in record.upstream.items()}
    selections: dict[str, StagePins] = {}
    for parent in parents.values():
        selections = merge_selections(selections, parent._metadata.selected_stages)
    upstream = parents.values()
    if any(parent.is_editable for parent in upstream):
        return replace(record, selected_stages=selections)
    primary = _common_primary(upstream)
    pins = StagePins(primary=str(primary), package_id=graph.package_id(primary), stages={})
    for name, parent in parents.items():
        if parent.ref != primary:
            pins = pins.merge(_history(parent, name, graph))
    if selections:
        _check_selections(graph, graph.info(primary), selections)
    return replace(record, primary_ref=primary, lineage=pins, selected_stages=selections)


def _common_primary(upstream: Iterable[Record]) -> Ref:
    lineages = {parent.primary_ref for parent in upstream}
    if len(lineages) != 1:
        raise InvalidPackage("Upstream stages must identify one exact primary release")
    (primary,) = lineages
    if primary is None:
        raise InvalidPackage("Every upstream requires a published primary release")
    return primary


def _check_selections(
    graph: Graph, owner: Record | PackageInput, selections: Mapping[str, StagePins]
) -> None:
    snapshot = owner.stage_lock if isinstance(owner, PackageInput) else owner._metadata.stage_lock
    for name, selected in selections.items():
        ref = Ref(selected.primary)
        if (
            ref.package_name != name
            or graph.package_id(graph.resolve_ref(ref)) != selected.package_id
        ):
            raise InvalidPackage(
                f"Selected implementation for {name} disagrees with the Conan graph"
            )
        if snapshot is not None:
            locked = snapshot.components.get(name)
            if locked is None or locked.pins().merge(selected) != locked.pins():
                raise Conflict(f"Stage selection for {name} conflicts with components.lock")
        selected.check_versions(owner.component_results.get(name, {}))


def _history(parent: Record, name: str, graph: Graph) -> StagePins:
    if parent.stage != name:
        raise InvalidPackage(f"Expected upstream {name}, got {parent.ref}")
    if parent._metadata.lineage is None:
        raise InvalidPackage(f"Missing stage lineage for {parent.ref}")
    return parent._metadata.lineage.with_stage(name, graph.binary_ref(parent.ref))


def _locked_inputs(
    graph: Graph, declared: tuple[Ref, ...], used: tuple[Ref, ...] | None
) -> tuple[Ref, ...]:
    if editable := next((item for item in graph.records if item.is_editable), None):
        raise InvalidPackage(f"Publication cannot use editable input {editable.ref}")
    pins = {ref._logical: graph.info(ref).ref for ref in declared}
    requested = declared if used is None else used
    if pins.keys() != {ref._logical for ref in requested}:
        raise InvalidPackage("A package must publish its declared dependencies")
    for reference in requested:
        exact = pins[reference._logical]
        if exact.revision is None:
            raise InvalidPackage(f"Publication input {reference} needs an exact published revision")
        if reference.revision is not None and exact != reference:
            raise InvalidPackage(f"Publication input {reference} disagrees with locked {exact}")
    return tuple(pins.values())
