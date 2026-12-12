"""Resolve single-unit file precedence from PySlang and authored inputs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import chain, pairwise
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import section, source_location
from . import debug
from .compiler import (
    OrderingTrials,
    check_compilation,
    compilation_errors,
    raw_errors,
    syntax_members,
)
from .headers import (
    active_includes,
    discover_headers,
    promote_headers,
    resolve_header_roles,
    source_blocks,
    with_order,
)
from .macros import MacroLocation, active_barriers, scan_macros
from .snapshot import capture_single_unit, directive_states, package_change
from .unit_scope import UnitReferences

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang import Diagnostic
    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ....api.rtl import SourceList, SourceOrderBlock
    from .compiler import CompiledInputs
    from .macros import MacroInventory
    from .snapshot import SingleUnitSnapshot


_MacroKey = tuple[str, "Path", "Path"]
_MacroInteraction = tuple[str, MacroLocation, MacroLocation]


@dataclass(frozen=True)
class _Edge:
    before: MacroLocation
    after: MacroLocation
    reason: str

    def describe(self) -> str:
        first, second = self.before, self.after
        return f"{self.reason} ({first.describe()} before {second.describe()})"


class _Ordering:
    """Precedence constraints and the tie-break order for files that can move."""

    def __init__(self, sources: SourceList, barriers: frozenset[Path]) -> None:
        blocks = source_blocks(sources)
        self.files = sources.files
        self.components = {
            path: index for index, block in enumerate(blocks) for path in block.files
        }
        self.barriers = barriers
        self.regions = _regions(blocks, barriers)
        self.explicit: set[Path] = set()
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from(sources.files)
        for block in blocks:
            literals = tuple(path for path in block.explicit if path in self.graph)
            self.explicit.update(literals)
            for first, second in pairwise(literals):
                reason = (
                    f"explicit order puts {source_location(first)} before {source_location(second)}"
                )
                self._add(first, second, reason)

    def add(self, edge: _Edge) -> None:
        self._add(edge.before.owner, edge.after.owner, edge.describe())

    def _add(self, first: Path, second: Path, reason: str) -> None:
        if first == second:
            return
        if self.regions[first] > self.regions[second]:
            boundary = self._boundary(first, second)
            raise InvalidPackage(
                f"Single-unit order conflicts with {boundary}: {reason}. "
                "Check the explicit order in sources.yaml."
            )
        if not self.graph.has_edge(first, second):
            self.graph.add_edge(first, second, reason=reason)

    def _boundary(self, first: Path, second: Path) -> str:
        if self.components[first] != self.components[second]:
            return "a component boundary"
        barrier = next(
            path
            for path in self.files
            if path in self.barriers
            and self.regions[second] <= self.regions[path] <= self.regions[first]
        )
        return f"a compiler directive in {source_location(barrier)}"

    def constrained(self, first: Path, second: Path, *, conditional: bool) -> bool:
        if self.components[first] != self.components[second]:
            return True
        if first in self.explicit and second in self.explicit:
            return True
        # An inferred package edge cannot decide which branch an engineer intended.
        if conditional:
            return False
        return bool(
            nx.has_path(self.graph, first, second) or nx.has_path(self.graph, second, first)
        )

    def files_in_order(self) -> tuple[Path, ...]:
        priority = {path: index for index, path in enumerate(self.files)}
        if all(priority[first] < priority[second] for first, second in self.graph.edges) and all(
            self.regions[first] <= self.regions[second] for first, second in pairwise(self.files)
        ):
            return self.files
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


def _regions(blocks: tuple[SourceOrderBlock, ...], barriers: frozenset[Path]) -> dict[Path, int]:
    regions = {}
    region = 0
    for block in blocks:
        for path in block.files:
            if path in barriers:
                region += 1
                regions[path] = region
                region += 1
            else:
                regions[path] = region
        region += 1
    return regions


class _PackageUses:
    """Collect active package uses, ignoring names shadowed by a local class."""

    def __init__(self) -> None:
        self.uses: list[tuple[Token, str]] = []
        self.classes: dict[str, set[SyntaxNode]] = defaultdict(set)

    def add_class(self, node: ClassDeclarationSyntax) -> None:
        self.classes[node.name.valueText].add(node.parent)

    def add_import(self, node: PackageImportItemSyntax) -> None:
        from pyslang.syntax import SyntaxKind

        if node.parent.kind == SyntaxKind.PackageImportDeclaration:
            self.uses.append((node.package, "import"))

    def add_scope(self, node: ScopedNameSyntax) -> None:
        from pyslang.parsing import TokenKind
        from pyslang.syntax import SyntaxKind

        if (
            node.separator.kind != TokenKind.DoubleColon
            or node.left.kind != SyntaxKind.IdentifierName
        ):
            return
        token = node.left.identifier
        if scopes := self.classes.get(token.valueText):
            parent = node.parent
            while parent is not None:
                if parent in scopes:
                    return
                parent = parent.parent
        self.uses.append((token, "qualified use"))


def _possible_package_uses(compilation: CompiledInputs) -> Iterator[SyntaxNode]:
    """Skip self-contained members with no package or preprocessor syntax."""
    plain = {
        buffer
        for buffer, text in compilation.design_buffers()
        if not any(marker in text for marker in ("::", "import", "class", "`"))
    }
    for tree in compilation.model.getSyntaxTrees():
        if tree.isLibraryUnit:
            continue
        for member in syntax_members(tree):
            span = member.sourceRange
            if span.start.buffer != span.end.buffer or span.start.buffer not in plain:
                yield member


def _package_edges(compilation: CompiledInputs) -> list[_Edge]:
    from pyslang.syntax import SyntaxKind

    model = compilation.model
    if all(package is model.getStdPackage() for package in model.getPackages()):
        return []
    active = _PackageUses()
    visitors = {
        SyntaxKind.PackageImportItem: active.add_import,
        SyntaxKind.ScopedName: active.add_scope,
        SyntaxKind.ClassDeclaration: active.add_class,
    }
    for member in _possible_package_uses(compilation):
        member.visit(lookup_table=visitors)
    edges: list[_Edge] = []
    packages: dict[str, MacroLocation | None] = {}
    for token, use in active.uses:
        name = token.valueText
        if name not in packages:
            package = compilation.model.getPackage(name)
            packages[name] = compilation.location(package.location) if package is not None else None
        before = packages[name]
        if before is not None and (after := compilation.location(token.location)) is not None:
            edges.append(_Edge(before, after, f"package {name} must precede its {use}"))
    return edges


def _package_order(sources: SourceList, compiled: CompiledInputs) -> tuple[Path, ...]:
    edges = _package_edges(compiled)
    positions = {path: i for i, path in enumerate(sources.files)}
    if all(positions[edge.before.owner] <= positions[edge.after.owner] for edge in edges):
        return sources.files

    # As in ordinary package sorting, each component may sort its own packages.
    # Only providers acquire successors, so all other inputs keep their order.
    blocks = tuple(replace(block, explicit=()) for block in source_blocks(sources))
    barriers = active_barriers(compiled)
    ordering = _Ordering(replace(sources, _order=blocks), barriers)
    for edge in edges:
        ordering.add(edge)
    debug.constraints(None, sources.files, ordering.graph.edges(data="reason"))
    return ordering.files_in_order()


def sort_packages(sources: SourceList) -> tuple[SourceList, CompiledInputs]:
    """Use only active package edges and check the final single unit."""
    trials = OrderingTrials()
    original = trials.compile(sources)
    ordered = _package_order(sources, original)
    if ordered == sources.files:
        check_compilation(original.driver, original.model, sources)
        return sources, original

    debug.changes(sources.files, ordered)
    result = with_order(sources, ordered)
    baseline = compilation_errors(original.driver, original.model, sources, report_omissions=False)
    final = trials.retry(result, original, "sorting SystemVerilog packages")
    # Force elaboration before comparing instance counts. Even a failed
    # compilation can reveal a preprocessor branch changed by the move.
    errors = compilation_errors(final.driver, final.model, result)
    _verify_design(original, final, syntax_only=bool(baseline or errors))
    if errors:
        raise SingleUnitCheckError(result, errors)
    return result, final


def _missing_macro(diagnostic: Diagnostic) -> str | None:
    from pyslang import Diags

    if diagnostic.code == Diags.UnknownDirective and diagnostic.args:
        return str(diagnostic.args[0]).removeprefix("`")
    return None


def _macro_repairs(
    compilation: CompiledInputs, inventory: MacroInventory
) -> dict[_MacroKey, _Edge]:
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
            paths = ", ".join(item.location.describe() for item in writes)
            raise InvalidPackage(
                f"Cannot infer single-unit order for macro {name} at "
                f"{location.describe()}. Definitions or undefinitions at {paths}. "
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
        debug.log.debug("Unresolved macro interactions: %d", len(interactions))
        name, first, second = interactions[0]
        raise InvalidPackage(
            f"Ambiguous single-unit order for macro {name} between "
            f"{first.describe()} and {second.describe()}. "
            "List both files explicitly in the intended order."
        )


def _macro_interactions(inventory: MacroInventory) -> list[_MacroInteraction]:
    interactions: list[_MacroInteraction] = []
    names = inventory.writes.keys() | inventory.reads.keys()
    for name in sorted(names - inventory.shared_defines):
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


def _syntax_by_file(snapshot: SingleUnitSnapshot) -> dict[Path, list[bytes]]:
    syntax: dict[Path, list[bytes]] = defaultdict(list)
    for path, digest in snapshot.members:
        syntax[path].append(digest)
    return syntax


def _verify_directives(original: CompiledInputs, result: CompiledInputs) -> None:
    # Failed elaboration can change instance counts. Directive state is still
    # comparable for declarations present in both parses.
    _verify_packages(original, result, repairing=True)
    before = directive_states(original.model)
    for key, state in directive_states(result.model).items():
        if key in before and before[key] != state:
            name, path = key
            raise InvalidPackage(
                f"Ambiguous single-unit order changes compiler directives for {name} "
                f"in {source_location(path)}. List the files explicitly in the intended order."
            )


def _verify_packages(original: CompiledInputs, result: CompiledInputs, *, repairing: bool) -> None:
    if reason := package_change(original.model, result.model, repairing=repairing):
        raise InvalidPackage(
            f"Ambiguous single-unit order: reordering {reason}. "
            "List the files explicitly in the intended order."
        )


def _verify_design(
    original: CompiledInputs, result: CompiledInputs, *, syntax_only: bool = False
) -> None:
    debug.log.debug("Checking reordered design against the original compilation")
    before = capture_single_unit(original.driver, original.model, buffers=original.buffers)
    after = capture_single_unit(result.driver, result.model, buffers=result.buffers)
    before_syntax = _syntax_by_file(before)
    after_syntax = _syntax_by_file(after)
    changed = [
        path
        for path in sorted(before_syntax.keys() | after_syntax.keys())
        if before_syntax.get(path) != after_syntax.get(path)
    ]
    if changed:
        paths = ", ".join(map(source_location, changed[:3]))
        raise InvalidPackage(
            f"The inferred single-unit order changes active syntax in {paths}. "
            "Set the order explicitly."
        )
    if syntax_only:
        _verify_directives(original, result)
        return
    _verify_packages(original, result, repairing=False)
    if (before.definitions, before.exports, before.loaded) != (
        after.definitions,
        after.exports,
        after.loaded,
    ) or raw_errors(original.driver, original.model) != raw_errors(result.driver, result.model):
        raise InvalidPackage(
            "The inferred single-unit order changes the active design. Set the order explicitly."
        )


def _needs_literal_order(sources: SourceList) -> bool:
    positions = {path: i for i, path in enumerate(sources.files)}
    for block in sources._order:
        indices = (positions[path] for path in block.explicit if path in positions)
        if any(a > b for a, b in pairwise(indices)):
            return True
    return False


def _prepare_header_order(
    sources: SourceList,
    trials: OrderingTrials,
) -> tuple[SourceList, CompiledInputs, MacroInventory]:
    sources, candidates = discover_headers(sources)
    # Only an earlier glob overlapping a literal sequence normally requires
    # a raw directive scan before the first compilation.
    if _needs_literal_order(sources):
        inventory = scan_macros(sources)
        literals = {path for block in sources._order for path in block.explicit}
        authored = _Ordering(sources, inventory.barriers - literals).files_in_order()
        debug.log.debug("Restoring literal file order after overlapping globs")
        debug.changes(sources.files, authored)
        sources = with_order(sources, authored)
        original = trials.compile(sources)
    else:
        original = trials.compile(sources)
        inventory = original.macros(sources)
    while True:
        promoted = promote_headers(sources, original, inventory, candidates)
        if promoted is sources:
            return sources, original, inventory
        original = trials.retry(promoted, original, "adding standalone headers")
        sources = promoted
        inventory = original.macros(sources)


def order_inputs(sources: SourceList) -> tuple[SourceList, CompiledInputs]:
    """Resolve and verify a single-unit order without searching permutations."""
    trials = OrderingTrials()
    with section(debug.log, "Resolve header roles"):
        sources, original, inventory = _prepare_header_order(sources, trials)
        selected, compiled = resolve_header_roles(sources, original, trials)
    removed = set(sources.files) - set(selected.files)
    if removed:
        inventory = compiled.macros(selected)

    with section(debug.log, "Resolve file order"):
        result, final = _repair_inputs(
            selected,
            compiled,
            inventory,
            _required_macros(selected, inventory),
            trials=trials,
        )
    if removed:
        _verify_header_roles(sources, original, final, removed)
    check_compilation(final.driver, final.model, result)
    debug.log.debug(
        "Order accepted: retries=%d/%d files=%d textual headers removed=%d",
        trials.count,
        trials.limit,
        len(result.files),
        len(removed),
    )
    return result, final


def _verify_header_roles(
    sources: SourceList, original: CompiledInputs, final: CompiledInputs, removed: set[Path]
) -> None:
    if missing := removed - active_includes(final):
        paths = ", ".join(map(source_location, sorted(missing)))
        raise InvalidPackage(
            f"Single-unit ordering could not confirm textual inclusion of {paths}. "
            "List standalone headers explicitly."
        )
    errors = compilation_errors(original.driver, original.model, sources, report_omissions=False)
    _verify_repair(original, final, errors)


def _verify_repair(
    original: CompiledInputs, final: CompiledInputs, errors: tuple[str, ...]
) -> None:
    if original is final:
        return
    if errors:
        # Repairing missing macro definitions can legitimately introduce tokens.
        _verify_directives(original, final)
    else:
        _verify_design(original, final)


def _repair_inputs(
    sources: SourceList,
    original: CompiledInputs,
    inventory: MacroInventory,
    repairs: dict[_MacroKey, _Edge],
    *,
    trials: OrderingTrials,
) -> tuple[SourceList, CompiledInputs]:
    baseline_errors = compilation_errors(
        original.driver, original.model, sources, report_omissions=False
    )
    debug.log.debug("Ordering baseline: %d errors after omission filtering", len(baseline_errors))
    interactions = _macro_interactions(inventory)
    current, compiled = sources, original
    tried = {sources.files}
    while True:
        repairs.update(_macro_repairs(compiled, inventory))
        ordered, ambiguous = _order_trial(
            current, compiled, inventory, interactions, repairs=repairs
        )
        if ordered == current.files:
            _report_ambiguity(ambiguous)
            _verify_repair(original, compiled, baseline_errors)
            return current, compiled
        if ordered in tried:
            raise InvalidPackage(
                f"Single-unit ordering repeated a previous order after {trials.count} trials. "
                "List the affected files explicitly in sources.yaml."
            )
        tried.add(ordered)
        current = with_order(current, ordered)
        compiled = trials.retry(current, compiled, "reordering files")


def _order_trial(
    sources: SourceList,
    compiled: CompiledInputs,
    inventory: MacroInventory,
    interactions: list[_MacroInteraction],
    *,
    repairs: dict[_MacroKey, _Edge],
) -> tuple[tuple[Path, ...], list[_MacroInteraction]]:
    ordering = _Ordering(sources, inventory.barriers)
    references = UnitReferences(compiled)
    imports = (
        _Edge(before, after, f"{name} before use")
        for before, after, name in references.import_edges.values()
    )
    for edge in chain(repairs.values(), _package_edges(compiled), imports):
        ordering.add(edge)
    ambiguous = [
        (name, first, second)
        for name, first, second in interactions
        if (second.conditional or (name, first.owner, second.owner) not in repairs)
        and not ordering.constrained(first.owner, second.owner, conditional=second.conditional)
    ]
    for (first, second), (before, after, name) in references.edges.items():
        # A forward reference may be legal. Never override a required order for it.
        if (second, first) in references.edges:
            references.note_limit(after, "mutual references")
        elif ordering.regions[first] > ordering.regions[second] or nx.has_path(
            ordering.graph, second, first
        ):
            references.note_limit(after, f"a forward reference to {name}")
        else:
            ordering.add(_Edge(before, after, f"$unit declaration {name} before use"))
    debug.constraints(inventory, sources.files, ordering.graph.edges(data="reason"))
    ordered = ordering.files_in_order()
    debug.changes(sources.files, ordered)
    if ordered == sources.files:
        references.warn_if_incomplete()
    return ordered, ambiguous
