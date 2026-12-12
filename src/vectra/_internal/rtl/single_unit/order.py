"""Resolve single-unit file precedence from PySlang and authored inputs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import source_location
from . import debug
from .compiler import (
    check_compilation,
    compilation_errors,
    compile_inputs,
    raw_errors,
)
from .packages import package_order
from .snapshot import capture_single_unit, directive_states, package_change

if TYPE_CHECKING:
    from pathlib import Path

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs
    from .snapshot import SingleUnitSnapshot


def sort_and_check(
    sources: SourceList, options: SingleUnitOptions
) -> tuple[SourceList, CompiledInputs]:
    """Use only active package edges and check the final single unit."""
    original = compile_inputs(sources)
    ordered = package_order(sources, original, options)
    if ordered == sources.files:
        check_compilation(original.driver, original.model, sources)
        return sources, original

    debug.changes(sources.files, ordered)
    packages = frozenset(sources.package_files)
    result = replace(
        sources, files=ordered, package_files=tuple(path for path in ordered if path in packages)
    )
    baseline = compilation_errors(original.driver, original.model, sources, report_omissions=False)
    final = compile_inputs(result, original)
    # Force elaboration before comparing instance counts. Even a failed
    # compilation can reveal a preprocessor branch changed by the move.
    errors = compilation_errors(final.driver, final.model, result)
    _verify_design(original, final, repairing=bool(baseline or errors))
    if errors:
        raise SingleUnitCheckError(result, errors)
    return result, final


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
