"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from functools import cached_property
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ._rtl_configuration import DEFAULT_TIMESCALE, BuildContext, RtlTarget
from .errors import InvalidPackage
from .records import ComponentKind, Record, Ref

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.run_report import ReportBatch
    from .._internal.rtl.single_unit.diagnostics import RtlDiagnostic
    from .catalog import Catalog
    from .config import VectraConfig
    from .recipes import PackageRecipe, RtlRecipe


@dataclass(frozen=True)
class SourceOrderBlock:
    """One selected File Set with its inputs in original expansion order."""

    files: tuple[Path, ...]
    component: Ref | None = None
    target: str = ""
    fileset: str = ""
    add: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ModelGroup:
    """One leaf File Set, or names supplied independently of the removable models."""

    modules: tuple[str, ...]
    files: tuple[Path, ...] = ()
    vlibs: tuple[Path, ...] = ()

    def must_keep(self, names: set[str], protected: frozenset[Path]) -> bool:
        if not self.modules or not (self.files or self.vlibs):
            return True
        if not protected.isdisjoint(self.files) or not protected.isdisjoint(self.vlibs):
            return True
        if not names.isdisjoint(self.modules):
            return True
        return any(fnmatchcase(name, pattern) for pattern in self.patterns for name in names)

    @cached_property
    def patterns(self) -> tuple[str, ...]:
        return tuple(p for p in self.modules if any(c in p for c in "*?["))

    def matches(self, names: set[str]) -> set[str]:
        matched = names.intersection(self.modules)
        if self.patterns:
            for name in names - matched:
                if any(fnmatchcase(name, pattern) for pattern in self.patterns):
                    matched.add(name)
        return matched


@dataclass(frozen=True)
class _TargetOverride:
    component: str
    requested_by: str
    requested: str
    root_target: str
    selected: str


@dataclass(frozen=True)
class _OmittedFileset:
    """Available inputs of a File Set absent from the selected target."""

    component: Ref
    name: str
    _inputs: tuple[Path, ...] | Callable[[], tuple[Path, ...]]

    @cached_property
    def files(self) -> tuple[Path, ...]:
        """Expand only if a missing module needs explaining, once per source list."""
        return self._inputs() if callable(self._inputs) else self._inputs


