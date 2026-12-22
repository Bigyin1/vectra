"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.records import Ref
from vectra_rtl._internal.model import BuildContext, SourceList
from vectra_rtl.providers import DEFAULT_RESOLVER, RtlResolver

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog
    from vectra.api.config import VectraConfig
    from vectra.api.package import Package
    from vectra.api.recipes import PackageRecipe
    from vectra.api.runtime import Context


def source_list(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    context: BuildContext = _DEFAULT_CONTEXT,
    resolver: RtlResolver = DEFAULT_RESOLVER,
    config: VectraConfig | None = None,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Working recipes require their checked-in lockfile. Omitting the target or
    requesting an undeclared standard target uses the component's ``default``.
    The requested mode still determines which targets to select in dependencies.
    An explicit top overrides the suggested tops.

    The resolver selects runtime dependencies, cuts branches and adapts external models.
    Shared inputs reachable along another branch still contribute files.
    By default, sort packages within each File Set. Use the slang command for diagnostics.
    Set ``sort_packages`` to ``false`` in the root sources.yaml to keep the declared order.
    Pass ``config`` to apply the flow's logging options.
    """
    return _prepared_sources(
        catalog,
        project,
        top,
        target,
        context=context,
        resolver=resolver,
        config=config,
    )


def _prepared_sources(  # noqa: PLR0913 - Same options for local recipes and releases.
    catalog: Catalog | Context,
    project: PackageRecipe | Package | Ref | None,
    top: str | None,
    target: str | None,
    *,
    context: BuildContext,
    resolver: RtlResolver,
    config: VectraConfig | None,
    lockfile: Path | None = None,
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
            resolver=resolver,
            config=config,
            lockfile=lockfile,
        )
        return prepare_inputs(sources, sort_packages=sources._layout.sort_packages)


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
