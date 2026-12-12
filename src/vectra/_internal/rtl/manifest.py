"""Read and resolve the File Sets that make up an RTL target."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Set
from contextlib import suppress
from dataclasses import dataclass
from functools import cached_property
from glob import escape
from itertools import chain
from os import environ, walk
from os.path import abspath
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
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

    select: list[Selector] = Field(default_factory=list)
    discover_tops: bool | None = Field(
        default=None,
        description="Discover testbench tops by filename. Enabled by default for testbench.",
    )

    @model_validator(mode="after")
    def _check_select(self) -> Self:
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
    """File Sets, tool arguments, and target requests for direct RTL dependencies."""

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

    def discovers_tops(self, name: str) -> bool:
        definition = self.filesets.get(name)
        if definition is not None and definition.discover_tops is not None:
            return definition.discover_tops
        return name == "testbench"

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
class HeaderSearch:
    """Search inputs kept for experimental single-unit ordering."""

    paths: SourcePaths
    additions: tuple[_PathMatch, ...]
    excluded: frozenset[Path]

    def files(self, omitted: set[Path], omitted_dirs: set[Path]) -> Iterable[tuple[Path, Path]]:
        """Resolve each include directory once, preserving symlink lookup paths."""
        directories: dict[Path, Path] = {}
        for header in _header_files(self.paths, self.additions, self.excluded, omitted_dirs):
            directory, path = resolve_file(header, directories)
            if path not in omitted:
                yield directory, path


def resolve_file(path: Path, directories: dict[Path, Path]) -> tuple[Path, Path]:
    """Reuse the resolved parent while retaining the lookup directory of symlinks."""
    parent = path.parent
    if parent not in directories:
        directories[parent] = parent.resolve()
    directory = directories[parent]
    return directory, path.resolve() if path.is_symlink() else directory / path.name


@dataclass(frozen=True)
class FileInputs:
    """Expanded paths contributed by one File Set."""

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    vlibs: tuple[Path, ...]
    excluded_files: tuple[Path, ...] = ()
    explicit_files: tuple[Path, ...] = ()
    header_search: HeaderSearch | None = None


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    name: str = "rtl",
    single_unit: bool = False,
) -> FileInputs:
    """Expand declared additions and apply exclusions in declaration order."""
    selected = (definition, *cases)
    additions = tuple(paths.matches((entry for item in selected for entry in item.add), name=name))
    excluded = frozenset(
        Path(abspath(match.path))
        for match in paths.matches(
            (entry for item in selected for entry in item.exclude), optional=True
        )
    )
    files, explicit = _source_files(paths, additions, excluded, collect_explicit=single_unit)
    include_lists = [item.incdirs for item in selected if item.incdirs is not None]
    incdirs = _include_dirs(paths, (path for group in include_lists for path in group))
    library_entries = tuple(paths.matches(entry for item in selected for entry in item.vlibs))
    libraries = tuple(dict.fromkeys(_library_paths(paths, library_entries, excluded)))
    omitted: tuple[Path, ...] = ()
    if single_unit and excluded:
        omitted = tuple(dict.fromkeys(_excluded_files(paths, additions, library_entries, excluded)))
    return FileInputs(
        files,
        incdirs,
        libraries,
        omitted,
        explicit,
        header_search=(
            HeaderSearch(paths, additions, excluded)
            if single_unit and not include_lists and additions
            else None
        ),
    )


def unselected_inputs(
    paths: SourcePaths, definition: FileSet, cases: tuple[FileSelection, ...]
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Collect unavailable RTL and scopes to skip during fallback header discovery."""
    selected = (definition, *cases)
    excluded = frozenset(
        Path(abspath(match.path))
        for match in _available_matches(
            paths, (entry for item in selected for entry in item.exclude)
        )
    )
    additions = tuple(
        _available_matches(
            paths, (entry for item in selected for entry in (*item.add, *item.vlibs))
        )
    )
    directories = tuple(
        match.path for match in additions if match.path.is_dir() and _kept(match.path, excluded)
    )
    files = []
    for match in _source_candidates(paths, additions, excluded):
        path = match.path.resolve()
        if (not match.relative or path.is_relative_to(paths.root)) and _kept(path, excluded):
            files.append(path)
    return tuple(files), directories


def _available_matches(paths: SourcePaths, entries: Iterable[str]) -> Iterable[_PathMatch]:
    for entry in entries:
        with suppress(InvalidPackage):
            yield from paths.matches((entry,), optional=True)


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(dict.fromkeys(paths.resolve(entries, glob_filter=Path.is_dir)))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories


def _library_paths(
    paths: SourcePaths, entries: Iterable[_PathMatch], excluded: Set[Path]
) -> Iterable[Path]:
    for match in entries:
        if not _kept(match.path, excluded):
            continue
        path = _resolve(match.path, paths.root if match.relative else None)
        if not _kept(path, excluded):
            continue
        if not (path.is_dir() or path.is_file()):
            raise InvalidPackage(f"Verilog libraries must be files or directories in {paths.root}")
        yield path