@dataclass(frozen=True)
class _TopScope:
    """Inputs owned by one component before shared files are deduplicated."""

    component: Ref | None
    target: str
    files: tuple[Path, ...]
    # The root uses the current selection, which can change for each testbench.
    tops: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SourceList:
    """HDL paths and compiler options prepared for an EDA tool.

    ``files`` lists each dependency's sources before its consumers' sources.
    By default Vectra puts active package files first within each File Set
    and orders them by their package dependencies.
    ``incdirs`` contains declared paths followed by optional discovered paths.
    ``tool_cwd`` is searched before ``incdirs``. Set it to ``None`` for local lookup.
    ``timescale`` supplies PySlang's default for elements without a time scale.
    ``pyslang_warnings`` opts into compiler warnings during validation.
    ``single_unit`` selects one shared compilation unit or one per input file.
    The tool elaborates the requested ``tops``.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
    ``encrypted_files`` and ``encrypted_vlibs`` stay in the tool inputs and skip analysis.
    ``blackbox_files`` and ``blackbox_vlibs`` skip analysis for leaf models while permitting
    narrowing of ordinary RTL in the same component. Use ``blackboxes`` for module names
    and case-sensitive glob patterns supplied by the EDA tool.
    Single-unit resolution records explicit exclusions in ``excluded_files``,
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
    encrypted_files: tuple[Path, ...] = field(default=(), kw_only=True)
    encrypted_vlibs: tuple[Path, ...] = field(default=(), kw_only=True)
    blackbox_files: tuple[Path, ...] = field(default=(), kw_only=True)
    blackbox_vlibs: tuple[Path, ...] = field(default=(), kw_only=True)
    single_unit: bool = field(default=True, kw_only=True)
    pyslang_warnings: bool = field(default=False, kw_only=True)
    tool_cwd: Path | None = field(default_factory=Path.cwd, kw_only=True)
    timescale: str | None = field(default=DEFAULT_TIMESCALE, kw_only=True)
    _target_overrides: tuple[_TargetOverride, ...] = field(
        default=(), repr=False, compare=False, kw_only=True
    )
    _omission_guards: tuple[Callable[[], Iterable[Path]], ...] = field(
        default=(), repr=False, compare=False, kw_only=True
    )
    _skipped_omission_roots: frozenset[Path] = field(
        kw_only=True, default_factory=frozenset, repr=False
    )
    _auto_incdirs_overrides: Mapping[str, bool] = field(
        default_factory=dict, repr=False, compare=False, kw_only=True
    )
    _incdir_index: Mapping[Path, frozenset[str] | None] = field(
        default_factory=dict, repr=False, compare=False, kw_only=True
    )
    _model_groups: tuple[_ModelGroup, ...] = field(default=(), repr=False, kw_only=True)
    _protected_inputs: frozenset[Path] = field(default_factory=frozenset, repr=False, kw_only=True)
    _library_owners: tuple[tuple[Path, Ref], ...] = field(default=(), repr=False, compare=False)
    _bench_tops: tuple[str, ...] = field(default=(), repr=False, compare=False, kw_only=True)
    _top_scopes: tuple[_TopScope, ...] = field(default=(), repr=False, compare=False)
    _order_warnings: tuple[RtlDiagnostic, ...] = field(default=(), repr=False, compare=False)
    _order: tuple[SourceOrderBlock, ...] = field(default=(), repr=False, compare=False)
    _omitted_filesets: tuple[_OmittedFileset, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self._has_skipped_inputs:
            return
        if extra := set(self._skipped_files).difference(self.files):
            raise InvalidPackage(f"Skipped file is missing from files: {min(extra)}")
        if extra := set(self._skipped_vlibs).difference(self.vlibs):
            raise InvalidPackage(f"Skipped library is missing from vlibs: {min(extra)}")
        if conflict := next(filter(self._skipped_by_pyslang, self._analysis_files), None):
            raise InvalidPackage(f"Skipped library also selected by ordinary add: {conflict}")
        self._check_library_overlap()

    def _check_library_overlap(self) -> None:
        visible = set(self._analysis_vlibs)
        for path in (*self._skipped_files, *self._skipped_vlibs):
            if path.parent in visible and path.is_file():
                raise InvalidPackage(
                    f"Skipped file {path} is visible via library directory {path.parent}. "
                    "Separate the library directories or list the other files individually."
                )

    @property
    def _has_encrypted_inputs(self) -> bool:
        return bool(self.encrypted_files or self.encrypted_vlibs)

    @property
    def _has_blackbox_inputs(self) -> bool:
        return bool(self.blackbox_files or self.blackbox_vlibs)

    @property
    def _has_skipped_inputs(self) -> bool:
        return self._has_encrypted_inputs or self._has_blackbox_inputs

    @cached_property
    def _skipped_files(self) -> tuple[Path, ...]:
        return self.encrypted_files + self.blackbox_files

    @cached_property
    def _skipped_vlibs(self) -> tuple[Path, ...]:
        return self.encrypted_vlibs + self.blackbox_vlibs

    @cached_property
    def _skipped_roots(self) -> frozenset[tuple[str, ...]]:
        return frozenset(
            path.absolute().parts for path in (*self._skipped_files, *self._skipped_vlibs)
        )

    def _skipped_by_pyslang(self, path: Path) -> bool:
        """Check resolved input paths without opening or walking a vendor library."""
        if not self._has_skipped_inputs:
            return False
        parts = path.absolute().parts
        roots = self._skipped_roots
        return any(parts[:size] in roots for size in range(len(parts), 0, -1))

    @cached_property
    def _omission_roots(self) -> frozenset[Path]:
        return self._skipped_omission_roots.union(*(guard() for guard in self._omission_guards))

    def _can_inspect_omission(self, path: Path) -> bool:
        roots = self._omission_roots
        if roots and (path in roots or not roots.isdisjoint(path.parents)):
            return False
        return not self._skipped_by_pyslang(path)

    @cached_property
    def _analysis_files(self) -> tuple[Path, ...]:
        if not self._skipped_files:
            return self.files
        hidden = set(self._skipped_files)
        return tuple(path for path in self.files if path not in hidden)

    @cached_property
    def _analysis_vlibs(self) -> tuple[Path, ...]:
        if not self._has_skipped_inputs:
            return self.vlibs
        return tuple(path for path in self.vlibs if not self._skipped_by_pyslang(path))

    @cached_property
    def _analysis_incdirs(self) -> tuple[Path, ...]:
        if not self._has_skipped_inputs:
            return self.incdirs
        return tuple(path for path in self.incdirs if not self._skipped_by_pyslang(path))

    @cached_property
    def _resolved_incdirs(self) -> dict[Path, Path]:
        """Manifest paths are already canonical. Resolve paths from standalone lists once."""
        return {
            path: path if path in self._incdir_index else path.resolve()
            for path in self._analysis_incdirs
        }

    def _matched_blackboxes(self, names: set[str]) -> set[str]:
        return _ModelGroup(self.blackboxes).matches(names)

    @property
    def _has_selected_tops(self) -> bool:
        return bool(self.tops or any(scope.tops for scope in self._top_scopes))


@dataclass(frozen=True)
class RtlMetadata:
    """Fixed logical design top of a released hard macro or compiled memory."""

    top: str | None = None

    def __post_init__(self) -> None:
        if self.top is not None and (not isinstance(self.top, str) or not self.top.strip()):
            raise InvalidPackage("RTL top must be a non-empty string")


class RtlPackage:
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    def __init__(self, record: Record) -> None:
        from .._internal.rtl.metadata import has_rtl_inputs, read_rtl_metadata

        if not has_rtl_inputs(record):
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        self._record = record
        self._metadata = read_rtl_metadata(record.payload)

    @property
    def component_kind(self) -> ComponentKind | None:
        """The kind of the component that owns this RTL package."""
        return self._record.component_kind

    @property
    def ref(self) -> Ref:
        """The RTL package coordinates, including the resolved revision."""
        return self._record.ref

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        return self._metadata

    @property
    def source(self) -> Path | None:
        """Path to the checkout if the supplied record already has one."""
        return self._record.source

    @property
    def files(self) -> Mapping[str, Path]:
        """Local artifact paths when the supplied record includes fetched files."""
        return self._record.files

    def dependencies(
        self,
        catalog: Catalog,
        *,
        kind: ComponentKind,
        lockfile: Path | None = None,
    ) -> tuple[Record, ...]:
        """Get direct component requirements of this release that match a kind.

        Use a downstream stage's lockfile to keep resolution consistent with its
        upstream inputs. Only the matching packages' files are retrieved.
        """
        from .._internal.dependency_graph import Graph

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        return tuple(
            graph.artifact(record.ref)
            for record in graph.dependencies()
            if record.component_kind is kind
        )

    def sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
        self,
        catalog: Catalog,
        module: str | None = None,
        *,
        target: str | None = None,
        context: BuildContext = _DEFAULT_CONTEXT,
        exclude_macros: bool = False,
        lockfile: Path | None = None,
        config: VectraConfig | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        from .._internal.dependency_graph import Graph
        from .._internal.rtl.inputs import resolve_sources
        from .._internal.rtl.run_report import report_resolution_errors

        with _source_options(config) as settings:
            with report_resolution_errors(settings) as batch:
                graph = Graph(catalog, self.ref, lockfile=lockfile)
                sources = resolve_sources(
                    graph,
                    module,
                    target,
                    context,
                    exclude_macros=exclude_macros,
                    config=settings,
                )
            return _prepare_sources(sources, settings, graph, batch)

    def physical_dependencies(
        self,
        catalog: Catalog,
        *,
        lockfile: Path | None = None,
        include_technology: bool = True,
    ) -> tuple[tuple[Ref, ...], tuple[Record, ...]]:
        """Resolve macro references and optionally fetch direct technology libraries.

        Macros are identified from metadata. The flow selects their physical
        results separately using the macro references and its stage coordinates.
        """
        from .._internal.dependency_graph import Graph
        from .._internal.rtl.inputs import macro_dependencies

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        libraries = tuple(
            graph.artifact(record.ref)
            for record in graph.dependencies()
            if include_technology and record.component_kind is ComponentKind.TECHLIB
        )
        return macro_dependencies(graph), libraries


def source_list(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    context: BuildContext = _DEFAULT_CONTEXT,
    exclude_macros: bool = False,
    config: VectraConfig | None = None,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Working recipes require their checked-in lockfile. Omitting the target or
    requesting an undeclared standard target uses the component's ``default``.
    The requested mode still determines which targets to select in dependencies.
    An explicit top overrides the suggested tops.

    With ``exclude_macros``, macro branches contribute their exact references.
    Shared inputs reachable along another branch still contribute files.
    Published hard macros and compiled memories retain their fixed logical top.
    By default, sort packages within each File Set. Use validate_single_unit for diagnostics.
    Set ``ordering`` to ``none`` in the root config to keep the declared order.
    Pass ``config`` to apply the flow's logging and RTL options.
    """
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.inputs import resolve_sources
    from .._internal.rtl.run_report import report_resolution_errors

    with _source_options(config) as settings:
        with report_resolution_errors(settings) as batch:
            recipe = None if isinstance(project, Ref) else project
            graph = (
                Graph(catalog, project) if isinstance(project, Ref) else project._resolve(catalog)
            )
            sources = resolve_sources(
                graph,
                top,
                target,
                context,
                exclude_macros=exclude_macros,
                config=settings,
                recipe=recipe,
            )
        return _prepare_sources(sources, settings, graph, batch)


