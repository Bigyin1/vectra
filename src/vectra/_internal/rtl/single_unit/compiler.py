"""Compile SystemVerilog inputs and collect PySlang diagnostics."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from shlex import join
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import item_limit, section, source_location
from ..run_report import decisions
from . import debug
from .diagnostics import Ownership, compiler_issue
from .parse_limit import check_parse_limit

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from pyslang import Bag, BufferID, Diagnostic, SourceBuffer, SourceLocation, SourceManager
    from pyslang.ast import Compilation, DefinitionSymbol, PackageSymbol
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxNode, SyntaxTree

    from ....api.rtl import SourceList, _OmittedFileset


log = logging.getLogger("vectra.api.single_unit")


def _error_records(
    compiled: CompiledInputs,
) -> tuple[Counter[str], dict[str, Diagnostic]]:
    # Cached input names can be absolute while fresh ones are cwd-relative.
    pairs = format_diagnostics(compiled.driver, compiled.raw_errors, absolute_paths=True)
    return Counter(text for _, text in pairs), {text: item for item, text in pairs}


def _difference(
    compiled: CompiledInputs, items: dict[str, Diagnostic], counts: Counter[str]
) -> dict[str, object]:
    records = []
    for text, count in counts.most_common(item_limit()):
        item = compiler_issue(compiled, items[text], "design_errors")
        records.append({"count": count, **item.record()})
    return {"total": counts.total(), "examples": records}


def error_change(original: CompiledInputs, trial: CompiledInputs) -> str | None:
    """Compare unfiltered messages with multiplicity. Bound only the diagnostic preview."""
    before, old = _error_records(original)
    after, new = _error_records(trial)
    if before == after:
        return None
    added = _difference(trial, new, after - before)
    removed = _difference(original, old, before - after)
    if trace := decisions.get():
        trace.error_diffs.append(
            {"attempt": len(trace.attempts) + 1, "added": added, "removed": removed}
        )
    log.debug("Narrowing changed PySlang errors: added=%s removed=%s", added, removed)
    return f"changed PySlang errors (+{added['total']}, -{removed['total']})"


def _configure_driver(arguments: list[str]) -> Driver:
    try:
        from pyslang import VersionInfo
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage(
            "RTL validation requires PySlang. Check your Vectra installation. "
            f"PySlang import failed: {error}"
        ) from error

    log.debug("Running PySlang %s with a fresh driver", VersionInfo.getVersionString())
    options = CommandLineOptions()
    options.expandEnvVars = False
    options.ignoreProgramName = True
    driver = Driver()
    driver.addStandardArgs()
    if not driver.parseCommandLine(join(arguments), options) or not driver.processOptions():
        raise InvalidPackage("PySlang could not configure RTL compilation")

    return driver


def _load_inputs(driver: Driver) -> None:
    manager = driver.sourceManager
    includes: dict[BufferID, bool] = {}
    trace = log.isEnabledFor(logging.DEBUG)

    def entered(buffer: BufferID, returning: bool, skipped: bool) -> None:
        if not returning and manager.getIncludedFrom(buffer):
            includes[buffer] = not skipped

    if not driver.parseAllSources(entered if trace else None):
        details = "\n".join(driver.sourceLoader.errors)
        raise InvalidPackage(f"PySlang could not load RTL sources:\n{details}")
    if trace:
        debug.includes(manager, includes)


def _arguments(sources: SourceList, resolved_files: tuple[Path, ...]) -> list[str]:
    arguments = ["--single-unit"] if sources.single_unit else []
    if not sources.pyslang_warnings:
        arguments.append("-Wnone")
    if sources.timescale is not None:
        arguments.extend(("--timescale", sources.timescale))
    arguments.extend(_include_arguments(sources))
    for top in sources.tops:
        arguments.extend(("--top", top))
    for define in sources.defines:
        arguments.extend(("-D", define))
    for library in sources._analysis_vlibs:
        arguments.extend(("-y" if library.is_dir() else "-v", _driver_path(library.resolve())))
    arguments.extend(_driver_path(path) for path in resolved_files)
    return arguments


def _include_arguments(sources: SourceList) -> Iterator[str]:
    if sources.tool_cwd is not None:
        yield from ("--disable-local-includes", "-I", str(sources.tool_cwd))
    for directory in sources._resolved_incdirs.values():
        yield from ("-I", str(directory))


def _driver_path(path: Path) -> str:
    absolute = str(path)
    if "*" in absolute or "?" in absolute:
        # Slang treats literal wildcard characters in its file arguments as glob patterns.
        raise InvalidPackage(f"PySlang cannot pass this path literally: {absolute}")
    return absolute


def compilation_errors(compiled: CompiledInputs) -> list[Diagnostic]:
    sources = compiled.sources
    errors = compiled.raw_errors
    missing = compiled.missing
    if missing:
        blackboxes = compiled.blackboxed
        omitted = compiled.omitted.modules
        allowed = blackboxes | omitted.keys()
        errors = [item for item in errors if _unknown_module(item) not in allowed]
        if trace := decisions.get():
            trace.suppressed.update(dict.fromkeys(sorted(blackboxes), "blackbox"))
            trace.suppressed.update(
                {name: f"{item.component}/{item.name}" for name, item in sorted(omitted.items())}
            )
        if log.isEnabledFor(logging.DEBUG):
            debug.unknown_modules(missing, blackboxes, omitted, sources.target)
    log.debug("Single-unit errors after omission filtering: %d", len(errors))
    return errors


def error_files(compiled: CompiledInputs) -> set[Path]:
    """Protect inputs that explain existing errors, including both sides of duplicates."""
    from pyslang import Diags

    model = compiled.model
    manager = model.sourceManager
    errors = compiled.raw_errors
    paths = {manager.getFullPath(item.location.buffer) for item in errors if item.location}
    duplicates = {str(item.args[0]) for item in errors if item.code == Diags.DuplicateDefinition}
    if duplicates:
        paths.update(
            manager.getFullPath(symbol.location.buffer)
            for symbol in model.getDefinitions()
            if symbol.name in duplicates
        )
    return paths


def format_diagnostics(
    driver: Driver,
    errors: list[Diagnostic],
    *,
    hints: dict[SourceLocation, str] | None = None,
    absolute_paths: bool = False,
) -> list[tuple[Diagnostic, str]]:
    from pyslang import DiagnosticEngine, DiagnosticSeverity, Diags, TextDiagnosticClient

    if not errors:
        return []
    engine = DiagnosticEngine(driver.sourceManager)
    engine.setErrorLimit(0)
    engine.setSeverity(Diags.DuplicateDefinition, DiagnosticSeverity.Error)
    client = TextDiagnosticClient()
    client.showAbsPaths(absolute_paths)
    engine.addClient(client)
    messages = []
    for item in errors:
        engine.issue(item)
        if message := client.getString().rstrip():
            if hints and item.location in hints:
                message += "\n" + hints[item.location]
            messages.append((item, message))
        client.clear()
    return messages


def _unknown_module(item: Diagnostic) -> str | None:
    from pyslang import Diags

    return str(item.args[0]) if item.code == Diags.UnknownModule and item.args else None


@dataclass
class _OmittedInputs:
    directories: dict[Path, Path]
    cwd: Path | None
    index: Mapping[Path, frozenset[str] | None]
    modules: dict[str, _OmittedFileset] = field(default_factory=dict)
    roots: set[Path | None] = field(default_factory=set)

    def source_manager(self) -> SourceManager:
        """Use the same header lookup order when parsing omitted models."""
        from pyslang import SourceManager

        manager = SourceManager()
        if self.cwd is not None:
            manager.setDisableLocalIncludes(True)
            manager.addUserDirectories(str(self.cwd))
        for directory in self.directories.values():
            manager.addUserDirectories(str(directory))
        return manager

    @cached_property
    def search_path(self) -> set[Path]:
        roots = set(self.directories.values())
        if self.cwd is not None:
            roots.add(self.cwd)
        return roots


def include_root(manager: SourceManager, buffer: BufferID, name: Path) -> Path | None:
    path: Path = manager.getFullPath(buffer)
    # Symlinks and parent traversals can hide the actual lookup directory.
    size = len(name.parts)
    return path.parents[size - 1] if path.parts[-size:] == name.parts else None


def include_roots(
    tree: SyntaxTree, manager: SourceManager, lookup: _OmittedInputs
) -> Iterator[Path | None]:
    """Recover search roots from expanded include names, including nested headers."""
    lookups: set[Path] = set()
    for include in tree.getIncludeDirectives():
        name = Path(include.path)
        if name.is_absolute():
            continue
        buffer = include.buffer.id
        if not buffer:
            # A guard may skip the header body after a successful lookup.
            lookups.add(name)
            continue
        root = include_root(manager, buffer, name)
        origin = manager.getFileLoc(manager.getIncludedFrom(buffer))
        if (
            not manager.getDisableLocalIncludes()
            and root == manager.getFullPath(origin.buffer).parent
        ):
            # Other tools may search only the declared paths, even for local headers.
            lookups.add(name)
        else:
            yield root if root in lookup.search_path else None

    if lookups:
        yield from _matching_directories(lookup, lookups)


def _matching_directories(lookup: _OmittedInputs, names: set[Path]) -> Iterator[Path | None]:
    # The scan already saw bare filenames. Nested includes and paths outside
    # discovered directories still need the filesystem's lookup semantics.
    # Keep case aliases conservatively on case-insensitive mounts.
    bare = {name.name.casefold() for name in names if len(name.parts) == 1}
    nested = [name for name in names if len(name.parts) > 1]
    try:
        for directory in lookup.search_path:
            index = lookup.index.get(directory)
            if index is not None and not index.isdisjoint(bare):
                yield directory
                continue
            candidates = names if index is None else nested
            if any((directory / name).is_file() for name in candidates):
                yield directory
    except OSError as error:
        log.debug("Include lookup failed: %s", error)
        yield None


def _omitted_inputs(driver: Driver, sources: SourceList, missing: set[str]) -> _OmittedInputs:
    result = _OmittedInputs(sources._resolved_incdirs, sources.tool_cwd, sources._incdir_index)
    if not missing or not sources._omitted_filesets:
        return result

    manager = result.source_manager()
    options = driver.createOptionBag()
    _find_omissions(sources, missing, manager, options, result=result)
    # Explicit exclusions always take precedence, even over another definition.
    if result.modules:
        excluded = (p for p in sources.excluded_files if sources._can_inspect_omission(p))
        for name in _declared_modules(excluded, manager, options, result):
            result.modules.pop(name, None)
            if not result.modules:
                break
    return result


def _find_omissions(
    sources: SourceList,
    missing: set[str],
    manager: SourceManager,
    options: Bag,
    *,
    result: _OmittedInputs,
) -> None:
    libraries = set(sources.vlibs)
    seen = {*sources.files, *libraries, *sources.excluded_files}
    for fileset in sources._omitted_filesets:
        pending = set(fileset.files) - seen
        candidates = (
            path
            for path in sorted(pending)
            if path.parent not in libraries and sources._can_inspect_omission(path)
        )
        for name in _declared_modules(candidates, manager, options, result):
            if name in missing:
                result.modules.setdefault(name, fileset)
            if len(result.modules) == len(missing):
                return
        seen.update(pending)


def _declared_modules(
    paths: Iterable[Path], manager: SourceManager, options: Bag, result: _OmittedInputs
) -> Iterator[str]:
    from pyslang.syntax import ModuleDeclarationSyntax, SyntaxKind, SyntaxTree

    for path in paths:
        if path.suffix.casefold() not in {".v", ".sv", ".vh", ".svh"} or not path.is_file():
            continue
        tree = SyntaxTree.fromFile(str(path), manager, options)
        result.roots.update(include_roots(tree, manager, result))
        for node in syntax_members(tree):
            if (
                isinstance(node, ModuleDeclarationSyntax)
                and node.kind == SyntaxKind.ModuleDeclaration
            ):
                yield node.header.name.valueText


def module_definitions(model: Compilation) -> Iterator[DefinitionSymbol]:
    """Slang also returns UDPs, which have no instance count or module settings."""
    from pyslang.ast import DefinitionSymbol

    for symbol in model.getDefinitions():
        if isinstance(symbol, DefinitionSymbol):
            yield symbol


def user_packages(model: Compilation) -> dict[str, PackageSymbol]:
    """Index the design's packages once, excluding Slang's built-in std package."""
    standard = model.getStdPackage()
    return {package.name: package for package in model.getPackages() if package is not standard}


def syntax_members(tree: SyntaxTree) -> tuple[SyntaxNode, ...]:
    from pyslang.syntax import CompilationUnitSyntax

    root = tree.root
    return tuple(root.members) if isinstance(root, CompilationUnitSyntax) else (root,)


def _macro_trace(manager: SourceManager, location: SourceLocation) -> tuple[str, ...]:
    """Follow nested calls back to the argument or invocation written by the engineer."""
    frames = []
    while manager.isMacroLoc(location):
        name = manager.getMacroName(location)
        body = manager.getExpansionLoc(location) if manager.isMacroArgLoc(location) else location
        origin = manager.getFullyOriginalLoc(body)
        path = manager.getFullPath(origin.buffer)
        if name:
            frame = f"`{name}"
            if path.is_absolute():
                frame += f" at {source_location(path, manager.getLineNumber(origin))}"
            frames.append(frame)
        location = manager.getMacroCallerLoc(location)
    return tuple(reversed(frames))


@dataclass(frozen=True)
class InputLocation:
    """A source location and the primary input responsible for it."""

    owner: Path
    path: Path
    line: int
    expansion: tuple[str, ...] = ()

    def describe(self) -> str:
        position = source_location(self.path, self.line)
        if self.expansion:
            return f"{position} (expanded through {' -> '.join(self.expansion)})"
        return position

    def move_before(self, used: InputLocation, what: str) -> str:
        """Suggest a local edit or an ordering change to the primary inputs."""
        if self.owner == used.owner:
            return (
                f"Move the {what} or its include before the use in {source_location(used.owner)}."
            )
        return (
            f"In sources.yaml, place {source_location(self.owner)} "
            f"before {source_location(used.owner)} using an earlier File Set."
        )


@dataclass(frozen=True)
class CompiledInputs:
    driver: Driver
    model: Compilation
    owners: dict[Path, Path]
    buffers: list[BufferID]
    sources: SourceList

    @cached_property
    def ownership(self) -> Ownership:
        return Ownership(self.sources)

    @cached_property
    def resolved_files(self) -> dict[Path, Path]:
        """Retain the original paths even when multiple symlinks share an owner."""
        known = {path: real for real, path in self.owners.items()}
        return {path: known.get(path) or path.resolve() for path in self.sources._analysis_files}

    def top_declarations(self, requested: set[str]) -> dict[str, set[Path]]:
        """Index active module and program names by the input that introduced them."""
        from pyslang.syntax import ModuleDeclarationSyntax, SyntaxKind

        result: dict[str, set[Path]] = {}
        for tree in self.model.getSyntaxTrees():
            if tree.isLibraryUnit:
                continue
            for node in syntax_members(tree):
                if not isinstance(node, ModuleDeclarationSyntax) or node.kind not in (
                    SyntaxKind.ModuleDeclaration,
                    SyntaxKind.ProgramDeclaration,
                ):
                    continue
                token = node.header.name
                if token.valueText in requested and (location := self.location(token.location)):
                    result.setdefault(token.valueText, set()).add(location.owner)
        return result

    @cached_property
    def raw_errors(self) -> list[Diagnostic]:
        """Keep errors before filtering missing modules, including duplicate definitions."""
        from pyslang import DiagnosticEngine, DiagnosticSeverity, Diags

        items = self.model.getAllDiagnostics()
        if not items:
            return []
        # -Wnone affects the driver, but the raw collection still contains warnings.
        # Let Slang check warning-only batches in C++ before iterating them in Python.
        if not self.model.hasIssuedErrors:
            engine = DiagnosticEngine(self.driver.sourceManager)
            engine.setIgnoreAllWarnings(True)
            engine.setSeverity(Diags.DuplicateDefinition, DiagnosticSeverity.Error)
            engine.setErrorLimit(1)
            engine.issue(items)
            if not engine.numErrors:
                return []
        return [item for item in items if item.isError() or item.code == Diags.DuplicateDefinition]

    @cached_property
    def missing(self) -> set[str]:
        return {name for item in self.raw_errors if (name := _unknown_module(item)) is not None}

    @cached_property
    def blackboxed(self) -> set[str]:
        return self.sources._matched_blackboxes(self.missing)

    @cached_property
    def omitted(self) -> _OmittedInputs:
        return _omitted_inputs(self.driver, self.sources, self.missing - self.blackboxed)

    def location(self, location: SourceLocation) -> InputLocation | None:
        if not location:
            return None
        manager: SourceManager = self.driver.sourceManager
        original = manager.getFileLoc(location)
        path = manager.getFullPath(original.buffer)
        owner = original
        while included := manager.getIncludedFrom(owner.buffer):
            owner = manager.getFileLoc(included)
        owner_path = self.owners.get(
            path if owner == original else manager.getFullPath(owner.buffer)
        )
        if owner_path is None:
            return None
        return InputLocation(
            owner_path,
            path,
            manager.getLineNumber(original),
            expansion=_macro_trace(manager, location),
        )


def _resolve_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    """Resolve each ordinary file's parent only once per compilation."""
    directories = {parent: parent.resolve() for parent in {path.parent for path in files}}
    return tuple(
        path.resolve() if path.is_symlink() else directories[path.parent] / path.name
        for path in files
    )


