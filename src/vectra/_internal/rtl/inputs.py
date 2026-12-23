"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ..errors import InvalidPackage
from ..packages.records import Ref
from .model import BuildContext, RtlTarget, SourceList
from .ordering import sort_packages

_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from ...api import PackageRecipe, RtlRecipe
    from ..config import VectraConfig
    from ..packages.catalog import Catalog


def source_list(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    context: BuildContext = _DEFAULT_CONTEXT,
    exclude_macros: bool = False,
    config: VectraConfig | None = None,
    lockfile: Path | None = None,
    input_name: str | None = None,
    dev: bool = False,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Set input_name to select a direct RTL dependency with the consumer's Conan options.
    Working recipes require their checked-in lockfile. Omitting the target or
    requesting an undeclared standard target uses the component's ``default``.
    The requested mode still determines which targets to select in dependencies.
    An explicit top overrides the suggested tops.

    With ``exclude_macros``, macro branches contribute their exact references.
    Shared inputs reachable along another branch still contribute files.
    Tops come only from an explicit argument or the selected target.
    By default, sort packages within each File Set.
    Set ``sort_packages`` to ``false`` in the root config to keep the declared order.
    Pass ``config`` to apply the flow's logging and RTL options.
    """
    from .ordering import prepare_inputs
    from .resolution.resolver import resolve_sources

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
            input_name=input_name,
            dev=dev,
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

    With no explicit module, use the selected target's tops from sources.yaml. An explicit
    ``None`` target raises ``InvalidPackage``. Use the same root config as for ``source_list``.
    """
    if target is None:
        raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
    inputs = source_list(
        catalog, project, module, target=target, context=context, config=config, dev=True
    )
    if not inputs.tops:
        raise InvalidPackage(f"Select a testbench top for {project._package_ref}")
    return {name: replace(inputs, tops=(name,)) for name in inputs.tops}


@contextmanager
def _source_options(config: VectraConfig | None) -> Iterator[VectraConfig]:
    from ..config import VectraConfig

    settings = config or VectraConfig()
    with settings._logging():
        log = logging.getLogger(__name__)
        if log.isEnabledFor(logging.DEBUG):
            log.debug(
                "RTL resolution: %s single_unit=%s sort_packages=%s auto_incdirs=%s",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                settings.single_unit,
                settings.sort_packages,
                settings.auto_incdirs,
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
    "RtlTarget",
    "SourceList",
    "sort_packages",
    "source_list",
    "testbench_sources",
]
