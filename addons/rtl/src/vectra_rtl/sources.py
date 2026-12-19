"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.records import Ref
from vectra_rtl._internal.model import BuildContext, RtlTarget, SourceList

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog, Graph
    from vectra.api.config import VectraConfig
    from vectra.api.recipes import PackageRecipe
    from vectra_rtl.recipes import RtlRecipe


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
    By default, sort packages within each File Set. Use the slang command for diagnostics.
    Set ``sort_packages`` to ``false`` in the root sources.yaml to keep the declared order.
    Pass ``config`` to apply the flow's logging options.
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
    from vectra_rtl._internal.ordering import prepare_inputs
    from vectra_rtl._internal.resolution.resolver import resolve_sources

    with _source_options(config):
        sources = resolve_sources(
            catalog,
            project,
            top,
            target,
            context=context,
            exclude_macros=exclude_macros,
            lockfile=lockfile,
            graph=graph,
        )
        return prepare_inputs(sources, sort_packages=sources._layout.sort_packages)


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
    ``None`` target raises ``InvalidPackage``.
    """
    from vectra.api.config import VectraConfig
    from vectra_rtl.context import RtlContext

    invocation = catalog.context(
        project, expected=RtlContext, build_context=context, config=config or VectraConfig()
    )
    return invocation.testbench_sources(module, target=target)


@contextmanager
def _source_options(config: VectraConfig | None) -> Iterator[None]:
    from vectra.api.config import VectraConfig

    settings = config or VectraConfig()
    with settings.logging_context():
        log = logging.getLogger("vectra." + __name__)
        start = perf_counter()
        try:
            yield
        except Exception:
            log.info("RTL resolution stopped after %.1f ms", (perf_counter() - start) * 1000)
            raise
        log.info("RTL inputs prepared in %.1f ms", (perf_counter() - start) * 1000)