def require_top(sources: SourceList) -> None:
    """Prevent Slang from selecting all uninstantiated modules as implicit roots."""
    if not sources.tops:
        raise InvalidPackage(
            f"RTL validation requires a top for target {sources.target!r}. "
            "Pass TOP to check-single-unit or set tops for this target in sources.yaml."
        )


def has_inputs(sources: SourceList) -> bool:
    """Allow empty library components, but require a design file for a selected top."""
    if sources._has_selected_tops and not sources._analysis_files:
        if sources.blackbox_files:
            raise InvalidPackage("PySlang requires a top outside blackbox File Sets")
        if sources.encrypted_files:
            raise InvalidPackage("PySlang requires an unencrypted RTL source for the selected top")
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. A top requires HDL sources in add. "
            "Use vlibs only for instance lookup."
        )
    return bool(sources._analysis_files)


def compile_sources(sources: SourceList, previous: CompiledInputs | None = None) -> CompiledInputs:
    """Compile a list or recheck the same inputs after a package move."""
    # A package move changes only the order of the design files.
    reuse = previous is not None and sources.single_unit
    with section(
        log,
        "Compile inputs: files=%d reuse buffers=%s vlibs=%d",
        len(sources._analysis_files),
        reuse,
        len(sources._analysis_vlibs),
    ):
        if reuse and previous is not None:
            compiled = _reparse(previous, sources)
        else:
            compiled = _compile_with_driver(sources)
        if log.isEnabledFor(logging.DEBUG):
            debug.diagnostics(compiled.driver, compiled.raw_errors)
    return compiled


