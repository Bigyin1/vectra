"""Order the explicitly selected SystemVerilog package files of one component."""

from __future__ import annotations

import re
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from pathlib import Path
from typing import cast

from ...api.errors import InvalidPackage

# Keep literals and escaped identifiers intact, and skip macro definitions including continuations.
_TOKENS = re.compile(
    r"(?P<skip>//[^\n]*|/\*[\s\S]*?\*/|\x60define\b(?:\\[\s\S]|[^\\\n])*)"
    r'|"(?:\\[\s\S]|[^"\\])*"|\\\S+|\x60?[A-Za-z_$][A-Za-z0-9_$]*|::|\S'
)


def _declared_and_referenced(path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise InvalidPackage(f"Cannot read SystemVerilog package file {path}") from error

    tokens = tuple(match.group() for match in _TOKENS.finditer(text) if match.lastgroup != "skip")
    declarations = tuple(
        (third if second in ("automatic", "static") else second).removeprefix("\\")
        for first, second, third in zip(tokens, tokens[1:], tokens[2:], strict=False)
        if first == "package"
    )
    references = tuple(
        name.removeprefix("\\")
        for previous, name, following in zip(("", *tokens), tokens, tokens[1:], strict=False)
        if following == "::" and previous != "::"
    )
    return declarations, references


def order_package_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    """Place files containing referenced packages before the files that use them."""
    if len(files) <= 1:
        return files

    providers: dict[str, Path] = {}
    references: dict[Path, tuple[str, ...]] = {}
    for path in files:
        declarations, references[path] = _declared_and_referenced(path)
        for package in declarations:
            provider = providers.setdefault(package, path)
            if provider != path:
                raise InvalidPackage(
                    f"SystemVerilog package {package!r} is in {provider} and {path}"
                )

    dependencies = {
        path: tuple(
            providers[name] for name in names if name in providers and providers[name] != path
        )
        for path, names in references.items()
    }
    return _topological_order(dependencies)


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
