"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.records import Ref
from vectra_rtl._internal.model import BuildContext, RtlTarget, SourceList

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog, Graph
    from vectra.api.recipes import PackageRecipe
    from vectra_rtl.config import RtlConfig
    from vectra_rtl.recipes import RtlRecipe


def source_list(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    context: BuildContext = _DEFAULT_CONTEXT,
    exclude_macros: bool = False,
    config: RtlConfig | None = None,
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
    config: RtlConfig | None,
    lockfile: Path | None = None,
    graph: Graph | None = None,
) -> SourceList:
    from vectra_rtl._internal.resolution.resolver import resolve_sources
    from vectra_rtl._internal.slang.pipeline import prepare_inputs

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
    config: RtlConfig | None = None,
) -> dict[str, SourceList]:
    """Prepare one invocation per local testbench, using the sim target by default.

    With no explicit module, use the selected target's tops or discover them from
    conventionally named local testbench files if the list is omitted. An explicit
    ``None`` target raises ``InvalidPackage``. Use the same root config as for ``source_list``.
    """
    from vectra_rtl.context import RtlContext

    from .config import RtlConfig

    invocation = catalog.context(
        project, expected=RtlContext, build_context=context, config=config or RtlConfig()
    )
    return invocation.testbench_sources(module, target=target)


@contextmanager
def _source_options(config: RtlConfig | None) -> Iterator[RtlConfig]:
    from vectra_rtl.config import RtlConfig

    settings = config or RtlConfig()
    with settings.logging_context():
        log = logging.getLogger("vectra." + __name__)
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
