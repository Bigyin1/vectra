"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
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
    from ..config import RtlOptions
    from ..packages.catalog import Catalog


def source_list(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    context: BuildContext = _DEFAULT_CONTEXT,
    exclude_macros: bool = False,
    config: RtlOptions | None = None,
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
    Explicit ``config`` fields override the root source manifest.
    """
    from .resolution.resolver import resolve_sources

    with _source_timing():
        return resolve_sources(
            catalog,
            project,
            top,
            target,
            context=context,
            exclude_macros=exclude_macros,
            config=config,
            lockfile=lockfile,
            input_name=input_name,
            dev=dev,
        )


def testbench_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    target: str = RtlTarget.SIM,
    context: BuildContext = _DEFAULT_CONTEXT,
    config: RtlOptions | None = None,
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
def _source_timing() -> Iterator[None]:
    log = logging.getLogger(__name__)
    start = perf_counter()
    try:
        yield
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
