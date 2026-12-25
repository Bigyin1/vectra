"""Build RTL source lists from working recipes and published packages."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ..log_sections import section
from ..packages.records import Ref
from .model import BuildContext, SourceList

log = logging.getLogger(__name__)
_DEFAULT_CONTEXT = BuildContext()

if TYPE_CHECKING:
    from ...api import PackageRecipe
    from ..packages.catalog import Catalog
    from .sources.manifest import RtlOptions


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

    Set input_name to select an RTL dependency with the consumer's Conan options.
    Working recipes require their checked-in lockfile. Omit the target only if
    the root declares exactly one. Dependencies must declare the requested
    target. Simulation requests verif unless explicitly overridden.
    An explicit top overrides the suggested tops.

    With ``exclude_macros``, macro branches contribute their exact references.
    Shared inputs reachable along another branch still contribute files.
    Tops come only from an explicit argument or the selected target.
    By default, sort packages within each File Set.
    Set ``sort_packages`` to ``false`` in the root config to keep the declared order.
    Explicit ``config`` fields override the root source manifest.
    """
    # Keep importing this entry point independent of Conan and Pydantic.
    from .resolution.assemble import assemble
    from .resolution.packages import resolve_source_root
    from .resolution.targets import select_packages

    with _source_timing():
        graph, ref, root = resolve_source_root(
            catalog, project, target=target, input_name=input_name, dev=dev, lockfile=lockfile
        )
        manifest = root.manifest
        if config is not None:
            manifest = manifest.model_copy(update=config.model_dump(exclude_unset=True))
        root = replace(root, manifest=manifest, fixed_top=top)
        log.debug(
            "RTL resolution: sort_packages=%s auto_incdirs=%s",
            manifest.sort_packages,
            manifest.auto_incdirs,
        )
        log.debug("RTL build context for %s: %s", ref, dict(context))
        with section(log, "Resolve RTL components for %s", ref):
            selections, macros = select_packages(graph, ref, root, exclude_macros=exclude_macros)
            sources = assemble(graph, ref, selections, macros, context=context)
        log.info(
            "Collected RTL inputs (files=%d, include directories=%d, Verilog libraries=%d)",
            len(sources.files),
            len(sources.incdirs),
            len(sources.vlibs),
        )
        if sources.tops:
            log.info("Selected RTL tops: %s", ", ".join(sources.tops))
        return sources


@contextmanager
def _source_timing() -> Iterator[None]:
    start = perf_counter()
    try:
        yield
    except Exception:
        log.info("RTL resolution stopped after %.1f ms", (perf_counter() - start) * 1000)
        raise
    log.info("RTL inputs prepared in %.1f ms", (perf_counter() - start) * 1000)