def _header_files(
    paths: SourcePaths,
    additions: tuple[_PathMatch, ...],
    excluded: Set[Path],
    omitted_dirs: set[Path],
) -> Iterable[Path]:
    """Find headers in selected trees and alongside selected HDL files."""
    if not additions:
        return
    implicit_exclusions = excluded | paths.ignored
    explicit_headers = {
        addition.path
        for addition in additions
        if addition.explicit
        and addition.path.suffix in HEADER_SUFFIXES
        and _kept(addition.path, excluded)
    }
    scopes = tuple(_header_scopes(additions, excluded, implicit_exclusions).items())
    if (paths.root, True) not in scopes and any(
        directory.resolve().is_relative_to(paths.root) for directory, _ in scopes
    ):
        scopes += ((paths.root, True),)
    # Selected directories take precedence when two targets share an RTL tree.
    scanned = omitted_dirs - {path for path, recursive in scopes if recursive}
    for directory, recursive in scopes:
        candidates = (
            _walk_files(directory, implicit_exclusions | scanned)
            if recursive
            else directory.iterdir()
        )
        if recursive:
            scanned.add(directory)
        yield from sorted(
            path
            for path in candidates
            if path.suffix in HEADER_SUFFIXES
            and (_kept(path, implicit_exclusions) or path in explicit_headers)
            and path.is_file()
        )


def _header_scopes(
    additions: Iterable[_PathMatch], excluded: Set[Path], implicit_exclusions: Set[Path]
) -> dict[Path, bool]:
    scopes: dict[Path, bool] = {}
    for addition in additions:
        path = addition.path
        if not _kept(path, excluded if addition.explicit else implicit_exclusions):
            continue
        if path.is_dir():
            if _kept(path, implicit_exclusions):
                scopes[path] = True
        elif _hdl_file(path, include_headers=True):
            scopes.setdefault(path.parent, False)
    return scopes


def _source_files(
    paths: SourcePaths,
    additions: tuple[_PathMatch, ...],
    excluded: Set[Path],
    *,
    collect_explicit: bool,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    files: dict[Path, None] = {}
    explicit: dict[Path, None] = {}
    for match in _source_candidates(paths, additions, excluded):
        resolved = _resolve(match.path, paths.root if match.relative else None)
        if not _kept(resolved, excluded):
            continue
        files[resolved] = None
        if collect_explicit and match.explicit:
            explicit[resolved] = None
    return tuple(files), tuple(explicit)


def _excluded_files(
    paths: SourcePaths,
    additions: tuple[_PathMatch, ...],
    libraries: tuple[_PathMatch, ...],
    excluded: Set[Path],
) -> Iterable[Path]:
    library_files = (
        entry for entry in libraries if entry.path.is_file() and _kept(entry.path, frozenset())
    )
    candidates = chain(_source_candidates(paths, additions, frozenset()), library_files)
    for match in candidates:
        boundary = paths.root if match.relative else None
        resolved = match.path.resolve()
        if boundary is not None and not resolved.is_relative_to(boundary):
            continue
        if not (_kept(match.path, excluded) and _kept(resolved, excluded)):
            yield resolved


def _source_candidates(
    paths: SourcePaths, additions: tuple[_PathMatch, ...], excluded: Set[Path]
) -> Iterable[_PathMatch]:
    if not additions:
        return
    implicit_exclusions = excluded | paths.ignored
    for addition in additions:
        path = addition.path
        if not _kept(path, excluded if addition.explicit else implicit_exclusions):
            continue
        recursive = path.is_dir()
        candidates = sorted(_walk_files(path, implicit_exclusions)) if recursive else (path,)
        explicit = addition.explicit and not recursive
        for candidate in candidates:
            if _hdl_file(candidate, include_headers=not recursive):
                yield _PathMatch(candidate, explicit=explicit, relative=addition.relative)


def _hdl_file(path: Path, *, include_headers: bool) -> bool:
    suffix = path.suffix
    return (suffix.lower() in HDL_SUFFIXES or (include_headers and suffix in HEADER_SUFFIXES)) and (
        path.is_file()
    )


def _walk_files(directory: Path, excluded: Set[Path]) -> Iterable[Path]:
    if not _kept(directory, excluded):
        return
    for name, directories, files in walk(directory):
        parent = Path(name)
        directories[:] = [child for child in directories if _kept(parent / child, excluded)]
        yield from (parent / child for child in files if _kept(parent / child, excluded))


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

    @cached_property
    def ignored(self) -> frozenset[Path]:
        return ignored_paths(self.root)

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
        matches = sorted(base.glob(str(pattern)))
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