def testbench_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    target: str = RtlTarget.SIM,
    context: BuildContext = _DEFAULT_CONTEXT,
    config: VectraConfig | None = None,
) -> dict[str, SourceList]:
    """Prepare one invocation per local testbench, using the sim target by default.

    With no explicit module, use the selected target's tops or discover them from
    conventionally named local testbench files if the list is omitted. An explicit
    ``None`` target raises ``InvalidPackage``. Use the same root config as for ``source_list``.
    """
    from .._internal.rtl.inputs import resolve_sources
    from .._internal.rtl.run_report import report_resolution_errors

    with _source_options(config) as settings:
        with report_resolution_errors(settings) as batch:
            if target is None:
                raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
            graph = project._resolve(catalog)
            inputs = resolve_sources(
                graph,
                module,
                target,
                context,
                recipe=project,
                exclude_macros=False,
                config=settings,
            )
            if not inputs.tops:
                raise InvalidPackage(f"Select a testbench top for {graph.root_ref}")
        common = _shared_bench_inputs(inputs, settings, graph, batch)
        if common is not None and batch is None:
            return {name: replace(common, tops=(name,)) for name in inputs.tops}
        return _prepare_benches(
            common or inputs, settings, graph, batch, prepared=common is not None
        )


def _shared_bench_inputs(
    inputs: SourceList, settings: VectraConfig, graph: Graph, batch: ReportBatch | None
) -> SourceList | None:
    """Only checks, narrowing and single-unit diagnostics need per-top elaboration."""
    from .._internal.rtl.single_unit.reduction import check_report

    if settings.narrow or settings.reports.single_unit or check_report.get():
        return None
    if batch is None:
        return _prepare_sources(inputs, settings, graph, None)
    if len(inputs.tops) == 1:
        return None
    try:
        return _prepare_sources(inputs, settings, graph, None)
    except InvalidPackage:
        # Retry individually to attribute the error and replace stale sibling reports.
        return None


