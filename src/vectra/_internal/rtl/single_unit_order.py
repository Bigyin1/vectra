"""Resolve single-unit file precedence from PySlang and authored inputs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import chain, pairwise
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ...api.errors import InvalidPackage
from ...api.rtl import SourceOrderBlock
from ...api.single_unit import _compilation_errors, _compile, _raw_errors
from .manifest import HEADER_SUFFIXES
from .package_order import order_sources
from .single_unit_macros import MacroLocation, scan_macros
from .single_unit_snapshot import capture_single_unit

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import Diagnostic, SourceLocation, SourceManager
    from pyslang.ast import Compilation
    from pyslang.driver import Driver
    from pyslang.syntax import PackageImportItemSyntax

    from ...api.rtl import SourceList
    from .single_unit_macros import MacroInventory
    from .single_unit_snapshot import SingleUnitSnapshot

_MAX_TRIALS = 4
_MacroKey = tuple[str, "Path", "Path"]
_MacroInteraction = tuple[str, MacroLocation, MacroLocation]


@dataclass(frozen=True)
class _Edge:
    before: MacroLocation
    after: MacroLocation
    reason: str

    def describe(self) -> str:
        first, second = self.before, self.after
        return f"{self.reason} ({first.path}:{first.line} before {second.path}:{second.line})"


class _Ordering:
    """Precedence constraints and the tie-break order for files that can move."""

    def __init__(self, sources: SourceList, barriers: frozenset[Path]) -> None:
        blocks = _blocks(sources)
        self.files = sources.files
        self.components = {
            path: index for index, block in enumerate(blocks) for path in block.files
        }
        self.regions = _regions(blocks, barriers)
        self.dependencies = {path for block in blocks if block.dependency for path in block.files}
        self.explicit: set[Path] = set()
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from(sources.files)
        for block in blocks:
            if block.dependency:
                continue
            literals = tuple(path for path in block.explicit if path in self.graph)
            self.explicit.update(literals)
            for first, second in pairwise(literals):
                reason = f"explicit order puts {first} before {second}"
                self._add(first, second, reason)

    def add(self, edge: _Edge) -> None:
        self._add(edge.before.owner, edge.after.owner, edge.describe())

    def _add(self, first: Path, second: Path, reason: str) -> None:
        if first == second:
            return
        if self.regions[first] > self.regions[second]:
            if first in self.dependencies or second in self.dependencies:
                raise InvalidPackage(
                    f"Single-unit order conflicts with the resolved dependency order: {reason}. "
                    "Correct the source order in the originating component."
                )
            raise InvalidPackage(
                f"Single-unit order conflicts with a component boundary or compiler directive: "
                f"{reason}. Check the explicit order in sources.yaml."
            )
        if not self.graph.has_edge(first, second):
            self.graph.add_edge(first, second, reason=reason)

    def constrained(self, first: Path, second: Path) -> bool:
        return (
            self.components[first] != self.components[second]
            or first in self.dependencies
            or (first in self.explicit and second in self.explicit)
            or nx.has_path(self.graph, first, second)
            or nx.has_path(self.graph, second, first)
        )

    def files_in_order(self) -> tuple[Path, ...]:
        priority = {path: index for index, path in enumerate(self.files)}
        earliest = dict(priority)
        try:
            # Give a prerequisite its earliest consumer's priority so unrelated
            # files do not get moved ahead of a blocked consumer.
            for path in reversed(tuple(nx.topological_sort(self.graph))):
                for provider in self.graph.predecessors(path):
                    earliest[provider] = min(earliest[provider], earliest[path])
        except nx.NetworkXUnfeasible as error:
            reasons = [
                self.graph.edges[first, second]["reason"]
                for first, second in nx.find_cycle(self.graph)
            ]
            cycle = "\n".join(reasons)
            raise InvalidPackage(
                f"Cycle in single-unit order\n{cycle}\n"
                "Check the dependencies and reorder the explicit paths in sources.yaml."
            ) from error
        return tuple(
            nx.lexicographical_topological_sort(
                self.graph, key=lambda path: (self.regions[path], earliest[path], priority[path])
            )
        )


def _blocks(sources: SourceList) -> tuple[SourceOrderBlock, ...]:
    if not sources._order:
        return (SourceOrderBlock(sources.files, sources.files),)
    owners = {path: index for index, block in enumerate(sources._order) for path in block.files}
    groups: dict[int, list[Path]] = defaultdict(list)
    for path in sources.files:
        groups[owners.get(path, len(sources._order))].append(path)
    blocks = [
        replace(block, files=tuple(groups.get(index, ())))
        for index, block in enumerate(sources._order)
        if index in groups or block.header_searches
    ]
    if unknown := groups.get(len(sources._order)):
        blocks.append(SourceOrderBlock(tuple(unknown), tuple(unknown)))
    return tuple(blocks)


def _regions(blocks: tuple[SourceOrderBlock, ...], barriers: frozenset[Path]) -> dict[Path, int]:
    regions = {}
    region = 0
    for block in blocks:
        for path in block.files:
            if block.dependency or path in barriers:
                region += 1
                regions[path] = region
                region += 1
            else:
                regions[path] = region
        region += 1
    return regions


@dataclass(frozen=True)
class _Compilation:
    driver: Driver
    model: Compilation
    owners: dict[Path, Path]

    def location(self, location: SourceLocation) -> MacroLocation | None:
        if not location:
            return None
        manager: SourceManager = self.driver.sourceManager
        original = manager.getFullyExpandedLoc(location)
        path = manager.getFullPath(original.buffer)
        owner = original
        while included := manager.getIncludedFrom(owner.buffer):
            owner = included
        owner_path = self.owners.get(manager.getFullPath(owner.buffer))
        if owner_path is None:
            return None
        return MacroLocation(owner_path, path, manager.getLineNumber(original))


def _imports(compilation: _Compilation) -> list[_Edge]:
    from pyslang.syntax import SyntaxKind

    edges: list[_Edge] = []

    def add_import(node: PackageImportItemSyntax) -> None:
        if node.parent.kind != SyntaxKind.PackageImportDeclaration:
            return
        name = node.package.valueText
        package = compilation.model.getPackage(name)
        if package is None:
            return
        before = compilation.location(package.location)
        after = compilation.location(node.package.location)
        if before is not None and after is not None:
            edges.append(_Edge(before, after, f"package {name} must precede its import"))

    for tree in compilation.driver.syntaxTrees:
        tree.root.visit(lookup_table={SyntaxKind.PackageImportItem: add_import})
    return edges


def _missing_macro(diagnostic: Diagnostic) -> str | None:
    from pyslang import Diags

    if diagnostic.code == Diags.UnknownDirective and diagnostic.args:
        return str(diagnostic.args[0]).removeprefix("`")
    return None


def _macro_repairs(compilation: _Compilation, inventory: MacroInventory) -> dict[_MacroKey, _Edge]:
    repairs = {}
    for diagnostic in compilation.model.getAllDiagnostics():
        if not (name := _missing_macro(diagnostic)):
            continue
        location = compilation.location(diagnostic.location)
        writes = inventory.writes.get(name, ())
        if location is None or not writes:
            continue
        (write, *alternatives) = writes
        if alternatives or not (write.unconditional and write.is_define):
            paths = ", ".join(f"{item.location.path}:{item.location.line}" for item in writes)
            raise InvalidPackage(
                f"Cannot infer single-unit order for macro {name} at "
                f"{location.path}:{location.line}. Definitions or undefinitions at {paths}. "
                "Set the order explicitly."
            )
        if write.location.owner != location.owner:
            key = (name, write.location.owner, location.owner)
            repairs[key] = _Edge(
                write.location, location, f"macro {name} must be defined before use"
            )
    return repairs


def _required_macros(sources: SourceList, inventory: MacroInventory) -> dict[_MacroKey, _Edge]:
    # An initial value can make both orders valid with different semantics.
    predefined = {option.partition("=")[0].partition("(")[0].strip() for option in sources.defines}
    edges = {}
    for name, writes in inventory.writes.items():
        if name in predefined or len(writes) != 1 or inventory.unknown_effects:
            continue
        (write,) = writes
        if not (write.unconditional and write.is_define):
            continue
        for read in inventory.reads.get(name, ()):
            if read.required and write.location.owner != read.owner:
                key = (name, write.location.owner, read.owner)
                edges[key] = _Edge(write.location, read, f"macro {name} must be defined before use")
    return edges


def _report_ambiguity(interactions: list[_MacroInteraction]) -> None:
    if interactions:
        name, first, second = interactions[0]
        raise InvalidPackage(
            f"Ambiguous single-unit order for macro {name} between "
            f"{first.path}:{first.line} and {second.path}:{second.line}. "
            "List both files explicitly in the intended order."
        )


def _macro_interactions(inventory: MacroInventory) -> list[_MacroInteraction]:
    interactions: list[_MacroInteraction] = []
    names = inventory.writes.keys() | inventory.reads.keys()
    for name in sorted(names):
        writers = {write.location.owner: write.location for write in inventory.writes.get(name, ())}
        readers = {}
        # A conditional observation cannot be overridden by an inferred macro repair.
        for read in inventory.reads.get(name, ()):
            if read.conditional or read.owner not in readers:
                readers[read.owner] = read
        others = (*writers.values(), *readers.values())
        for first in writers.values():
            interactions.extend(
                (name, first, second) for second in others if first.owner != second.owner
            )
        # Computed or generated directives can change macros unseen by the raw lexer.
        for first in inventory.unknown_effects:
            interactions.extend(
                (f"{name} with a dynamic preprocessor directive", first, second)
                for second in others
                if first.owner != second.owner
            )
    return interactions


def _compile_inputs(sources: SourceList) -> _Compilation:
    driver, compilation = _compile(sources)
    return _Compilation(driver, compilation, {path.resolve(): path for path in sources.files})


def _syntax_by_file(snapshot: SingleUnitSnapshot) -> dict[Path, list[bytes]]:
    syntax: dict[Path, list[bytes]] = defaultdict(list)
    for path, digest in snapshot.members:
        syntax[path].append(digest)
    return syntax


def _verify_design(original: _Compilation, result: _Compilation) -> None:
    before = capture_single_unit(original.driver, original.model)
    after = capture_single_unit(result.driver, result.model)
    before_syntax = _syntax_by_file(before)
    after_syntax = _syntax_by_file(after)
    changed = [
        path
        for path in sorted(before_syntax.keys() | after_syntax.keys())
        if before_syntax.get(path) != after_syntax.get(path)
    ]
    if changed:
        paths = ", ".join(str(path) for path in changed[:3])
        raise InvalidPackage(
            f"The inferred single-unit order changes active syntax in {paths}. "
            "Set the order explicitly."
        )
    if (before.definitions, before.exports, before.loaded) != (
        after.definitions,
        after.exports,
        after.loaded,
    ) or _raw_errors(original.driver, original.model) != _raw_errors(result.driver, result.model):
        raise InvalidPackage(
            "The inferred single-unit order changes the active design. Set the order explicitly."
        )


def _active_includes(compilation: _Compilation) -> set[Path]:
    manager = compilation.driver.sourceManager
    return {
        manager.getFullPath(include.buffer.id)
        for tree in compilation.driver.syntaxTrees
        for include in tree.getIncludeDirectives()
        if compilation.location(include.syntax.sourceRange.start) is not None
    }


def _possible_include_only(sources: SourceList, inventory: MacroInventory) -> set[Path]:
    if not sources._order:
        return set()
    candidates = {
        path
        for block in _blocks(sources)
        if not block.dependency
        for path in set(block.files) - set(block.explicit)
        if path.suffix in HEADER_SUFFIXES
    }
    if not candidates:
        return set()
    # A header reached only from another header can still be include-only when
    # that other header stays primary. Preserve cycles without a retained root.
    reached = set().union(*inventory.included.values())
    roots = set(sources.files) - (reached & candidates)
    return candidates.intersection(
        path for owner in roots for path in inventory.included.get(owner, ())
    )


def _without_headers(sources: SourceList, headers: set[Path]) -> SourceList:
    return _with_order(sources, tuple(path for path in sources.files if path not in headers))


def _resolve_header_roles(
    sources: SourceList, original: _Compilation, inventory: MacroInventory
) -> tuple[SourceList, _Compilation, int]:
    candidates = _possible_include_only(sources, inventory)
    if not candidates:
        return sources, original, 0
    # A primary header's guard can hide its later textual inclusion in the
    # original compilation. Probe with the probable duplicates removed.
    reduced = _without_headers(sources, candidates)
    trial = _compile_inputs(reduced)
    included = candidates & _active_includes(trial)
    if included == candidates:
        return reduced, trial, 1
    if not included:
        return sources, original, 1
    reduced = _without_headers(sources, included)
    return reduced, _compile_inputs(reduced), 2


def _discover_headers(sources: SourceList) -> tuple[SourceList, dict[Path, int]]:
    if not any(block.header_searches for block in sources._order):
        return sources, {}

    incdirs = dict.fromkeys(sources.incdirs)
    owned = set(sources.files) | set(sources.excluded_files)
    candidates: dict[Path, int] = {}
    for index, block in enumerate(_blocks(sources)):
        for header in chain.from_iterable(search.files() for search in block.header_searches):
            incdirs[header.parent.resolve()] = None
            path = header.resolve()
            if not block.dependency and path not in owned:
                candidates.setdefault(path, index)
    return replace(sources, incdirs=tuple(incdirs)), candidates


def _required_headers(
    sources: SourceList,
    compilation: _Compilation,
    inventory: MacroInventory,
    candidates: tuple[Path, ...],
) -> set[Path]:
    if not candidates:
        return set()
    target_files = {
        path for block in _blocks(sources) if not block.dependency for path in block.files
    }
    missing = {
        name
        for item in compilation.model.getAllDiagnostics()
        if (name := _missing_macro(item)) is not None
        and name not in inventory.writes
        and (location := compilation.location(item.location)) is not None
        and location.owner in target_files
    }
    if not missing:
        return set()

    inventory = scan_macros(replace(sources, files=candidates))
    required = set()
    for name in sorted(missing):
        writes = inventory.writes.get(name, ())
        if len(writes) > 1:
            paths = ", ".join(str(path) for path in sorted({item.location.path for item in writes}))
            raise InvalidPackage(
                f"Cannot infer a standalone header for macro {name}. "
                f"Multiple possible definitions in {paths}. List the required header explicitly."
            )
        if writes and writes[0].unconditional and writes[0].is_define:
            required.add(writes[0].location.owner)
    return required


def _promote_headers(
    sources: SourceList,
    compilation: _Compilation,
    inventory: MacroInventory,
    candidates: dict[Path, int],
) -> SourceList:
    required = _required_headers(sources, compilation, inventory, tuple(candidates))
    if not required:
        return sources
    by_block: dict[int, list[Path]] = defaultdict(list)
    for path in sorted(required):
        by_block[candidates[path]].append(path)
    blocks = tuple(
        replace(block, files=(*by_block[index], *block.files))
        for index, block in enumerate(_blocks(sources))
    )
    files = tuple(path for block in blocks for path in block.files)
    _, packages = order_sources(tuple(sorted(required)), preserve_order=True)
    return _with_order(
        replace(sources, _order=blocks, package_files=(*sources.package_files, *packages)), files
    )


def _prepare_header_order(
    sources: SourceList,
) -> tuple[SourceList, _Compilation, MacroInventory, int]:
    sources, candidates = _discover_headers(sources)
    inventory = scan_macros(sources)
    # Honor the literal sequence before preprocessing. A compiler directive
    # found only by enumeration still bounds where files may move.
    literals = {path for block in sources._order for path in block.explicit}
    authored = _Ordering(sources, inventory.barriers - literals).files_in_order()
    if authored != sources.files:
        sources = _with_order(sources, authored)
    original = _compile_inputs(sources)
    promoted = _promote_headers(sources, original, inventory, candidates)
    if promoted is sources:
        return sources, original, inventory, 0
    return promoted, _compile_inputs(promoted), scan_macros(promoted), 1


def order_inputs(sources: SourceList) -> SourceList:
    """Resolve and verify a single-unit order without searching permutations."""
    sources, original, inventory, trials = _prepare_header_order(sources)
    selected, compiled, role_trials = _resolve_header_roles(sources, original, inventory)
    trials += role_trials
    removed = set(sources.files) - set(selected.files)
    if removed:
        inventory = scan_macros(selected)

    result, final = _repair_inputs(
        selected,
        compiled,
        inventory,
        _required_macros(selected, inventory),
        remaining=_MAX_TRIALS - trials,
    )
    if removed:
        _verify_header_roles(sources, original, final, removed)
    return result


def _verify_header_roles(
    sources: SourceList, original: _Compilation, final: _Compilation, removed: set[Path]
) -> None:
    if missing := removed - _active_includes(final):
        paths = ", ".join(map(str, sorted(missing)))
        raise InvalidPackage(
            f"Single-unit ordering could not confirm textual inclusion of {paths}. "
            "List standalone headers explicitly."
        )
    if not _compilation_errors(original.driver, original.model, sources, report_omissions=False):
        _verify_design(original, final)


def _repair_inputs(
    sources: SourceList,
    original: _Compilation,
    inventory: MacroInventory,
    repairs: dict[_MacroKey, _Edge],
    *,
    remaining: int,
) -> tuple[SourceList, _Compilation]:
    baseline_errors = _compilation_errors(
        original.driver, original.model, sources, report_omissions=False
    )
    interactions = _macro_interactions(inventory)
    current, compiled = sources, original
    tried = {sources.files}
    for _ in range(remaining + 1):
        repairs.update(_macro_repairs(compiled, inventory))
        ordered, ambiguous = _order_trial(
            current, compiled, inventory, interactions, repairs=repairs
        )
        if ordered == current.files:
            _report_ambiguity(ambiguous)
            _check_result(original, compiled, current, baseline_errors)
            return current, compiled
        if ordered in tried or len(tried) > remaining:
            break
        tried.add(ordered)
        current = _with_order(current, ordered)
        compiled = _compile_inputs(current)
    raise InvalidPackage(
        "Could not confirm a single-unit order within four trials. Set it explicitly."
    )


def _order_trial(
    sources: SourceList,
    compiled: _Compilation,
    inventory: MacroInventory,
    interactions: list[_MacroInteraction],
    *,
    repairs: dict[_MacroKey, _Edge],
) -> tuple[tuple[Path, ...], list[_MacroInteraction]]:
    ordering = _Ordering(sources, inventory.barriers)
    for edge in chain(repairs.values(), _imports(compiled)):
        ordering.add(edge)
    ambiguous = [
        (name, first, second)
        for name, first, second in interactions
        if (second.conditional or (name, first.owner, second.owner) not in repairs)
        and not ordering.constrained(first.owner, second.owner)
    ]
    return ordering.files_in_order(), ambiguous


def _with_order(sources: SourceList, ordered: tuple[Path, ...]) -> SourceList:
    packages = frozenset(sources.package_files)
    return replace(
        sources, files=ordered, package_files=tuple(path for path in ordered if path in packages)
    )


def _check_result(
    original: _Compilation,
    compiled: _Compilation,
    sources: SourceList,
    baseline_errors: tuple[str, ...],
) -> None:
    errors = _compilation_errors(compiled.driver, compiled.model, sources)
    if errors:
        diagnostics = "\n".join(errors)
        raise InvalidPackage(
            f"Single-unit ordering could not resolve compilation errors\n{diagnostics}"
        )
    if original is not compiled and not baseline_errors:
        _verify_design(original, compiled)
