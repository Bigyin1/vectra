"""Match paths, exclusions and include directories within one component."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass, field, replace
from functools import cached_property
from glob import escape
from os import environ, scandir
from os.path import abspath
from pathlib import Path

from pathspec import PathSpec, Pattern
from pathspec.patterns.gitignore.basic import GitIgnoreBasicPattern

from ...errors import InvalidPackage
from ..discovery import SOURCES_MANIFEST
from ..model import HDL_FILE_TYPES, HDL_TYPES
from .gitignore import ignored_paths

HDL_SUFFIXES = {".sv", ".v"}
COMPILED_SUFFIXES = frozenset(HDL_FILE_TYPES)
HEADER_SUFFIXES = {".svh", ".vh", ".h"}
PACKAGE_ROOT = "${PACKAGE_ROOT}"
ENVIRONMENT_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _unique_paths(entries: Iterable[_PathMatch]) -> Iterable[_PathMatch]:
    # Relative additions must still be checked for escapes after an absolute one.
    seen: set[tuple[Path, Path | None]] = set()
    for match in entries:
        key = (match.path, match.boundary)
        if key not in seen:
            seen.add(key)
            yield match


def filtered_paths(
    paths: SourcePaths,
    entries: Iterable[_PathMatch],
    excluded: PathSpec[Pattern] | None,
    omitted: dict[Path, None] | None,
) -> Iterable[Path]:
    """Filter candidates once and record exclusions in the source list."""
    for match in _unique_paths(entries):
        path = match.path
        resolved = paths.canonical(path)
        if ".git" in path.parts or ".git" in resolved.parts:
            continue
        outside = match.boundary is not None and not resolved.is_relative_to(match.boundary)
        if _excluded(excluded, path, resolved):
            if omitted is not None and not outside and resolved.is_file():
                omitted[resolved] = None
            continue
        if outside:
            raise InvalidPackage(f"Source path escapes the source tree {match.boundary}: {path}")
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
    paths: SourcePaths,
    additions: Iterable[_PathMatch],
    *,
    prune: PathSpec[Pattern] | None,
    headers: bool,
    file_type: str | None,
) -> Iterable[_PathMatch]:
    for addition in additions:
        path = addition.path
        if path.is_dir():
            ignored = frozenset() if addition.packaged else paths.ignored
            files = sorted(
                paths.directory_files(path, prune, ignored, headers=headers, file_type=file_type)
            )
            yield from (replace(addition, path=file, explicit=False) for file in files)
        elif addition.explicit or addition.packaged or _kept(path, paths.ignored):
            if path.is_file() and (
                headers or file_type or path.suffix.lower() in COMPILED_SUFFIXES
            ):
                yield addition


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
        logging.getLogger(__name__).warning(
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
    boundary: Path | None
    packaged: bool


@dataclass(frozen=True)
class SourcePaths:
    """Resolve paths for one component from its manifest and variable bindings."""

    root: Path
    variables: Mapping[str, str]
    package_root: Path | None = None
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
        self, root: Path, ignored: Set[Path], prune: PathSpec[Pattern] | None = None
    ) -> Iterable[tuple[Path, frozenset[str]]]:
        pending = [root]
        while pending:
            parent = pending.pop()
            if not _kept(parent, ignored) or (prune and prune.match_file(f"{parent}/")):
                continue
            if parent not in self._directories:
                self._directories[parent] = _scan(parent)
            directory = self._directories[parent]
            pending.extend(directory.children)
            yield parent, directory.files

    def directory_files(
        self,
        root: Path,
        prune: PathSpec[Pattern] | None,
        ignored: Set[Path],
        *,
        headers: bool,
        file_type: str | None,
    ) -> Iterable[Path]:
        suffixes = HEADER_SUFFIXES if headers else HDL_SUFFIXES
        typed = not headers and file_type is not None and file_type not in HDL_TYPES
        for parent, files in self._walk(root, ignored, prune):
            for name in files:
                if (
                    typed or Path(name).suffix.lower() in suffixes
                ) and parent / name not in ignored:
                    yield parent / name

    def exclusions(self, entries: Iterable[str]) -> PathSpec[Pattern] | None:
        """Anchor globs at the manifest without expanding them on disk."""
        patterns = []
        for entry in entries:
            root, path = self._pattern(entry)
            if root is not None:
                path = Path(GitIgnoreBasicPattern.escape(str(root))) / path
            patterns.append(abspath(path))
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
        glob_filter: Callable[[Path], bool] | None = None,
    ) -> Iterable[Path]:
        for match in self.matches(entries):
            if match.explicit or glob_filter is None or glob_filter(match.path):
                yield _resolve(match.path, match.boundary)

    def matches(self, entries: Iterable[str], *, name: str | None = None) -> Iterable[_PathMatch]:
        """Expand entries lexically so exclusions can be applied before symlink checks."""
        for template in entries:
            root, path = self._pattern(template)
            candidate = root / path if root else path
            packaged = template.startswith(PACKAGE_ROOT)
            if candidate.exists():
                yield _PathMatch(candidate, explicit=True, boundary=root, packaged=packaged)
            elif escape(str(path)) != str(path):
                matches = self._glob(candidate, root)
                if not matches and name is not None:
                    raise InvalidPackage(
                        f"No paths match source glob {template!r} in File Set {name!r} "
                        f"of {self.root / SOURCES_MANIFEST}"
                    )
                for item in matches:
                    yield _PathMatch(item, explicit=False, boundary=root, packaged=packaged)
            else:
                raise InvalidPackage(
                    f"Missing source path in {self.root / SOURCES_MANIFEST}: {candidate}"
                )

    def _glob(self, path: Path, root: Path | None) -> list[Path]:
        if path not in self._globs:
            base = root or Path(path.anchor)
            self._globs[path] = sorted(base.glob(str(path.relative_to(base))))
        return self._globs[path]

    def _pattern(self, template: str) -> tuple[Path | None, Path]:
        """Keep package patterns relative to the output tree, even in a Git checkout."""
        if PACKAGE_ROOT in template:
            prefix, _, suffix = template.partition("/")
            if prefix != PACKAGE_ROOT or PACKAGE_ROOT in suffix:
                raise InvalidPackage(f"Use {PACKAGE_ROOT} only as a path prefix: {template}")
            path = Path(self._expand_variables(suffix))
            if path.is_absolute() or ".." in path.parts:
                raise InvalidPackage(f"Expected a package-relative path: {template}")
            return self.package_root or self.root, path
        path = Path(self._expand_variables(template))
        return (None if path.is_absolute() else self.root), path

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