def _compile_with_driver(
    sources: SourceList, previous: CompiledInputs | None = None
) -> CompiledInputs:
    if previous is None:
        files = _resolve_files(sources._analysis_files)
        owners = dict(zip(files, sources._analysis_files, strict=True))
    else:
        files = tuple(previous.resolved_files[path] for path in sources._analysis_files)
        owners = previous.owners
    driver = _configure_driver(_arguments(sources, files))
    manager = driver.sourceManager
    start = _seed_explicit_inputs(manager, previous) if previous is not None else 0
    _load_inputs(driver)
    check_parse_limit(driver.syntaxTrees, manager, sources)
    return CompiledInputs(
        driver, driver.createCompilation(), owners, manager.getAllBuffers()[start:], sources
    )


def _seed_explicit_inputs(manager: SourceManager, previous: CompiledInputs) -> int:
    """Slang skips cached -y candidates. Seed only ordinary inputs and explicit -v files."""
    from pyslang import BufferKind

    old = previous.driver.sourceManager
    seeded: set[Path] = set()
    for buffer in previous.buffers:
        kind = old.getBufferKind(buffer)
        if kind not in (BufferKind.DesignFile, BufferKind.LibraryFile):
            continue
        path = old.getFullPath(buffer)
        if path in seeded or (kind != BufferKind.LibraryFile and path not in previous.owners):
            continue
        try:
            text = old.getSourceText(buffer)
        except UnicodeDecodeError:
            # The Python text binding cannot transfer arbitrary bytes. Let Slang read them.
            continue
        # Slang uses the display path for `__FILE__, including inside macro expansions.
        # Plain inputs can use their canonical key without a filesystem lookup.
        manager.setDisableProximatePaths("`" not in text)
        manager.assignText(str(path), text)
        seeded.add(path)
    manager.setDisableProximatePaths(False)
    log.debug("Seeded %d explicit buffers before repeating library lookup", len(seeded))
    return len(manager.getAllBuffers())


