"""RTL selection, tool inputs and their component provenance."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from fnmatch import fnmatchcase
from functools import cached_property
from pathlib import Path

from frozendict import frozendict
from typing_extensions import Self

from ...api.errors import InvalidPackage
from ...api.records import Ref


class RtlTarget(str, Enum):
    """Standard RTL target names and their dependency selection conventions."""

    DEFAULT = "default"
    LINT = "lint"
    SYNTH = "synth"
    FPGA = "fpga"
    SIM = "sim"
    VERIF = "verif"

    def __str__(self) -> str:
        return self.value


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
    component: Ref | None = None
    target: str = ""
    fileset: str = ""
    add: tuple[str, ...] = ()


@dataclass(frozen=True)
class TargetOverride:
    component: str
    requested_by: str
    requested: str
    root_target: str
    selected: str


@dataclass(frozen=True)
class OmittedFileset:
    """Available inputs of a File Set absent from the selected target."""

    component: Ref
    name: str
    _inputs: tuple[Path, ...] | Callable[[], tuple[Path, ...]]

    @cached_property
    def files(self) -> tuple[Path, ...]:
        """Expand only if a missing module needs explaining, once per source list."""
        return self._inputs() if callable(self._inputs) else self._inputs


@dataclass(frozen=True, kw_only=True)
class SourceLayout:
    """Provenance before package sorting, shared by all top selections."""

    groups: tuple[SourceOrderBlock, ...] = ()
    root: Ref | None = None
    library_owners: tuple[tuple[Path, Ref], ...] = ()
    omitted_filesets: tuple[OmittedFileset, ...] = ()
    omission_guards: tuple[Callable[[], Iterable[Path]], ...] = ()
    target_overrides: tuple[TargetOverride, ...] = ()
    auto_incdirs_overrides: Mapping[str, bool] = field(default_factory=frozendict)


@dataclass(frozen=True)
class SourceList:
    """HDL paths and compiler options prepared for an EDA tool.

    ``files`` lists each dependency's sources before its consumers' sources.
    By default Vectra puts package files first within each File Set
    and orders them by their package dependencies.
    ``incdirs`` contains declared paths followed by optional discovered paths.
    ``tool_cwd`` is searched before ``incdirs``. Set it to ``None`` for local lookup.
    ``single_unit`` selects one shared compilation unit or one per input file.
    The tool elaborates the requested ``tops``.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
    ``blackbox_files`` and ``blackbox_vlibs`` skip analysis for leaf models.
    Use ``blackboxes`` for module names
    and case-sensitive glob patterns supplied by the EDA tool.
    RTL resolution records explicit exclusions in ``excluded_files``,
    unselected File Sets, and known black boxes for validation.
    """

    files: tuple[Path, ...]
    target: str
    context: BuildContext = _DEFAULT_CONTEXT
    incdirs: tuple[Path, ...] = ()
    defines: tuple[str, ...] = ()
    macros: tuple[Ref, ...] = ()
    tops: tuple[str, ...] = ()
    package_files: tuple[Path, ...] = ()
    vlibs: tuple[Path, ...] = ()
    excluded_files: tuple[Path, ...] = ()
    blackboxes: tuple[str, ...] = ()
    blackbox_files: tuple[Path, ...] = field(default=(), kw_only=True)
    blackbox_vlibs: tuple[Path, ...] = field(default=(), kw_only=True)
    single_unit: bool = field(default=True, kw_only=True)
    tool_cwd: Path | None = field(default_factory=Path.cwd, kw_only=True)
    _layout: SourceLayout = field(
        default_factory=SourceLayout, kw_only=True, repr=False, compare=False
    )
    _canonical_incdirs: bool = field(default=False, repr=False, compare=False, kw_only=True)

    def __post_init__(self) -> None:
        if not self._has_blackbox_inputs:
            return
        if extra := set(self.blackbox_files).difference(self.files):
            raise InvalidPackage(f"Skipped file is missing from files: {min(extra)}")
        if extra := set(self.blackbox_vlibs).difference(self.vlibs):
            raise InvalidPackage(f"Skipped library is missing from vlibs: {min(extra)}")
        if conflict := next(filter(self._is_blackbox, self._ordinary_files), None):
            raise InvalidPackage(f"Skipped library also selected by ordinary add: {conflict}")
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
    def _omission_roots(self) -> frozenset[Path]:
        return frozenset(path for guard in self._layout.omission_guards for path in guard())

    def _can_inspect_omission(self, path: Path) -> bool:
        roots = self._omission_roots
        if roots and (path in roots or not roots.isdisjoint(path.parents)):
            return False
        return not self._is_blackbox(path)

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
        if not self._has_blackbox_inputs:
            return self.incdirs
        return tuple(path for path in self.incdirs if not self._is_blackbox(path))

    @cached_property
    def _resolved_incdirs(self) -> tuple[Path, ...]:
        """Resolve standalone paths once. Manifest paths are already canonical."""
        if self._canonical_incdirs:
            return self._ordinary_incdirs
        return tuple(path.resolve() for path in self._ordinary_incdirs)

    def _matched_blackboxes(self, names: set[str]) -> set[str]:
        matched = names.intersection(self.blackboxes)
        patterns = [p for p in self.blackboxes if any(c in p for c in "*?[")]
        if patterns:
            matched.update(
                name for name in names - matched if any(fnmatchcase(name, p) for p in patterns)
            )
        return matched