def _prepare_benches(
    inputs: SourceList,
    settings: VectraConfig,
    graph: Graph,
    batch: ReportBatch | None,
    *,
    prepared: bool,
) -> dict[str, SourceList]:
    from .._internal.rtl.run_report import mark_skipped

    benches = {}
    try:
        for index, name in enumerate(inputs.tops, 1):
            if len(inputs.tops) > 1:
                logging.getLogger(__name__).info(
                    "Preparing testbench %d/%d: %s", index, len(inputs.tops), name
                )
            local = replace(inputs, tops=(name,), _bench_tops=inputs.tops)
            result = _prepare_sources(local, settings, graph, batch, prepared=prepared)
            benches[name] = replace(result, _bench_tops=())
    except Exception:
        if batch:
            failed, *remaining = inputs.tops[len(benches) :]
            mark_skipped(batch, settings.reports, tuple(remaining), failed)
        raise
    return benches


@contextmanager
def _source_options(config: VectraConfig | None) -> Iterator[VectraConfig]:
    from .config import VectraConfig

    settings = config or VectraConfig()
    with settings._logging():
        log = logging.getLogger(__name__)
        if log.isEnabledFor(logging.DEBUG):
            log.debug(
                "RTL resolution: %s single_unit=%s ordering=%s narrow=%s "
                "auto_incdirs=%s timescale=%s",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                settings.single_unit,
                settings.ordering.value,
                settings.narrow,
                settings.auto_incdirs,
                settings.timescale,
            )
        start = perf_counter()
        try:
            yield settings
        except Exception:
            log.info("RTL resolution stopped after %.1f ms", (perf_counter() - start) * 1000)
            raise
        log.info("RTL inputs prepared in %.1f ms", (perf_counter() - start) * 1000)


def _prepare_sources(
    sources: SourceList,
    config: VectraConfig,
    graph: Graph,
    batch: ReportBatch | None,
    *,
    prepared: bool = False,
) -> SourceList:
    from .single_unit import _prepare_inputs

    if batch is None:
        return _prepare_inputs(sources, ordering=config.ordering, narrow=config.narrow)

    from .._internal.rtl.run_report import report_run

    bench = sources.tops[0] if len(sources._bench_tops) > 1 else None
    with report_run(config, graph, sources, batch, bench=bench) as run:
        run.output = (
            sources
            if prepared
            else _prepare_inputs(sources, ordering=config.ordering, narrow=config.narrow)
        )
        return run.output


__all__ = [
    "BuildContext",
    "RtlMetadata",
    "RtlPackage",
    "RtlTarget",
    "SourceList",
    "source_list",
    "testbench_sources",
]
