"""Check the exact revisions and common primary release used by a publication."""

from __future__ import annotations

from dataclasses import replace

from ...api.errors import InvalidPackage
from ...api.records import Record, Ref
from ..packages.graph import Graph
from .inputs import PackageInput


def pin_dependencies(
    record: PackageInput,
    graph: Graph | None,
    declared: tuple[Ref, ...],
    *,
    dependencies: tuple[Ref, ...] | None,
    upstream_count: int,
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
    if upstream_count:
        record = _result_publication(record, inputs[:upstream_count])
    return record, tuple(resolved)


def _result_publication(record: PackageInput, upstream: tuple[Record, ...]) -> PackageInput:
    if any(parent.primary_ref is None for parent in upstream):
        raise InvalidPackage("Every upstream requires a published primary release")
    lineages = {(parent.primary_ref, parent.component_kind) for parent in upstream}
    if len(lineages) != 1:
        raise InvalidPackage("Upstream stages must identify one exact primary release")
    ((primary, kind),) = lineages
    return replace(record, primary_ref=primary, component_kind=kind)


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
