"""Check the exact revisions and common primary release used by a publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ...api.stages import StageLock, StagePins
from ...api.stages.lock import merge_pins
from ..packages.graph import Graph
from .inputs import PackageInput


def pin_dependencies(
    record: PackageInput,
    graph: Graph | None,
    declared: tuple[Ref, ...],
    *,
    dependencies: tuple[Ref, ...] | None,
) -> tuple[PackageInput, tuple[Ref, ...]]:
    """Pin all requirements and propagate lineage only from the upstream stages."""
    if record.selected_stages and not record.upstream:
        raise InvalidPackage("Only downstream stages can report consumed stage results")
    resolved = _pin_inputs(graph, declared, dependencies)
    if record.stage_lock is not None or record.stage_constraints or record.dependency_finals:
        _check_primary(record, graph)
    if record.upstream and graph is not None:
        record = upstream_history(record, graph)
    return record, resolved


def _pin_inputs(
    graph: Graph | None, declared: tuple[Ref, ...], dependencies: tuple[Ref, ...] | None
) -> tuple[Ref, ...]:
    inputs = _locked_inputs(graph, declared) if graph is not None else ()
    pins = {item.ref._logical: item.ref for item in inputs}
    requested = declared if dependencies is None else dependencies
    if pins.keys() != {ref._logical for ref in requested}:
        raise InvalidPackage("A package must publish its declared dependencies")
    resolved = []
    for reference in requested:
        exact = pins[reference._logical]
        if reference.revision is not None and exact != reference:
            raise InvalidPackage(f"Publication input {reference} disagrees with locked {exact}")
        resolved.append(exact)
    return tuple(resolved)


def check_history(upstream: Mapping[str, Ref], graph: Graph) -> None:
    """Check selected published binaries before downloading any inputs."""
    if all(not graph.info(ref).is_editable for ref in upstream.values()):
        upstream_history(PackageInput(graph.root_ref, upstream=upstream), graph)


def upstream_history(record: PackageInput, graph: Graph) -> PackageInput:
    parents = {key: graph.info(ref) for key, ref in record.upstream.items()}
    upstream = parents.values()
    lineages = {(parent.primary_ref, parent.component_kind) for parent in upstream}
    if len(lineages) != 1:
        raise InvalidPackage("Upstream stages must identify one exact primary release")
    ((primary, kind),) = lineages
    if primary is None:
        raise InvalidPackage("Every upstream requires a published primary release")
    pins = StagePins(primary=str(primary), package_id=graph.package_id(primary), stages={})
    selections = record.selected_stages
    for name, parent in parents.items():
        selections = merge_pins(selections, parent.selected_stages)
        if parent.ref != primary:
            pins = pins.merge(_history(parent, name, graph))
    _check_components(graph, selections)
    if selections:
        _check_inherited(graph.info(primary), selections)
    return replace(
        record, primary_ref=primary, component_kind=kind, lineage=pins, selected_stages=selections
    )


def _check_inherited(owner: Record, selections: Mapping[str, StagePins]) -> None:
    for name, selected in selections.items():
        if owner.stage_lock is not None:
            locked = owner.stage_lock.components.get(name)
            if locked is None or locked.pins().merge(selected) != locked.pins():
                raise Conflict(f"Stage selection for {name} conflicts with components.lock")
        final = owner.dependency_finals.get(name)
        if final and final not in selected.stages:
            raise Conflict(f"Expected {final} for {name}, got {sorted(selected.stages)}")
        selected.check_versions(owner.stage_constraints.get(name, {}))


def _primary_names(graph: Graph | None) -> set[str]:
    records = graph.records if graph else ()
    return {item.ref.package_name for item in records if item.is_primary}


def _check_primary(record: PackageInput, graph: Graph | None) -> None:
    known = _primary_names(graph)
    unknown = (record.stage_constraints.keys() | record.dependency_finals.keys()) - known
    if unknown:
        raise InvalidPackage(f"Unknown components in stage_constraints: {sorted(unknown)}")
    if record.stage_lock is None:
        return
    components = record.stage_lock.components
    if components.keys() - known:
        raise InvalidPackage("Unexpected components in components.lock")
    _check_components(graph, {name: item.pins() for name, item in components.items()})
    _check_choices(record, record.stage_lock)


def _check_choices(record: PackageInput, lock: StageLock) -> None:
    components = lock.components
    for name, final in record.dependency_finals.items():
        if name not in components or final not in components[name].stages:
            raise Conflict(
                f"Missing {final} for {name} in components.lock. Run stage-lock --refresh"
            )
    for name, constraints in record.stage_constraints.items():
        if name not in components or constraints.keys() - components[name].stages.keys():
            raise Conflict(f"Missing selection for {name} in components.lock")
        components[name].pins().check_versions(constraints)


def _check_components(graph: Graph | None, selections: Mapping[str, StagePins]) -> None:
    for name, pins in selections.items():
        ref = Ref(pins.primary)
        if (
            graph is None
            or ref.package_name != name
            or graph.package_id(graph.resolve_ref(ref)) != pins.package_id
        ):
            raise InvalidPackage(
                f"Selected implementation for {name} disagrees with the Conan graph"
            )


def _history(parent: Record, name: str, graph: Graph) -> StagePins:
    if parent.stage != name:
        raise InvalidPackage(f"Expected upstream {name}, got {parent.ref}")
    if parent.lineage is None:
        raise InvalidPackage(f"Missing stage lineage for {parent.ref}")
    return parent.lineage.with_stage(name, graph.binary_ref(parent.ref))


def _locked_inputs(graph: Graph, references: tuple[Ref, ...]) -> tuple[Record, ...]:
    for record in graph.records:
        if record.is_editable:
            raise InvalidPackage(f"Publication cannot use editable input {record.ref}")
    inputs = []
    for reference in references:
        record = graph.info(reference)
        if record.ref.revision is None:
            raise InvalidPackage(f"Publication input {reference} needs an exact published revision")
        inputs.append(record)
    return tuple(inputs)
