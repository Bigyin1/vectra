"""Check the exact revisions and common primary release used by a publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from ...api.errors import InvalidPackage
from ...api.records import Record, Ref
from ...api.stages import StagePins, merge_pins, stage_ref
from ..packages.graph import Graph
from .inputs import PackageInput


def pin_dependencies(
    record: PackageInput,
    graph: Graph | None,
    declared: tuple[Ref, ...],
    *,
    dependencies: tuple[Ref, ...] | None,
    upstream: tuple[str, ...],
) -> tuple[PackageInput, tuple[Ref, ...]]:
    """Pin all requirements and propagate lineage only from the upstream stages."""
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
    if upstream and graph is not None:
        record = upstream_history(
            record, dict(zip(upstream, inputs[: len(upstream)], strict=True)), graph
        )
    return record, tuple(resolved)


def upstream_history(
    record: PackageInput, parents: dict[str, Record], graph: Graph
) -> PackageInput:
    upstream = parents.values()
    lineages = {(parent.primary_ref, parent.component_kind) for parent in upstream}
    if len(lineages) != 1:
        raise InvalidPackage("Upstream stages must identify one exact primary release")
    ((primary, kind),) = lineages
    if primary is None:
        raise InvalidPackage("Every upstream requires a published primary release")
    pins = StagePins(primary=str(primary), package_id=graph.package_id(primary), stages={})
    selections = record.macro_selections
    for name, parent in parents.items():
        selections = merge_pins(selections, parent.macro_selections)
        if parent.ref != primary:
            pins = pins.merge(_history(parent, name, graph))
    _check_macros(graph, selections)
    return replace(
        record, primary_ref=primary, component_kind=kind, lineage=pins, macro_selections=selections
    )


def _check_macros(graph: Graph, selections: Mapping[str, StagePins]) -> None:
    for name, pins in selections.items():
        ref = Ref(pins.primary)
        if ref.package_name != name or graph.package_id(graph.resolve_ref(ref)) != pins.package_id:
            raise InvalidPackage(
                f"Selected implementation for {name} disagrees with the Conan graph"
            )


def _history(parent: Record, name: str, graph: Graph) -> StagePins:
    if isinstance(parent.payload, Mapping) and parent.payload.get("stage", name) != name:
        raise InvalidPackage(f"Expected upstream {name}, got {parent.ref}")
    if parent.lineage is None:
        raise InvalidPackage(f"Missing stage lineage for {parent.ref}")
    binary = graph.binary_ref(parent.ref)
    stage_ref(binary)
    return parent.lineage.model_copy(
        update={"stages": merge_pins(parent.lineage.stages, {name: binary})}
    )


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