def _cached_buffers(previous: CompiledInputs, files: tuple[Path, ...]) -> list[SourceBuffer]:
    resolved = previous.resolved_files
    manager = previous.driver.sourceManager
    # Paths already loaded are canonical cache keys. Only skip canonicalization
    # for these lookups, never for new headers or for relative includes.
    manager.setDisableProximatePaths(True)
    try:
        return [manager.readSource(str(resolved[path])) for path in files]
    except OSError as error:
        raise InvalidPackage(f"Cannot read single-unit source: {error}") from error
    finally:
        manager.setDisableProximatePaths(False)


def _library_buffers(previous: CompiledInputs) -> Iterator[BufferID]:
    """Retain include events rooted in the reused -v units only."""
    from pyslang import BufferKind

    manager = previous.driver.sourceManager
    for buffer in previous.buffers:
        root = buffer
        while site := manager.getIncludedFrom(root):
            root = manager.getFileLoc(site).buffer
        if manager.getBufferKind(root) == BufferKind.LibraryFile:
            yield buffer


def _reparse(previous: CompiledInputs, sources: SourceList) -> CompiledInputs:
    """Reuse Slang's file contents but give the new order fresh locations and macro state."""
    from pyslang.ast import Compilation
    from pyslang.syntax import SyntaxTree

    # Reordering can change which cells are referenced. A fresh loader must
    # resolve directory libraries and handle files shared by add and -v.
    libraries = [item for item in previous.model.getSyntaxTrees() if item.isLibraryUnit]
    if len(libraries) != len(sources._analysis_vlibs) or any(
        path.is_dir() for path in sources._analysis_vlibs
    ):
        return _compile_with_driver(sources, previous)

    driver = previous.driver
    manager = driver.sourceManager
    start = len(manager.getAllBuffers())
    inputs = _cached_buffers(previous, sources._analysis_files)
    options = driver.createOptionBag()
    tree = SyntaxTree.fromBuffers(inputs, manager, options)
    # Explicit -v files are separate units with independent preprocessor state.
    check_parse_limit((*libraries, tree), manager, sources)
    model = Compilation(options)
    for library in libraries:
        model.addSyntaxTree(library)
    model.addSyntaxTree(tree)
    buffers = list(_library_buffers(previous)) if libraries else []
    buffers.extend(manager.getAllBuffers()[start:])
    return CompiledInputs(driver, model, previous.owners, buffers, sources)
