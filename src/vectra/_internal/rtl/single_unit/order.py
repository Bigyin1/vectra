"""Resolve single-unit file precedence from PySlang and authored inputs."""

from __future__ import annotations

from collections import defaultdict
from itertools import chain, pairwise
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import section, source_location
from . import debug
from .compiler import (
    OrderingTrials,
    check_compilation,
    compilation_errors,
    raw_errors,
)
from .directives import active_barriers, check_directive_order
from .graph import Constraint, FileOrder
from .headers import (
    active_includes,
    discover_headers,
    promote_headers,
    resolve_header_roles,
    with_order,
)
from .macros import MacroLocation, scan_macros
from .packages import package_edges, package_order
from .snapshot import capture_single_unit, changed_after_repair, directive_states, package_change
from .unit_scope import UnitReferences

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import Diagnostic

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs
    from .macros import MacroInventory
    from .snapshot import SingleUnitSnapshot


_MacroKey = tuple[str, "Path", "Path"]
_MacroInteraction = tuple[str, MacroLocation, MacroLocation]


def sort_packages(
    sources: SourceList, options: SingleUnitOptions
) -> tuple[SourceList, CompiledInputs]:
    """Use only active package edges and check the final single unit."""
    trials = OrderingTrials(options)
    original = trials.compile(sources)
    ordered = package_order(sources, original, options)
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
    _verify_design(original, final, repairing=bool(baseline or errors))
    if errors:
        raise SingleUnitCheckError(result, errors)
    return result, final


def _missing_macro(diagnostic: Diagnostic) -> str | None:
    from pyslang import Diags

    if diagnostic.code == Diags.UnknownDirective and diagnostic.args:
        return str(diagnostic.args[0]).removeprefix("`")
    return None


def _macro_repairs(
    compilation: CompiledInputs, inventory: MacroInventory, ordering: FileOrder
) -> dict[_MacroKey, Constraint]:
    repairs = {}
    for diagnostic in compilation.model.getAllDiagnostics():
        if not (name := _missing_macro(diagnostic)):
            continue
        location = compilation.location(diagnostic.location)
        writes = inventory.writes.get(name, ())
        if location is None or not writes or not ordering.full_order(location.owner):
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
            repairs[key] = Constraint(
                write.location, location, f"macro {name} must be defined before use"
            )
    return repairs


def _required_macros(sources: SourceList, inventory: MacroInventory) -> dict[_MacroKey, Constraint]:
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
                edges[key] = Constraint(
                    write.location, read, f"macro {name} must be defined before use"
                )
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


def _check_active_syntax(changed: list[Path]) -> None:
    if changed:
        paths = ", ".join(map(source_location, changed[:3]))
        raise InvalidPackage(
            f"The inferred single-unit order changes active syntax in {paths}. "
            "Set the order explicitly."
        )


def _verify_design(
    original: CompiledInputs, result: CompiledInputs, *, repairing: bool = False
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
    _check_active_syntax(changed)
    if repairing:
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


def _needs_literal_order(sources: SourceList, options: SingleUnitOptions) -> bool:
    positions = {path: i for i, path in enumerate(sources.files)}
    for block in sources._order:
        indices = (positions[path] for path in block.literals(options) if path in positions)
        if any(a > b for a, b in pairwise(indices)):
            return True
    return False


def _prepare_header_order(
    sources: SourceList,
    trials: OrderingTrials,
) -> tuple[SourceList, CompiledInputs, MacroInventory]:
    sources, candidates = discover_headers(sources, trials.options)
    # Only an earlier glob overlapping a literal sequence normally requires
    # a raw directive scan before the first compilation.
    if _needs_literal_order(sources, trials.options):
        inventory = scan_macros(sources)
        literals = {path for block in sources._order for path in block.literals(trials.options)}
        authored = FileOrder(
            sources, inventory.barriers - literals, trials.options
        ).files_in_order()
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
        trial = trials.retry(promoted, original, "adding standalone headers")
        inventory = trial.macros(promoted)
        stateful = inventory.barriers.intersection(set(promoted.files) - set(sources.files))
        if stateful:
            paths = ", ".join(map(source_location, sorted(stateful)))
            raise InvalidPackage(
                f"Standalone headers with compiler directives require manual ordering in {paths}. "
                "List these headers explicitly in sources.yaml."
            )
        _check_active_syntax(changed_after_repair(original, trial))
        sources, original = promoted, trial


def order_inputs(
    sources: SourceList, options: SingleUnitOptions
) -> tuple[SourceList, CompiledInputs]:
    """Resolve and verify a single-unit order without searching permutations."""
    trials = OrderingTrials(options)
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
    if len(inventory.barriers) > 1:
        check_directive_order(result, active_barriers(final), options)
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
    _verify_repair(original, final, sources)


def _verify_repair(original: CompiledInputs, final: CompiledInputs, sources: SourceList) -> None:
    if original is final:
        return
    errors = compilation_errors(original.driver, original.model, sources, report_omissions=False)
    debug.log.debug("Ordering baseline: %d errors after omission filtering", len(errors))
    if errors:
        _check_active_syntax(changed_after_repair(original, final))
        _verify_directives(original, final)
    else:
        _verify_design(original, final)


def _repair_inputs(
    sources: SourceList,
    original: CompiledInputs,
    inventory: MacroInventory,
    repairs: dict[_MacroKey, Constraint],
    *,
    trials: OrderingTrials,
) -> tuple[SourceList, CompiledInputs]:
    interactions = _macro_interactions(inventory)
    current, compiled = sources, original
    tried = {sources.files}
    while True:
        ordering = FileOrder(current, inventory.barriers, trials.options)
        repairs.update(_macro_repairs(compiled, inventory, ordering))
        ordered, ambiguous = _order_trial(
            ordering,
            compiled,
            inventory,
            interactions,
            repairs=repairs,
        )
        if ordered == current.files:
            _report_ambiguity(ambiguous)
            _verify_repair(original, compiled, sources)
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
    ordering: FileOrder,
    compiled: CompiledInputs,
    inventory: MacroInventory,
    interactions: list[_MacroInteraction],
    *,
    repairs: dict[_MacroKey, Constraint],
) -> tuple[tuple[Path, ...], list[_MacroInteraction]]:
    references = UnitReferences(compiled)
    imports = (
        Constraint(before, after, f"{name} before use")
        for before, after, name in references.import_edges.values()
    )
    for edge in package_edges(compiled):
        ordering.add(edge, package=True)
    for edge in chain(repairs.values(), imports):
        ordering.add(edge)
    ambiguous = [
        (name, first, second)
        for name, first, second in interactions
        if (second.conditional or (name, first.owner, second.owner) not in repairs)
        and not ordering.constrained(first.owner, second.owner, conditional=second.conditional)
    ]
    _add_unit_references(ordering, references)
    debug.constraints(inventory, ordering.files, ordering.graph.edges(data="reason"))
    ordered = ordering.files_in_order()
    debug.changes(ordering.files, ordered)
    if ordered == ordering.files:
        references.warn_if_incomplete()
    return ordered, ambiguous


def _add_unit_references(ordering: FileOrder, references: UnitReferences) -> None:
    for (first, second), (before, after, name) in references.edges.items():
        # A forward reference may be legal. Never override a required order for it.
        if not ordering.full_order(second):
            continue
        if (second, first) in references.edges:
            references.note_limit(after, "mutual references")
        elif ordering.conflicts(first, second):
            references.note_limit(after, f"a forward reference to {name}")
        else:
            ordering.add(Constraint(before, after, f"$unit declaration {name} before use"))
