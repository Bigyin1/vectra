"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from ._rtl_configuration import BuildContext, Ordering, RtlTarget
from .errors import InvalidPackage
from .records import ComponentKind, Record, Ref

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.manifest import HeaderSearch
    from .catalog import Catalog
    from .config import SingleUnitOptions, VectraConfig
    from .recipes import PackageRecipe, RtlRecipe


@dataclass(frozen=True)
class SourceOrderBlock:
    """A component's inputs, authored sequence, and dependency status."""

    files: tuple[Path, ...]
    explicit: tuple[Path, ...]
    header_searches: tuple[HeaderSearch, ...] = field(default=(), repr=False, compare=False)
    dependency: bool = False
    ordering: Ordering | None = None
    discover_headers: bool | None = None
    respect_explicit_order: bool | None = None

    def full_order(self, options: SingleUnitOptions) -> bool:
        return (self.ordering or options.ordering) is Ordering.FULL

    def search_headers(self, options: SingleUnitOptions) -> bool:
        discover = self.discover_headers
        if discover is None:
            discover = options.discover_headers
        return discover and self.full_order(options)

    def literals(self, options: SingleUnitOptions) -> tuple[Path, ...]:
        respect = self.respect_explicit_order
        if respect is None:
            respect = options.respect_explicit_order
        return self.explicit if respect and self.full_order(options) else ()


@dataclass(frozen=True)
class _OmittedFileset:
    """Available inputs of a File Set absent from the selected target."""

    component: Ref
    name: str
    files: tuple[Path, ...]
    directories: tuple[Path, ...] = ()


@dataclass(frozen=True)
class SourceList:
    """HDL paths and compiler options prepared for an EDA tool.

    ``files`` lists each dependency's sources before its consumers' sources.
    By default PySlang checks the single unit and Vectra moves package files
    ahead of their active users within each component.
    ``incdirs`` contains the declared include search path. The tool elaborates
    the requested ``tops``.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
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
    single_unit: bool = False
    _order: tuple[SourceOrderBlock, ...] = field(default=(), repr=False, compare=False)
    _omitted_filesets: tuple[_OmittedFileset, ...] = field(default=(), repr=False, compare=False)

    def _ordering(self, options: SingleUnitOptions) -> Ordering:
        """Choose the shared compiler pass while keeping each block's own rules."""
        modes = {options.ordering, *(block.ordering for block in self._order)}
        if Ordering.FULL in modes:
            return Ordering.FULL
        if Ordering.PACKAGES in modes:
            return Ordering.PACKAGES
        return Ordering.NONE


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
        single_unit: bool = False,
        config: VectraConfig | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        from .._internal.dependency_graph import Graph
        from .._internal.rtl.inputs import resolve_sources

        with _source_options(config, single_unit) as (enabled, settings):
            graph = Graph(catalog, self.ref, lockfile=lockfile)
            sources = resolve_sources(
                graph,
                module,
                target,
                context,
                exclude_macros=exclude_macros,
                single_unit=enabled,
            )
            return _prepare_sources(sources, settings, graph)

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
    single_unit: bool = False,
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
    By default, sort active package dependencies and check the single unit.
    Set ``single_unit=True`` without ``config`` for the raw single-unit inputs.
    Pass ``config`` to apply the flow's logging and RTL options.
    """
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.inputs import resolve_sources

    with _source_options(config, single_unit) as (enabled, settings):
        recipe = None if isinstance(project, Ref) else project
        graph = Graph(catalog, project) if isinstance(project, Ref) else project._resolve(catalog)
        sources = resolve_sources(
            graph,
            top,
            target,
            context,
            exclude_macros=exclude_macros,
            recipe=recipe,
            single_unit=enabled,
        )
        return _prepare_sources(sources, settings, graph)


def testbench_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    target: str = RtlTarget.SIM,
    context: BuildContext = _DEFAULT_CONTEXT,
    single_unit: bool = False,
    config: VectraConfig | None = None,
) -> dict[str, SourceList]:
    """Prepare one invocation per local testbench, using the sim target by default.

    With no explicit module, use the selected target's tops or discover them from
    conventionally named local testbench files if the list is omitted. An explicit
    ``None`` target raises ``InvalidPackage``. Set ``single_unit`` to keep the
    declared file order.
    """
    from .._internal.rtl.inputs import resolve_testbenches

    if target is None:
        raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
    with _source_options(config, single_unit) as (enabled, settings):
        graph = project._resolve(catalog)
        benches = resolve_testbenches(
            graph,
            project,
            module,
            context,
            target=target,
            single_unit=enabled,
        )
        return {
            name: _prepare_sources(sources, settings, graph, name if len(benches) > 1 else None)
            for name, sources in benches.items()
        }


@contextmanager
def _source_options(
    config: VectraConfig | None, single_unit: bool
) -> Iterator[tuple[bool, VectraConfig | None]]:
    # Manual single-unit callers prepare the resolved inputs themselves.
    if config is None and not single_unit:
        from .config import VectraConfig

        config = VectraConfig()
    with config._logging() if config is not None else nullcontext():
        options = config.single_unit if config else False
        enabled = single_unit or bool(options)
        log = logging.getLogger(__name__)
        if log.isEnabledFor(logging.DEBUG):
            log.debug(
                "RTL resolution: %s single_unit=%s ordering=%s narrow=%s",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                enabled,
                options.ordering.value if options else "off",
                options.narrow if options else False,
            )
        yield enabled, config


def _prepare_sources(
    sources: SourceList, config: VectraConfig | None, graph: Graph, bench: str | None = None
) -> SourceList:
    if config is None:
        return sources
    reports = config.reports
    if not (reports.compile_inputs or reports.dependency_tree or reports.single_unit):
        return _apply_options(sources, config.single_unit)

    from .._internal.rtl.run_report import report_run

    with report_run(config, graph, sources, bench) as run:
        run.output = _apply_options(sources, config.single_unit)
        return run.output


def _apply_options(sources: SourceList, options: SingleUnitOptions | bool) -> SourceList:
    if isinstance(options, bool):
        return sources

    from .._internal.rtl.single_unit.reduction import check_single_unit
    from .single_unit import _ordered_sources, narrow_single_unit

    if sources._ordering(options) is not Ordering.NONE:
        return _ordered_sources(sources, options)
    if options.narrow:
        return narrow_single_unit(sources)
    check_single_unit(sources)
    return sources


__all__ = [
    "BuildContext",
    "RtlMetadata",
    "RtlPackage",
    "RtlTarget",
    "SourceList",
    "source_list",
    "testbench_sources",
]
