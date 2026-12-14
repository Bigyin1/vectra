"""Read and resolve the File Sets that make up an RTL target."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Set
from contextlib import suppress
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import cached_property
from glob import escape
from itertools import chain
from os import environ, scandir
from os.path import abspath
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from pathspec import PathSpec, Pattern
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Self

from ...api._rtl_configuration import BuildContext, RtlTarget
from ...api.errors import InvalidPackage
from ..log_sections import source_location
from ..yaml import UniqueKeyLoader
from .gitignore import ignored_paths

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TargetName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"

HDL_SUFFIXES = {".sv", ".v"}
HEADER_SUFFIXES = {".svh", ".vh"}
INCLUDE_SUFFIXES = (*HEADER_SUFFIXES, ".h")
_ENVIRONMENT_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_DEPENDENCY_MODES = {
    **{target.value: target.value for target in RtlTarget},
    RtlTarget.SIM.value: RtlTarget.VERIF.value,
}


class FileSelection(BaseModel):
    """Files and search paths contributed by a File Set or a matched selector."""

    model_config = ConfigDict(extra="forbid", strict=True)

    add: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)


class SelectorCases(BaseModel):
    """Map resolved parameter values to File Set changes."""

    model_config = ConfigDict(extra="forbid", strict=True)

    cases: dict[Name, FileSelection] = Field(min_length=1)


class ConanOptionSelector(SelectorCases):
    """Select a case using the current package's Conan option."""

    conan_option: Name


class ContextSelector(SelectorCases):
    """Select a case using the flow's build context.

    The default case applies when the flow omits this option.
    """

    context: Name


Selector = ConanOptionSelector | ContextSelector


def _selector_key(selector: Selector) -> tuple[str, str]:
    if isinstance(selector, ConanOptionSelector):
        return "Conan option", selector.conan_option
    return "build context", selector.context


class FileSet(FileSelection):
    """A named group of source files with optional configuration alternatives."""

    encrypted: bool = Field(
        default=False, description="Pass these sources and Verilog libraries only to the EDA tool."
    )
    blackbox: bool = Field(
        default=False, description="Skip leaf models in PySlang and keep them for the EDA tool."
    )
    modules: list[TopName] = Field(
        default_factory=list,
        description="Case-sensitive module names or globs for encrypted or blackbox models.",
    )
    select: list[Selector] = Field(default_factory=list)
    discover_tops: bool | None = Field(
        default=None,
        description="Discover testbench tops by filename. Enabled by default for testbench.",
    )

    @property
    def skip_pyslang(self) -> bool:
        return self.encrypted or self.blackbox

    def all_selections(self) -> Iterable[FileSelection]:
        """Include inactive cases when binding paths and protecting vendor models."""
        yield self
        for selector in self.select:
            yield from selector.cases.values()

    @model_validator(mode="after")
    def _check_select(self) -> Self:
        if self.encrypted and self.blackbox:
            raise ValueError("Choose either encrypted: true or blackbox: true for a File Set")
        if self.modules and not self.skip_pyslang:
            raise ValueError("modules requires encrypted: true or blackbox: true")
        seen: set[tuple[str, str]] = set()
        for selector in self.select:
            kind, field = _selector_key(selector)
            if (kind, field) in seen:
                raise ValueError(
                    f"Duplicate select group for {kind} {field!r}. "
                    "Put all its cases in one select group in this File Set."
                )
            seen.add((kind, field))
        return self

    def selected(
        self,
        options: Mapping[str, str],
        context: BuildContext,
        description: str,
        *,
        required: bool = True,
    ) -> tuple[FileSelection, ...]:
        matching = []
        for selector in self.select:
            kind, field = _selector_key(selector)
            if isinstance(selector, ConanOptionSelector):
                value = options.get(field)
            else:
                default = "default" if "default" in selector.cases else None
                value = context.get(field, default)
            if not required and (value is None or value not in selector.cases):
                continue
            if value is None:
                raise InvalidPackage(f"{description}: {kind} {field!r} is missing")
            if value not in selector.cases:
                raise InvalidPackage(f"{description}: {kind} {field!r} has no case for {value!r}")
            logging.getLogger(__name__).debug(
                "Selected case for %s: %s %s=%r", description, kind, field, value
            )
            matching.append(selector.cases[value])
        return tuple(matching)


