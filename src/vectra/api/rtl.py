"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from .._internal.rtl.model import BuildContext, MacroInput, RtlMetadata, RtlTarget, SourceList
from .errors import InvalidPackage
from .records import ComponentKind, Record, Ref

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from .._internal.packages.graph import Graph
    from .catalog import Catalog
    from .config import VectraConfig
    from .recipes import PackageRecipe, RtlRecipe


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
        from .._internal.packages.graph import Graph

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
        return _prepared_sources(
            catalog,
            self.ref,
            module,
            target,
            context=context,
            exclude_macros=exclude_macros,
            config=config,
            lockfile=lockfile,
        )

    def physical_dependencies(
        self,
        catalog: Catalog,
        *,
        lockfile: Path | None = None,
        include_technology: bool = True,
    ) -> tuple[dict[Ref, MacroInput], tuple[Record, ...]]:
        """Resolve macro kinds, package IDs and optional technology libraries.

        Macros are identified from metadata. The flow selects their physical
        results separately using the macro references and its stage coordinates.
        """
        from .._internal.packages.graph import Graph
        from .._internal.rtl.resolution.targets import macro_dependencies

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
    By default, sort packages within each File Set. Use run_slang for diagnostics.
    Set ``sort_packages`` to ``false`` in the root config to keep the declared order.
    Pass ``config`` to apply the flow's logging and RTL options.
    """
    return _prepared_sources(
        catalog, project, top, target, context=context, exclude_macros=exclude_macros, config=config
    )


def _prepared_sources(  # noqa: PLR0913 - Same options for local recipes and releases.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None,
    target: str | None,
    *,
    context: BuildContext,
    exclude_macros: bool,
    config: VectraConfig | None,
    lockfile: Path | None = None,
    graph: Graph | None = None,
) -> SourceList:
    from .._internal.rtl.resolution.resolver import resolve_sources
    from .._internal.rtl.slang.pipeline import prepare_inputs

    with _source_options(config) as settings:
        sources = resolve_sources(
            catalog,
            project,
            top,
            target,
            context=context,
            exclude_macros=exclude_macros,
            config=settings,
            lockfile=lockfile,
            graph=graph,
        )
        return prepare_inputs(sources, sort_packages=settings.sort_packages)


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
    if target is None:
        raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
    inputs = source_list(catalog, project, module, target=target, context=context, config=config)
    return _testbenches(project, inputs)


def _testbenches(project: RtlRecipe, inputs: SourceList) -> dict[str, SourceList]:
    if not inputs.tops:
        raise InvalidPackage(f"Select a testbench top for {project._package_ref}")
    return {name: replace(inputs, tops=(name,)) for name in inputs.tops}


@contextmanager
def _source_options(config: VectraConfig | None) -> Iterator[VectraConfig]:
    from .config import VectraConfig

    settings = config or VectraConfig()
    with settings._logging():
        log = logging.getLogger(__name__)
        if log.isEnabledFor(logging.DEBUG):
            log.debug(
                "RTL resolution: %s single_unit=%s sort_packages=%s auto_incdirs=%s timescale=%s",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                settings.single_unit,
                settings.sort_packages,
                settings.auto_incdirs,
                settings.slang.timescale,
            )
        start = perf_counter()
        try:
            yield settings
        except Exception:
            log.info("RTL resolution stopped after %.1f ms", (perf_counter() - start) * 1000)
            raise
        log.info("RTL inputs prepared in %.1f ms", (perf_counter() - start) * 1000)


__all__ = [
    "BuildContext",
    "MacroInput",
    "RtlMetadata",
    "RtlPackage",
    "RtlTarget",
    "SourceList",
    "source_list",
    "testbench_sources",
]
