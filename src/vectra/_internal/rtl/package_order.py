"""Find and order SystemVerilog package files within one component."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from pathlib import Path
from typing import cast

from ...api.errors import InvalidPackage
from ...api.records import Ref
from .syntax import read_source, source_tokens, unconditional_definitions, unit_name


def _declared_and_referenced(path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    text = read_source(path)
    if "package" not in text and "::" not in text:
        return (), ()
    tokens = tuple(source_tokens(text))
    declarations = tuple(
        name
        for index, keyword in enumerate(tokens)
        if keyword == "package" and (name := unit_name(iter(tokens[index + 1 : index + 3])))
    )
    references = tuple(
        name.removeprefix("\\")
        for previous, name, following in zip(("", *tokens), tokens, tokens[1:], strict=False)
        if following == "::" and previous != "::"
    )
    return declarations, references


def order_sources(
    files: tuple[Path, ...], *, header_suffixes: Collection[str]
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Keep package providers before users, preserving input order where possible."""
    candidates: dict[str, set[Path]] = defaultdict(set)
    references: dict[Path, tuple[str, ...]] = {}
    for path in files:
        declarations, used = _declared_and_referenced(path)
        references[path] = used
        for package in declarations:
            candidates[package].add(path)

    # Guarded headers can declare packages. Only use unambiguous providers for ordering.
    providers = {name: next(iter(paths)) for name, paths in candidates.items() if len(paths) == 1}
    packages = {path for paths in candidates.values() for path in paths}
    leading = tuple(
        path for path in files if path.suffix in header_suffixes and path not in packages
    )
    dependencies = {
        path: tuple(
            providers[name] for name in names if name in providers and providers[name] != path
        )
        for path, names in references.items()
        if path not in leading
    }
    ordered = (*leading, *_topological_order(dependencies))
    return ordered, tuple(path for path in ordered if path in packages)


def validate_unique_definitions(blocks: Mapping[Ref, tuple[Path, ...]]) -> None:
    """Report unambiguous duplicate definitions across the compiled inputs."""
    definitions: dict[tuple[str, str], tuple[Ref, Path]] = {}
    scanned: set[Path] = set()
    for ref, path in ((ref, path) for ref, files in blocks.items() for path in files):
        if path in scanned:
            continue
        scanned.add(path)
        for kind, name in unconditional_definitions(read_source(path)):
            previous = definitions.get((kind, name))
            if previous is not None:
                old_ref, old_path = previous
                raise InvalidPackage(
                    f"Duplicate SystemVerilog {kind} {name!r}: "
                    f"{old_ref} ({old_path}) and {ref} ({path}). "
                    "Select one definition with File Sets in sources.yaml."
                )
            definitions[kind, name] = ref, path


def _topological_order(dependencies: dict[Path, tuple[Path, ...]]) -> tuple[Path, ...]:
    graph = TopologicalSorter(dependencies)
    try:
        graph.prepare()
    except CycleError as error:
        cycle = " -> ".join(map(str, cast(list[Path], error.args[1])))
        raise InvalidPackage(f"Cycle between SystemVerilog package files: {cycle}") from error

    paths = tuple(dependencies)
    positions = {path: position for position, path in enumerate(paths)}
    ready = [positions[path] for path in graph.get_ready()]
    heapify(ready)
    ordered = []
    while ready:
        path = paths[heappop(ready)]
        ordered.append(path)
        graph.done(path)
        for newly_ready in graph.get_ready():
            heappush(ready, positions[newly_ready])
    return tuple(ordered)