class Target(BaseModel):
    """File Sets, tool arguments, and RTL dependency target requests."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] | None = None
    dependency_targets: dict[Name, TargetName] = Field(default_factory=dict)


@dataclass(frozen=True)
class SelectedTarget:
    """The selected target and its defaults for files and dependencies."""

    name: str
    definition: Target
    dependency_default: str

    @property
    def filesets(self) -> tuple[str, ...]:
        return tuple(self.definition.filesets)


class SourcesManifest(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    testbench_patterns: list[TopName] = Field(
        default=["tb", "tb_*", "*_tb"],
        description="Case-insensitive globs for testbench filenames without extensions.",
    )
    filesets: dict[Name, FileSet] = Field(default_factory=dict)
    targets: dict[TargetName, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        for name, target in self.targets.items():
            missing = set(target.filesets) - self.filesets.keys()
            if missing:
                raise ValueError(f"Unknown File Sets for {name}: {', '.join(sorted(missing))}")
        return self

    @classmethod
    def load(cls, root: Path, *, manifest_path: Path | None = None) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls()
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            with path.open(encoding="utf-8") as stream:
                data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
            return cls.model_validate({} if data is None else data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(
                f"Invalid source manifest {source_location(path)}: {error}"
            ) from error

    @property
    def target_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*map(str, RtlTarget), *self.targets)))

    def _model_entries(self) -> Iterable[str]:
        for definition in self.filesets.values():
            for item in definition.all_selections():
                yield from chain(item.add, item.vlibs, item.exclude)

    def source_paths(self, root: Path, variables: Mapping[str, str]) -> SourcePaths:
        """Bind referenced environment values before any deferred model lookup."""
        values = dict(variables)
        for entry in self._model_entries():
            for name in _ENVIRONMENT_NAME.findall(entry):
                values.setdefault(name, environ.get(name, ""))
        return SourcePaths(root, values)

    def skipped_omission_roots(
        self, paths: SourcePaths, selected: tuple[str, ...]
    ) -> Iterable[Path]:
        """Protect skipped models during lookup, even outside the final tool inputs."""
        for name, definition in self.filesets.items():
            if not definition.skip_pyslang:
                continue
            if name in selected and not definition.exclude and not definition.select:
                # The selected inputs already protect these paths.
                continue
            for item in definition.all_selections():
                entries = chain(item.add, item.vlibs)
                yield from (
                    paths.canonical(match.path) for match in _available_matches(paths, entries)
                )

    def resolve_tops(
        self, target: SelectedTarget, files_for: Callable[[str], Iterable[Path]]
    ) -> tuple[str, ...]:
        """Use declared tops, including an explicit empty list, before inspecting files."""
        if target.definition.tops is not None:
            return tuple(dict.fromkeys(target.definition.tops))
        globs = tuple(pattern.casefold() for pattern in self.testbench_patterns)
        tops: list[str] = []
        for name in target.filesets:
            definition = self.filesets[name]
            enabled = definition.discover_tops
            if enabled is None:
                enabled = name == "testbench"
            if not enabled or definition.skip_pyslang:
                continue
            tops.extend(
                path.stem
                for path in files_for(name)
                if path.suffix.lower() in HDL_SUFFIXES
                and any(fnmatchcase(path.stem.casefold(), pattern) for pattern in globs)
            )
        return tuple(dict.fromkeys(tops))

    def select(self, target: str | None = None) -> SelectedTarget:
        """Use a whole target definition and keep the requested dependency mode."""
        name = RtlTarget.DEFAULT.value if target is None else str(target)
        mode = _DEPENDENCY_MODES.get(name)
        if definition := self.targets.get(name):
            return SelectedTarget(name, definition, mode or RtlTarget.DEFAULT.value)
        if mode is not None:
            default = self.targets.get(RtlTarget.DEFAULT, Target())
            return SelectedTarget(RtlTarget.DEFAULT.value, default, mode)
        choices = ", ".join(self.target_names)
        raise InvalidPackage(f"Unknown RTL target {name!r}. Choose one of {choices}")


@dataclass(frozen=True)
class FileInputs:
    """Expanded paths contributed by one File Set."""

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    vlibs: tuple[Path, ...]
    add: tuple[str, ...]
    excluded_files: tuple[Path, ...] = ()
    encrypted: bool = False
    blackbox: bool = False
    modules: tuple[str, ...] = ()


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    name: str = "rtl",
) -> FileInputs:
    """Expand declared additions and apply exclusions in declaration order."""
    selected = (definition, *cases)
    add = tuple(entry for item in selected for entry in item.add)
    excluded = paths.exclusions(selected)
    omitted: dict[Path, None] | None = None if definition.skip_pyslang else {}
    candidates = _source_candidates(
        paths, paths.matches(add, name=name), prune=excluded if definition.skip_pyslang else None
    )
    files = tuple(dict.fromkeys(_filtered(paths, candidates, excluded, omitted)))
    incdirs = _include_dirs(paths, (path for item in selected for path in item.incdirs or ()))
    entries = paths.matches(entry for item in selected for entry in item.vlibs)
    libraries = tuple(dict.fromkeys(_filtered(paths, entries, excluded, omitted)))
    if any(not (path.is_dir() or path.is_file()) for path in libraries):
        raise InvalidPackage(f"Verilog libraries must be files or directories in {paths.root}")
    return FileInputs(
        files,
        incdirs,
        libraries,
        add,
        tuple(omitted or ()),
        encrypted=definition.encrypted,
        blackbox=definition.blackbox,
        modules=tuple(definition.modules) if files or libraries else (),
    )


def unselected_inputs(
    paths: SourcePaths, definition: FileSet, cases: tuple[FileSelection, ...]
) -> tuple[Path, ...]:
    """Collect declarations that may explain intentionally missing modules."""
    if definition.skip_pyslang:
        return ()
    selected = (definition, *cases)
    excluded = paths.exclusions(selected, optional=True)
    entries = (entry for item in selected for entry in (*item.add, *item.vlibs))
    candidates = _source_candidates(paths, _available_matches(paths, entries), prune=excluded)
    return tuple(_filtered(paths, candidates, excluded, None, optional=True))


def _available_matches(paths: SourcePaths, entries: Iterable[str]) -> Iterable[_PathMatch]:
    for entry in entries:
        with suppress(InvalidPackage):
            yield from paths.matches((entry,), optional=True)


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(dict.fromkeys(paths.resolve(entries, glob_filter=Path.is_dir)))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories


def _unique_paths(entries: Iterable[_PathMatch]) -> Iterable[_PathMatch]:
    # Relative additions must still be checked for escapes after an absolute one.
    seen: set[tuple[Path, bool]] = set()
    for match in entries:
        key = (match.path, match.relative)
        if key not in seen:
            seen.add(key)
            yield match


def _filtered(
    paths: SourcePaths,
    entries: Iterable[_PathMatch],
    excluded: PathSpec[Pattern] | None,
    omitted: dict[Path, None] | None,
    *,
    optional: bool = False,
) -> Iterable[Path]:
    """Filter candidates once, keeping explicit omissions for module diagnostics."""
    for match in _unique_paths(entries):
        path = match.path
        resolved = paths.canonical(path)
        if ".git" in path.parts or ".git" in resolved.parts:
            continue
        outside = match.relative and not resolved.is_relative_to(paths.root)
        if (outside and optional) or _excluded(excluded, path, resolved):
            if omitted is not None and not outside and resolved.is_file():
                omitted[resolved] = None
            continue
        if outside:
            raise InvalidPackage(f"Source path escapes the source tree {paths.root}: {path}")
        yield resolved


def _excluded(spec: PathSpec[Pattern] | None, path: Path, resolved: Path) -> bool:
    if spec is None:
        return False
    lexical = Path(abspath(path)) if ".." in path.parts else path
    for candidate in (lexical,) if lexical == resolved else (lexical, resolved):
        if spec.match_file(candidate):
            return True
        # A trailing /** also matches the directory itself, including a -y entry.
        if spec.match_file(f"{candidate}/") and resolved.is_dir():
            return True
    return False


def _source_candidates(
    paths: SourcePaths, additions: Iterable[_PathMatch], *, prune: PathSpec[Pattern] | None
) -> Iterable[_PathMatch]:
    for addition in additions:
        path = addition.path
        if path.is_dir():
            files = sorted(paths.hdl_files(path, prune))
            yield from (
                _PathMatch(file, explicit=False, relative=addition.relative) for file in files
            )
        elif (addition.explicit or _kept(path, paths.ignored)) and _hdl_file(path):
            yield addition


def _hdl_file(path: Path) -> bool:
    return (
        path.suffix.lower() in HDL_SUFFIXES or path.suffix in HEADER_SUFFIXES
    ) and path.is_file()


@dataclass(frozen=True)
class _Directory:
    children: tuple[Path, ...]
    files: frozenset[str]


def _scan(directory: Path) -> _Directory:
    """Use directory entry metadata without a separate stat for each header."""
    children = []
    files = set()
    try:
        entries = scandir(directory)
    except OSError as error:
        logging.getLogger(__name__).debug("Skipping unavailable directory %s: %s", directory, error)
        return _Directory((), frozenset())
    with entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                children.append(directory / entry.name)
            elif entry.is_file():
                files.add(entry.name)
    return _Directory(tuple(children), frozenset(files))


def _kept(path: Path, excluded: Set[Path]) -> bool:
    if ".git" in path.parts:
        return False
    lexical = Path(abspath(path)) if ".." in path.parts else path
    return lexical not in excluded and excluded.isdisjoint(lexical.parents)


@dataclass(frozen=True)
class _PathMatch:
    path: Path
    explicit: bool
    relative: bool


@dataclass(frozen=True)
class SourcePaths:
    """Resolve paths for one component from its manifest and variable bindings."""

    root: Path
    variables: Mapping[str, str]
    # Only this resolution owns the cache. Each walk applies its own exclusions.
    _directories: dict[Path, _Directory] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _globs: dict[Path, list[Path]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _resolved: dict[Path, Path] = field(default_factory=dict, init=False, repr=False, compare=False)

    def canonical(self, path: Path) -> Path:
        """Share symlink resolution across overlapping additions in this component."""
        if path not in self._resolved:
            self._resolved[path] = path.resolve()
        return self._resolved[path]

    @cached_property
    def ignored(self) -> frozenset[Path]:
        return ignored_paths(self.root)

    def _walk(
        self, root: Path, prune: PathSpec[Pattern] | None = None
    ) -> Iterable[tuple[Path, frozenset[str]]]:
        pending = [root]
        while pending:
            parent = pending.pop()
            if not _kept(parent, self.ignored) or (prune and prune.match_file(f"{parent}/")):
                continue
            if parent not in self._directories:
                self._directories[parent] = _scan(parent)
            directory = self._directories[parent]
            pending.extend(directory.children)
            yield parent, directory.files

    def hdl_files(self, root: Path, prune: PathSpec[Pattern] | None) -> Iterable[Path]:
        for parent, files in self._walk(root, prune):
            for name in files:
                if Path(name).suffix.lower() in HDL_SUFFIXES and parent / name not in self.ignored:
                    yield parent / name

    def header_directories(self) -> list[Path]:
        """Find directories with at least one visible header."""
        return sorted(
            parent
            for parent, files in self._walk(self.root)
            if any(
                name.endswith(INCLUDE_SUFFIXES) and parent / name not in self.ignored
                for name in files
            )
        )

    def exclusions(
        self, selected: Iterable[FileSelection], *, optional: bool = False
    ) -> PathSpec[Pattern] | None:
        """Anchor globs at the manifest without expanding them on disk."""
        patterns = []
        root = Path(escape(str(self.root)))
        for entry in chain.from_iterable(item.exclude for item in selected):
            try:
                value = self._expand_variables(entry)
            except InvalidPackage:
                if optional:
                    continue
                raise
            patterns.append(abspath(root / value))
        if not patterns:
            return None
        try:
            return PathSpec.from_lines("gitignore", patterns)
        except (ValueError, re.error) as error:
            raise InvalidPackage(
                f"Invalid exclude in {self.root / SOURCES_MANIFEST}: {error}"
            ) from error

    def resolve(
        self,
        entries: Iterable[str],
        *,
        optional: bool = False,
        glob_filter: Callable[[Path], bool] | None = None,
    ) -> Iterable[Path]:
        for match in self.matches(entries, optional=optional):
            if match.explicit or glob_filter is None or glob_filter(match.path):
                yield _resolve(match.path, self.root if match.relative else None)

    def matches(
        self, entries: Iterable[str], *, optional: bool = False, name: str | None = None
    ) -> Iterable[_PathMatch]:
        """Expand entries lexically so exclusions can be applied before symlink checks."""
        root = self.root
        for template in entries:
            entry = self._expand_variables(template)
            path = Path(entry)
            relative = not path.is_absolute()
            candidate = root / path
            if candidate.exists():
                yield _PathMatch(candidate, explicit=True, relative=relative)
            elif escape(entry) != entry:
                yield from self._glob(path, name, relative=relative)
            elif not optional:
                raise InvalidPackage(
                    f"Missing source path in {root / SOURCES_MANIFEST}: {candidate}"
                )

    def _glob(self, path: Path, name: str | None, *, relative: bool) -> Iterable[_PathMatch]:
        base = self.root if relative else Path(path.anchor)
        pattern = path if relative else path.relative_to(base)
        if path not in self._globs:
            self._globs[path] = sorted(base.glob(str(pattern)))
        matches = self._globs[path]
        if not matches and name is not None:
            raise InvalidPackage(
                f"No paths match add glob {str(path)!r} in File Set {name!r} "
                f"of {self.root / SOURCES_MANIFEST}"
            )
        for match in matches:
            yield _PathMatch(match, explicit=False, relative=relative)

    def _expand_variables(self, path: str) -> str:
        def lookup(match: re.Match[str]) -> str:
            name = match[1]
            value = self.variables.get(name, environ.get(name))
            if not value:
                raise InvalidPackage(
                    f"Set environment variable {name} to resolve {path!r} "
                    f"in {self.root / SOURCES_MANIFEST}"
                )
            return value

        return _ENVIRONMENT_NAME.sub(lookup, path)


def _resolve(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise InvalidPackage(f"Source path escapes the source tree {root}: {path}")
    return resolved
