"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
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
class _OmittedFileset:
    """Available inputs of a File Set absent from the selected target."""

    component: Ref
    name: str
    files: tuple[Path, ...]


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
    ``single_unit`` selects one shared compilation unit or one per input file.
    The tool elaborates the requested ``tops``.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
    ``tool_only_vlibs`` is the subset reserved for the EDA tool. Hidden dependencies
    prevent narrowing within the owning component. Use ``blackboxes`` to declare
    the module names that the EDA tool will supply.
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
    tool_only_vlibs: tuple[Path, ...] = field(default=(), kw_only=True)
    single_unit: bool = field(default=True, kw_only=True)
    tool_cwd: Path | None = field(default_factory=Path.cwd, kw_only=True)
    timescale: str | None = field(default=DEFAULT_TIMESCALE, kw_only=True)
    _protected_inputs: frozenset[Path] = field(default_factory=frozenset, repr=False, kw_only=True)
    _library_owners: tuple[tuple[Path, Ref], ...] = field(default=(), repr=False, compare=False)
    _bench_tops: tuple[str, ...] = field(default=(), repr=False, compare=False, kw_only=True)
    _top_scopes: tuple[_TopScope, ...] = field(default=(), repr=False, compare=False)
    _order_warnings: tuple[RtlDiagnostic, ...] = field(default=(), repr=False, compare=False)
    _order: tuple[SourceOrderBlock, ...] = field(default=(), repr=False, compare=False)
    _omitted_filesets: tuple[_OmittedFileset, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.tool_only_vlibs:
            return
        hidden = set(self.tool_only_vlibs)
        visible = set(self.vlibs) - hidden
        if extra := hidden.difference(self.vlibs):
            raise InvalidPackage(f"Tool-only path is missing from vlibs: {min(extra)}")
        conflicts = filter(self._is_tool_only, self.files)
        if conflict := next(conflicts, None):
            raise InvalidPackage(f"Tool-only library also selected by add: {conflict}")
        for path in hidden:
            if path.parent in visible and path.is_file():
                raise InvalidPackage(
                    f"Tool-only file {path} is visible via library directory {path.parent}. "
                    "Mark the directory tool_only or list its other files individually."
                )

    @cached_property
    def _tool_only_roots(self) -> frozenset[tuple[str, ...]]:
        return frozenset(path.absolute().parts for path in self.tool_only_vlibs)

    def _is_tool_only(self, path: Path) -> bool:
        """Check resolved input paths without opening or walking a vendor library."""
        if not self.tool_only_vlibs:
            return False
        # Compare whole path components without allocating a Path for each ancestor.
        parts = path.absolute().parts
        roots = self._tool_only_roots
        return any(parts[:size] in roots for size in range(len(parts), 0, -1))

    @cached_property
    def _analysis_vlibs(self) -> tuple[Path, ...]:
        if not self.tool_only_vlibs:
            return self.vlibs
        return tuple(path for path in self.vlibs if not self._is_tool_only(path))

    @cached_property
    def _analysis_incdirs(self) -> tuple[Path, ...]:
        if not self.tool_only_vlibs:
            return self.incdirs
        return tuple(path for path in self.incdirs if not self._is_tool_only(path))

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
        # Only narrowing and per-bench reports need an individual preparation.
        if not settings.narrow and batch is None:
            common = _prepare_sources(inputs, settings, graph, batch)
            return {name: replace(common, tops=(name,)) for name in inputs.tops}
        return _prepare_benches(inputs, settings, graph, batch)


def _prepare_benches(
    inputs: SourceList, settings: VectraConfig, graph: Graph, batch: ReportBatch | None
) -> dict[str, SourceList]:
    from .._internal.rtl.run_report import mark_skipped

    benches = {}
    try:
        for index, name in enumerate(inputs.tops, 1):
            if len(inputs.tops) > 1:
                logging.getLogger(__name__).info(
                    "Preparing testbench %d/%d: %s", index, len(inputs.tops), name
                )
            prepared = _prepare_sources(
                replace(inputs, tops=(name,), _bench_tops=inputs.tops),
                settings,
                graph,
                batch,
                bench=name if len(inputs.tops) > 1 else None,
            )
            benches[name] = replace(prepared, _bench_tops=())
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
    bench: str | None = None,
) -> SourceList:
    from .single_unit import _prepare_inputs

    if batch is None:
        return _prepare_inputs(sources, ordering=config.ordering, narrow=config.narrow)

    from .._internal.rtl.run_report import report_run

    with report_run(config, graph, sources, batch, bench=bench) as run:
        run.output = _prepare_inputs(sources, ordering=config.ordering, narrow=config.narrow)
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
