"""RTL selection, tool inputs and their component provenance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Literal

from frozendict import frozendict
from typing_extensions import Self

from ..errors import InvalidPackage
from ..packages.records import Ref

HookPhase = Literal["pre_build", "post_build", "pre_run", "post_run"]


@dataclass(frozen=True)
class Hook:
    """One invocation in the root project's simulation directory."""

    name: str
    cmd: tuple[str, ...]
    env: dict[str, str]


class BuildContext(frozendict[str, str]):
    """Flow-defined options shared by all components of one RTL source list.

    Pass option names and string values as a mapping or keyword arguments.
    Keyword arguments override entries from the mapping. The options select
    ``context`` cases in source manifests and leave Conan package IDs unchanged.
    """

    def __new__(cls, values: Mapping[str, str] | None = None, /, **options: str) -> Self:
        resolved = {**(values or {}), **options}
        for name, value in resolved.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(value, str)
                or not value.strip()
            ):
                raise InvalidPackage(
                    f"Build context option {name!r} needs a non-empty name and value"
                )
        # String enums keep their underlying value in reports and selector lookups.
        plain = {str.__str__(name): str.__str__(value) for name, value in resolved.items()}
        return super().__new__(cls, plain)


_DEFAULT_CONTEXT = BuildContext()


@dataclass(frozen=True)
class SourceOrderBlock:
    """One selected File Set with its inputs in original expansion order."""

    files: tuple[Path, ...]
    fileset: str = ""


@dataclass(frozen=True)
class SourceList:
    """HDL paths and compiler options prepared for an EDA tool.

    ``files`` lists each dependency's sources before its consumers' sources.
    By default Vectra puts package files first within each File Set
    and orders them by their package dependencies.
    ``file_types`` records explicit EDAM type overrides for compiled files.
    ``incdirs`` contains explicit and header-derived search paths in lookup order.
    ``tools`` holds the selected root target's tool settings.
    The tool elaborates the requested ``tops``.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
    ``blackbox_files`` and ``blackbox_vlibs`` skip analysis for leaf models.
    """

    files: tuple[Path, ...]
    target: str
    hooks: Mapping[HookPhase, tuple[Hook, ...]] = field(
        default_factory=frozendict, kw_only=True, hash=False
    )
    file_types: Mapping[Path, str] = field(default_factory=frozendict, kw_only=True, hash=False)
    context: BuildContext = _DEFAULT_CONTEXT
    incdirs: tuple[Path, ...] = ()
    defines: tuple[str, ...] = ()
    macros: tuple[Ref, ...] = ()
    tops: tuple[str, ...] = ()
    package_files: tuple[Path, ...] = ()
    vlibs: tuple[Path, ...] = ()
    excluded_files: tuple[Path, ...] = ()
    blackbox_files: tuple[Path, ...] = field(default=(), kw_only=True)
    blackbox_incdirs: tuple[Path, ...] = field(default=(), kw_only=True)
    blackbox_vlibs: tuple[Path, ...] = field(default=(), kw_only=True)
    tools: Mapping[str, Mapping[str, object]] = field(
        default_factory=frozendict, kw_only=True, hash=False
    )
    groups: tuple[SourceOrderBlock, ...] = field(
        default=(), kw_only=True, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if not self._has_blackbox_inputs:
            return
        if extra := set(self.blackbox_files).difference(self.files):
            raise InvalidPackage(f"Skipped file is missing from files: {min(extra)}")
        if extra := set(self.blackbox_vlibs).difference(self.vlibs):
            raise InvalidPackage(f"Skipped library is missing from vlibs: {min(extra)}")
        if conflict := next(filter(self._is_blackbox, self._ordinary_files), None):
            raise InvalidPackage(f"Skipped library also selected as a regular source: {conflict}")
        self._check_library_overlap()

    def _check_library_overlap(self) -> None:
        visible = set(self._ordinary_vlibs)
        for path in (*self.blackbox_files, *self.blackbox_vlibs):
            if path.parent in visible and path.is_file():
                raise InvalidPackage(
                    f"Skipped file {path} is visible via library directory {path.parent}. "
                    "Separate the library directories or list the other files individually."
                )

    @property
    def _has_blackbox_inputs(self) -> bool:
        return bool(self.blackbox_files or self.blackbox_vlibs)

    @cached_property
    def _blackbox_roots(self) -> frozenset[tuple[str, ...]]:
        return frozenset(
            path.absolute().parts for path in (*self.blackbox_files, *self.blackbox_vlibs)
        )

    def _is_blackbox(self, path: Path) -> bool:
        """Check resolved input paths without opening or walking a vendor library."""
        if not self._has_blackbox_inputs:
            return False
        parts = path.absolute().parts
        roots = self._blackbox_roots
        return any(parts[:size] in roots for size in range(len(parts), 0, -1))

    @cached_property
    def _ordinary_files(self) -> tuple[Path, ...]:
        if not self.blackbox_files:
            return self.files
        hidden = set(self.blackbox_files)
        return tuple(path for path in self.files if path not in hidden)

    @cached_property
    def _ordinary_vlibs(self) -> tuple[Path, ...]:
        if not self._has_blackbox_inputs:
            return self.vlibs
        return tuple(path for path in self.vlibs if not self._is_blackbox(path))

    @cached_property
    def _ordinary_incdirs(self) -> tuple[Path, ...]:
        hidden = set(self.blackbox_incdirs)
        return tuple(
            path for path in self.incdirs if path not in hidden and not self._is_blackbox(path)
        )
