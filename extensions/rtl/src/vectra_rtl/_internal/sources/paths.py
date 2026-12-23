"""Match paths, exclusions and include directories within one component."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Set
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cached_property
from glob import escape
from os import environ, scandir
from os.path import abspath
from pathlib import Path

from pathspec import PathSpec, Pattern

from vectra.api.errors import InvalidPackage

from .gitignore import ignored_paths

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"

HDL_SUFFIXES = {".sv", ".v"}
HEADER_SUFFIXES = {".svh", ".vh"}
INCLUDE_SUFFIXES = (*HEADER_SUFFIXES, ".h")
ENVIRONMENT_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def available_matches(paths: SourcePaths, entries: Iterable[str]) -> Iterable[_PathMatch]:
    for entry in entries:
        with suppress(InvalidPackage):
            yield from paths.matches((entry,), optional=True)


def _unique_paths(entries: Iterable[_PathMatch]) -> Iterable[_PathMatch]:
    # Relative additions must still be checked for escapes after an absolute one.
    seen: set[tuple[Path, bool]] = set()
    for match in entries:
        key = (match.path, match.relative)
        if key not in seen:
            seen.add(key)
            yield match


def filtered_paths(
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


def source_candidates(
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
        logging.getLogger("vectra." + __name__).warning(
            "Skipping unavailable directory %s: %s", directory, error
        )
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
        self, entries: Iterable[str], *, optional: bool = False
    ) -> PathSpec[Pattern] | None:
        """Anchor globs at the manifest without expanding them on disk."""
        patterns = []
        root = Path(escape(str(self.root)))
        for entry in entries:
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

        return ENVIRONMENT_NAME.sub(lookup, path)


def _resolve(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise InvalidPackage(f"Source path escapes the source tree {root}: {path}")
    return resolved
