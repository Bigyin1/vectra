"""Validate an RTL source list and conservatively remove unused inputs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import cached_property
from time import perf_counter
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import display_errors, section
from ..run_report import decisions, timed
from ..syntax import buffer_text
from . import debug
from .compiler import (
    compilation_errors,
    compile_sources,
    error_change,
    error_files,
    has_inputs,
    include_roots,
    module_definitions,
    require_top,
    syntax_members,
)
from .diagnostics import Group, Rollup, RtlDiagnostic
from .packages import forward_references
from .parse_limit import ParseErrorLimit
from .snapshot import capture_single_unit, package_change

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, SourceManager
    from pyslang.ast import Compilation
    from pyslang.syntax import BindDirectiveSyntax, ExternModuleDeclSyntax, SyntaxNode

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs
    from .snapshot import SingleUnitSnapshot


log = logging.getLogger("vectra.api.single_unit")


@dataclass(frozen=True)
class SingleUnitReport:
    """Diagnostics shared by the Python API, CLI and YAML, plus unused input candidates."""

    issues: tuple[RtlDiagnostic, ...] = ()
    unused_files: tuple[Path, ...] = ()
    unused_vlibs: tuple[Path, ...] = ()
    unused_incdirs: tuple[Path, ...] = ()
    unused_skipped_reason: str | None = None

    @property
    def rollup(self) -> dict[str, object]:
        """Aggregate the complete set of diagnostics independently of console limits."""
        return Rollup(self.issues).record()

    def _render(self, group: Group) -> tuple[str, ...]:
        return tuple(i.rendered or i.message for i in self.issues if i.group == group)

    @property
    def order_errors(self) -> tuple[str, ...]:
        return self._render("order_errors")

    @property
    def order_warnings(self) -> tuple[str, ...]:
        return self._render("order_warnings")

    @property
    def design_errors(self) -> tuple[str, ...]:
        return self._render("design_errors")

    @property
    def design_warnings(self) -> tuple[str, ...]:
        return self._render("design_warnings")

    @property
    def diagnostics(self) -> tuple[str, ...]:
        """All blocking errors, with order and input errors first."""
        return self.order_errors + self.design_errors


def validate_single_unit(sources: SourceList) -> SingleUnitReport:
    """Compile in the supplied order and compilation mode and report unused candidates.

    Require explicit roots to avoid elaborating library wrappers with default parameters.
    Filter unknown-module diagnostics for known black boxes and modules in
    unselected File Sets. Explicit exclusions may still cause compilation errors.
    """
    with debug.operation("validate_single_unit", sources):
        require_top(sources)
        has_inputs(sources)
        try:
            compiled = compile_sources(sources)
        except ParseErrorLimit as error:
            return _parse_failure(error)
        early = tuple(forward_references(compiled))
        _require_tops(sources, compiled, early, strict=True)
        return _validate(_Analysis(sources, compiled), early)


check_report: ContextVar[Callable[[SingleUnitReport], None] | None] = ContextVar(
    "check_report", default=None
)


def narrow_single_unit(sources: SourceList) -> SourceList:
    """Remove unused inputs only when the design and raw diagnostics stay the same."""
    if not has_inputs(sources):
        return sources
    with debug.operation("narrow_single_unit", sources):
        try:
            compiled = compile_sources(sources)
        except ParseErrorLimit as error:
            return keep_unchecked_inputs(sources, error)
        return _narrow_checked(_Analysis(sources, compiled))


def _parse_failure(error: ParseErrorLimit) -> SingleUnitReport:
    return SingleUnitReport(issues=error.issues, unused_skipped_reason="parse_error_limit")


def keep_unchecked_inputs(sources: SourceList, error: ParseErrorLimit) -> SourceList:
    """The check fails. A tool run keeps its original inputs with a warning."""
    deliver_report(sources, _parse_failure(error))
    log.warning(
        "Keeping original inputs without package sorting, top validation or narrowing.\n%s",
        error,
    )
    return sources


def _parse_report(
    sources: SourceList, compiled: CompiledInputs, early: tuple[RtlDiagnostic, ...]
) -> SingleUnitReport:
    from .check import parse_messages

    messages = tuple(parse_messages(compiled))
    if trace := decisions.get():
        trace.includes = list(debug.include_events(compiled))
    return SingleUnitReport(
        issues=early + sources._order_warnings + messages,
        unused_skipped_reason="invalid_top" if sources.tops else "no_top",
    )


def _require_tops(
    sources: SourceList, compiled: CompiledInputs, early: tuple[RtlDiagnostic, ...], *, strict: bool
) -> None:
    from .check import top_errors

    if errors := top_errors(compiled, strict=strict):
        report = _parse_report(sources, compiled, early + errors)
        if trace := decisions.get():
            trace.report = report
        if check := check_report.get():
            check(report)
        raise InvalidPackage(display_errors((), report.order_errors))


@dataclass(frozen=True)
class _Analysis:
    """Share unused-input analysis between reporting and narrowing in a single run."""

    sources: SourceList
    compiled: CompiledInputs

    @cached_property
    def unused(self) -> tuple[SingleUnitReport, set[Path], SourceList]:
        return _unused_inputs(self.sources, self.compiled)


def _validate(analysis: _Analysis, early: tuple[RtlDiagnostic, ...]) -> SingleUnitReport:
    from .check import check_messages

    sources, compiled = analysis.sources, analysis.compiled
    if not sources.tops:
        return _parse_report(sources, compiled, early)
    issues = early + sources._order_warnings + tuple(check_messages(compiled))
    if trace := decisions.get():
        trace.includes = list(debug.include_events(compiled))
    if any(issue.severity == "error" for issue in issues):
        return SingleUnitReport(issues=issues, unused_skipped_reason="compilation_errors")
    report, _, trimmed = analysis.unused
    return replace(_with_models(report, sources, trimmed), issues=issues)


def _log_order(warnings: tuple[RtlDiagnostic, ...]) -> None:
    if warnings and not check_report.get() and log.isEnabledFor(logging.WARNING):
        log.warning("File order warning: %s", "\n".join(i.rendered or i.message for i in warnings))


def _diagnose(
    sources: SourceList,
    compiled: CompiledInputs,
    original: CompiledInputs | None,
    *,
    check_selection: bool,
) -> _Analysis:
    from .check import sorting_warnings

    check = check_report.get()
    need_order = original is not None or check is not None or decisions.get() is not None
    early = tuple(forward_references(compiled)) if need_order else ()
    if original is not None:
        moves = tuple(sorting_warnings(original, compiled, early))
        if moves:
            sources = replace(sources, _order_warnings=moves)
        _log_order(moves + early)
    if check_selection:
        _require_tops(sources, compiled, early, strict=check is not None)
    analysis = _Analysis(sources, compiled)
    if check or decisions.get():
        deliver_report(sources, _validate(analysis, early))
    elif log.isEnabledFor(logging.DEBUG):
        compilation_errors(compiled)
    return analysis


def deliver_report(sources: SourceList, result: SingleUnitReport) -> None:
    check = check_report.get()
    if trace := decisions.get():
        trace.report = result
        trace.checked = check is not None
    if check:
        check(result)
        if result.diagnostics:
            raise SingleUnitCheckError(
                sources, result.design_errors, order_errors=result.order_errors
            )


def finish_check(
    sources: SourceList,
    compiled: CompiledInputs,
    original: CompiledInputs | None,
    *,
    narrow: bool,
    check_selection: bool,
) -> SourceList:
    """Check the final order on demand. Ordinary tool runs only warn about moves."""
    if log.isEnabledFor(logging.DEBUG):
        debug.listing("Active package files", sources.package_files)
    with timed("diagnostics"):
        analysis = _diagnose(sources, compiled, original, check_selection=check_selection)
        sources = analysis.sources
    if narrow and not check_report.get():
        with timed("narrowing"), debug.operation("narrow_single_unit", sources):
            result = _narrow_checked(analysis)
        log.info(
            "Narrowing result: files=%d -> %d, incdirs=%d -> %d, vlibs=%d -> %d",
            len(sources.files),
            len(result.files),
            len(sources.incdirs),
            len(result.incdirs),
            len(sources.vlibs),
            len(result.vlibs),
        )
        return result
    return sources


def _has_elaborated_tops(compiled: CompiledInputs) -> bool:
    if not compiled.sources.tops:
        return False
    # Standalone narrowing may reach here before any diagnostic request.
    compiled.model.getAllDiagnostics()
    roots = compiled.model.getRoot().topInstances
    return set(compiled.sources.tops).issubset(instance.name for instance in roots)


def _narrow_checked(analysis: _Analysis) -> SourceList:
    sources, compiled = analysis.sources, analysis.compiled
    if not _has_elaborated_tops(compiled):
        return sources
    report, unused, trimmed = analysis.unused
    _record_candidates(report, sources, trimmed)
    if not (report.unused_files or report.unused_vlibs or report.unused_incdirs):
        return trimmed
    reduction = _Reduction(trimmed, compiled, report, unused)
    reason = reduction.attempt("full", report)
    if not reason:
        return reduction.current
    reduction.retry_categories()
    if reduction.current is not trimmed:
        return reduction.current
    if trace := decisions.get():
        trace.reduction_fallback = reason
    log.warning(
        "Kept the %s %s source list because the trial %s "
        "(source files=%d, Verilog libraries=%d, include directories=%d)",
        "original" if trimmed is sources else "remaining",
        "single-unit" if sources.single_unit else "multi-unit",
        reason,
        len(report.unused_files),
        len(report.unused_vlibs),
        len(report.unused_incdirs),
    )
    return trimmed


def _record_candidates(
    candidates: SingleUnitReport, sources: SourceList, trimmed: SourceList
) -> None:
    trace = decisions.get()
    if trimmed is not sources:
        log.info(
            "Removed unused blackbox inputs: files=%d libraries=%d",
            len(sources.files) - len(trimmed.files),
            len(sources.vlibs) - len(trimmed.vlibs),
        )
        if trace:
            trace.trimmed_models = True
    # Non-strict runs can still narrow with existing errors. Report what actually ran.
    if trace and trace.report and trace.report.unused_skipped_reason:
        trace.report = replace(
            _with_models(candidates, sources, trimmed), issues=trace.report.issues
        )


@dataclass
class _Reduction:
    """Keep accepted removals while validating every trial against the same baseline."""

    current: SourceList
    original: CompiledInputs
    candidates: SingleUnitReport
    unused: set[Path]
    accepted: SingleUnitReport = SingleUnitReport()

    @cached_property
    def baseline(self) -> SingleUnitSnapshot:
        return capture_single_unit(self.original)

    def retry_categories(self) -> None:
        files = self.candidates.unused_files
        if files:
            self.attempt("files", SingleUnitReport(unused_files=files))
            if not self.accepted.unused_files and (
                retry := _retry_candidates(self.original, files)
            ):
                log.info("Retrying with independent source files only.")
                self.attempt("independent_files", retry)
        if libraries := self.candidates.unused_vlibs:
            self.attempt("vlibs", replace(self.accepted, unused_vlibs=libraries))
        if directories := self.candidates.unused_incdirs:
            self.attempt("incdirs", replace(self.accepted, unused_incdirs=directories))

    def attempt(self, mode: str, proposed: SingleUnitReport) -> str | None:
        # Each category is visited once. Only the original full trial can recur.
        if mode != "full" and proposed == self.candidates:
            return None
        start = perf_counter()
        reduced = _without_unused(self.current, proposed)
        with section(
            log,
            "Checking reduction (%s): files=%d vlibs=%d incdirs=%d",
            mode,
            len(reduced.files),
            len(reduced.vlibs),
            len(reduced.incdirs),
        ):
            reason = self._check(reduced, proposed)
        if trace := decisions.get():
            trace.attempts.append(
                {
                    "mode": mode,
                    "accepted": reason is None,
                    "reason": reason,
                    "elapsed_ms": round((perf_counter() - start) * 1000, 3),
                    "candidate_files": len(proposed.unused_files),
                    "candidate_vlibs": len(proposed.unused_vlibs),
                    "candidate_incdirs": len(proposed.unused_incdirs),
                }
            )
        if reason:
            log.info("Rejected %s reduction: %s", mode, reason)
        else:
            self.current = reduced
            self.accepted = proposed
            log.debug(
                "Reduction accepted: removed files=%d vlibs=%d incdirs=%d",
                len(proposed.unused_files),
                len(proposed.unused_vlibs),
                len(proposed.unused_incdirs),
            )
        return reason

    def _check(self, reduced: SourceList, proposed: SingleUnitReport) -> str | None:
        try:
            with timed("trial_compile"):
                trial = compile_sources(reduced)
        except InvalidPackage as error:
            return f"prevented recompilation: {error}"
        if change := error_change(self.original, trial):
            return change
        if reason := package_change(self.original.model, trial.model):
            return reason
        return _input_change(
            self.baseline, capture_single_unit(trial), self._allowed_losses(proposed)
        )

    def _allowed_losses(self, proposed: SingleUnitReport) -> set[Path]:
        if proposed == self.candidates:
            return self.unused
        # A partial trial may lose only the files and library cells it actually removed.
        files = {path.resolve() for path in proposed.unused_files}
        if proposed.unused_vlibs:
            libraries = {path.resolve() for path in proposed.unused_vlibs}
            files.update(p for p in self.unused if p in libraries or p.parent in libraries)
        return files


def _retry_candidates(
    compiled: CompiledInputs, candidates: tuple[Path, ...]
) -> SingleUnitReport | None:
    """Try only independent source files, preserving libraries and existing errors."""
    from pyslang.syntax import SyntaxKind

    manager = compiled.driver.sourceManager
    keep = error_files(compiled.model)

    # References can trigger -y lookup even inside an uninstantiated module.
    def keep_consumer(node: SyntaxNode) -> None:
        keep.add(manager.getFullPath(node.sourceRange.start.buffer))

    if any(path.is_dir() for path in compiled.sources._analysis_vlibs):
        references = {
            SyntaxKind.HierarchyInstantiation: keep_consumer,
            SyntaxKind.PackageImportItem: keep_consumer,
            SyntaxKind.ScopedName: keep_consumer,
            SyntaxKind.VirtualInterfaceType: keep_consumer,
        }
        for tree in compiled.model.getSyntaxTrees():
            tree.root.visit(lookup_table=references)
    files = tuple(path for path in candidates if path.resolve() not in keep)
    if not files or files == candidates:
        return None
    return SingleUnitReport(unused_files=files)


def _without_unused(sources: SourceList, report: SingleUnitReport) -> SourceList:
    unused_files = set(report.unused_files)
    unused_vlibs = set(report.unused_vlibs)
    unused_incdirs = set(report.unused_incdirs)
    return replace(
        sources,
        files=tuple(path for path in sources.files if path not in unused_files),
        # Narrowing may discard entire dependencies after their tops have been checked.
        _top_scopes=tuple(scope for scope in sources._top_scopes if scope.tops is None),
        package_files=tuple(path for path in sources.package_files if path not in unused_files),
        vlibs=tuple(path for path in sources.vlibs if path not in unused_vlibs),
        incdirs=tuple(path for path in sources.incdirs if path not in unused_incdirs),
    )


def _input_change(
    before: SingleUnitSnapshot, after: SingleUnitSnapshot, unused: set[Path]
) -> str | None:
    if (after.definitions, after.exports) != (before.definitions, before.exports):
        return "changed elaborated definitions or DPI exports"
    if after.loaded - before.loaded:
        return "loaded different source or library files"
    lost = before.loaded - after.loaded
    if uncertain := lost - unused:
        return f"dropped an input whose role could not be determined ({min(uncertain)})"
    expected = tuple(item for item in before.members if item[0] not in lost)
    if after.members != expected:
        return "changed the active preprocessed syntax"
    return None


def _module_only_files(compilation: Compilation) -> set[Path]:
    from pyslang.syntax import SyntaxKind

    modules: set[Path] = set()
    other: set[Path] = set()
    manager: SourceManager = compilation.sourceManager
    for tree in compilation.getSyntaxTrees():
        for node in syntax_members(tree):
            path = manager.getFullPath(node.sourceRange.start.buffer)
            if node.kind == SyntaxKind.ModuleDeclaration:
                modules.add(path)
            else:
                other.add(path)
    return modules - other


def _loaded_files(manager: SourceManager, buffers: list[BufferID]) -> tuple[set[Path], set[Path]]:
    from pyslang import BufferKind

    paths: set[Path] = set()
    keep: set[Path] = set()
    for buffer in buffers:
        kind = manager.getBufferKind(buffer)
        if kind not in {BufferKind.DesignFile, BufferKind.LibraryFile, BufferKind.IncludeFile}:
            continue
        path = manager.getFullPath(buffer)
        if kind != BufferKind.IncludeFile:
            paths.add(path)
        # Directives (including macros) and includes may be used outside the file's modules.
        if kind == BufferKind.IncludeFile or "`" in buffer_text(manager, buffer):
            keep.add(path)
    return paths, keep


def _referenced_modules(compilation: Compilation) -> tuple[set[Path], set[str]]:
    """Bind directives and extern prototypes can require uninstantiated definitions."""
    from pyslang.syntax import HierarchyInstantiationSyntax, IdentifierNameSyntax, SyntaxKind

    manager = compilation.sourceManager
    keep: set[Path] = set()
    required: set[str] = set()

    def record_bind(node: BindDirectiveSyntax) -> None:
        keep.add(manager.getFullPath(node.sourceRange.start.buffer))
        # Hierarchical targets are instance paths, not definition names.
        if isinstance(node.target, IdentifierNameSyntax):
            required.add(node.target.identifier.valueText)
        if isinstance(node.instantiation, HierarchyInstantiationSyntax):
            required.add(node.instantiation.type.valueText)

    def record_extern(node: ExternModuleDeclSyntax) -> None:
        required.add(node.header.name.valueText)

    references = {
        SyntaxKind.BindDirective: record_bind,
        SyntaxKind.ExternModuleDecl: record_extern,
    }
    for tree in compilation.getSyntaxTrees():
        tree.root.visit(lookup_table=references)
    return keep, required


def _trim_models(sources: SourceList, compiled: CompiledInputs, referenced: set[str]) -> SourceList:
    """Drop complete leaf groups only when the visible compilation stays identical."""
    from ....api.rtl import _ModelGroup

    if not sources._has_blackbox_inputs or compilation_errors(compiled):
        return sources
    groups = sources._model_groups or (
        _ModelGroup(sources.blackboxes, sources.blackbox_files, sources.blackbox_vlibs),
    )
    names = compiled.missing | referenced
    retained = tuple(group for group in groups if group.must_keep(names, sources._protected_inputs))
    if len(retained) == len(groups):
        return sources

    files = set(sources.blackbox_files) - sources._protected_inputs
    libraries = set(sources.blackbox_vlibs) - sources._protected_inputs
    for group in retained:
        files.difference_update(group.files)
        libraries.difference_update(group.vlibs)
    if not files and not libraries:
        return sources
    result = replace(
        sources,
        files=tuple(p for p in sources.files if p not in files),
        vlibs=tuple(p for p in sources.vlibs if p not in libraries),
        blackbox_files=tuple(p for p in sources.blackbox_files if p not in files),
        blackbox_vlibs=tuple(p for p in sources.blackbox_vlibs if p not in libraries),
        blackboxes=tuple(dict.fromkeys(name for group in retained for name in group.modules)),
        _model_groups=retained,
        _skipped_omission_roots=sources._skipped_omission_roots.union(files, libraries),
    )
    # A skipped library directory may have hidden a nested search path.
    if (
        result._analysis_vlibs != sources._analysis_vlibs
        or result._analysis_incdirs != sources._analysis_incdirs
    ):
        return sources
    return result


def _with_models(
    report: SingleUnitReport, sources: SourceList, trimmed: SourceList
) -> SingleUnitReport:
    if sources is trimmed:
        return report
    files = set(sources.blackbox_files).difference(trimmed.blackbox_files)
    libraries = set(sources.blackbox_vlibs).difference(trimmed.blackbox_vlibs)
    files.update(report.unused_files)
    libraries.update(report.unused_vlibs)
    return replace(
        report,
        unused_files=tuple(p for p in sources.files if p in files),
        unused_vlibs=tuple(p for p in sources.vlibs if p in libraries),
    )


def _unused_paths(compiled: CompiledInputs) -> tuple[set[Path], set[Path], set[str]]:
    manager: SourceManager = compiled.driver.sourceManager
    loaded, keep = _loaded_files(manager, compiled.buffers)
    referenced, names = _referenced_modules(compiled.model)
    keep.update(referenced)
    for definition in module_definitions(compiled.model):
        if definition.instanceCount > 0 or definition.name in names:
            keep.add(manager.getFullPath(definition.location.buffer))
            names.add(definition.name)
    return loaded, _module_only_files(compiled.model) - keep, names


def _unused_incdirs(compiled: CompiledInputs) -> tuple[Path, ...]:
    if not compiled.sources.incdirs:
        return ()
    # Omission checks may need their own headers to identify a missing model.
    omitted = compiled.omitted
    roots = omitted.roots.copy()
    for tree in compiled.model.getSyntaxTrees():
        roots.update(include_roots(tree, compiled.driver.sourceManager, omitted))
    protected = compiled.sources._protected_inputs.intersection(compiled.sources.incdirs)
    if compiled.sources._has_blackbox_inputs and not compiled.sources._top_scopes:
        # A standalone list has no component boundaries for hidden include lookups.
        protected = frozenset(compiled.sources.incdirs)
    roots.update(protected)
    if trace := decisions.get():
        trace.record_incdirs(omitted.directories, roots, omitted.roots)
        reason = (
            "model_component" if compiled.sources._has_blackbox_inputs else "encrypted_component"
        )
        trace.incdir_usage.update(dict.fromkeys(map(str, protected), reason))
    if None in roots:
        log.debug("Keeping all include directories because a header origin is uncertain")
        return ()
    return tuple(path for path, directory in omitted.directories.items() if directory not in roots)


def _unused_inputs(
    sources: SourceList, compiled: CompiledInputs
) -> tuple[SingleUnitReport, set[Path], SourceList]:
    if sources._has_encrypted_inputs and not sources._protected_inputs:
        # A standalone SourceList has no component boundaries.
        return SingleUnitReport(unused_skipped_reason="encrypted_inputs"), set(), sources
    loaded, candidates, names = _unused_paths(compiled)
    trimmed = _trim_models(sources, compiled, names)
    candidates.difference_update(sources._protected_inputs)
    files = {path: path.resolve() for path in sources._analysis_files}
    libraries = {path: path.resolve() for path in sources._analysis_vlibs}
    # Slang may label a file found via -y as a design input. Only paths that
    # were not passed directly (as sources or -v) prove a search directory was used.
    searched = loaded - candidates - set(files.values()) - set(libraries.values())
    # Command-line defines create synthetic buffers without filesystem paths.
    used_dirs = {path.parent for path in searched if path.is_absolute()}
    # Slang resolves symlinks. An external target can hide the directory
    # that supplied a cell, so keep the search path intact in that case.
    known_dirs = used_dirs.issubset(libraries.values())
    report = SingleUnitReport(
        unused_incdirs=_unused_incdirs(compiled),
        unused_files=tuple(path for path, resolved in files.items() if resolved in candidates),
        unused_vlibs=tuple(
            path
            for path, resolved in libraries.items()
            if path not in sources._protected_inputs
            and (
                resolved in candidates
                or (known_dirs and resolved.is_dir() and resolved not in used_dirs)
            )
        ),
    )
    if log.isEnabledFor(logging.DEBUG):
        with section(log, "Library lookup: origins known=%s", known_dirs):
            debug.listing("Used directories", sorted(used_dirs))
            debug.listing("Unused file candidates", report.unused_files)
            debug.listing("Unused vlib candidates", report.unused_vlibs)
            debug.listing("Unused include directory candidates", report.unused_incdirs)
    return report, candidates, trimmed
