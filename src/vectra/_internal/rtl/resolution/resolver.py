"""Combine the selected components in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import replace
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ...errors import InvalidPackage
from ...log_sections import section
from ...packages.graph import Graph
from ...packages.records import Ref
from ..metadata import has_rtl_inputs
from ..model import BuildContext, SourceLayout, SourceList, SourceOrderBlock
from ..ordering import prepare_inputs
from .component import ComponentSources, declared_sources, working_sources
from .targets import select_components

if TYPE_CHECKING:
    from ....api import PackageRecipe
    from ...config import RtlOptions
    from ...packages.catalog import Catalog

log = logging.getLogger(__name__)


def resolve_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None,
    target: str | None,
    *,
    context: BuildContext,
    exclude_macros: bool,
    config: RtlOptions | None,
    lockfile: Path | None = None,
    input_name: str | None = None,
    dev: bool = False,
) -> SourceList:
    """Resolve the target and collect its inputs in declaration order."""
    graph, ref, root = resolve_source_root(
        catalog, project, target=target, input_name=input_name, dev=dev, lockfile=lockfile
    )
    if config is not None:
        manifest = root.manifest.model_copy(update=config.model_dump(exclude_unset=True))
        root = replace(root, manifest=manifest)
    if top is not None:
        root = replace(root, fixed_top=top)
    return _collect_sources(graph, ref, root, context=context, exclude_macros=exclude_macros)


def _collect_sources(
    graph: Graph,
    ref: Ref,
    root: ComponentSources,
    *,
    context: BuildContext,
    exclude_macros: bool,
) -> SourceList:
    """Collect ordered RTL from an already installed Conan graph."""
    started = perf_counter()
    options = root.manifest
    log.debug(
        "RTL resolution: sort_packages=%s auto_incdirs=%s",
        options.sort_packages,
        options.auto_incdirs,
    )
    log.debug("RTL build context for %s: %s", ref, dict(context))
    with section(log, "Resolve RTL components for %s", ref):
        selections, macros = select_components(graph, ref, root, exclude_macros=exclude_macros)
        blocks = _resolve_components(graph, selections, context)
        sources = _merge_sources(
            ref,
            blocks,
            macros,
            config=options,
            selections=selections,
        )
    log.info(
        "Collected RTL inputs (files=%d, include directories=%d, Verilog libraries=%d) in %.1f ms",
        len(sources.files),
        len(sources.incdirs),
        len(sources.vlibs),
        (perf_counter() - started) * 1000,
    )
    if sources.tops:
        log.info("Selected RTL tops: %s", ", ".join(sources.tops))
    return prepare_inputs(sources, sort_packages=options.sort_packages)


def resolve_source_root(  # noqa: PLR0913 - Same graph and selection options as resolve_sources.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    *,
    input_name: str | None,
    dev: bool,
    target: str | None = None,
    lockfile: Path | None = None,
) -> tuple[Graph, Ref, ComponentSources]:
    """Load the selected RTL manifest before choosing a target or expanding file sets."""
    if isinstance(project, Ref):
        native = catalog._client.install(
            requires=(str(project),),
            lockfile=lockfile,
            update=project.revision is None
            and lockfile is None
            and catalog._client.remote is not None,
        )
        graph = Graph(catalog, native)
    else:
        graph = Graph(
            catalog, catalog.resolve(project, install=True, dev=dev), local=project._package_ref
        )

    if input_name is not None:
        matches = [
            dep.record
            for dep, _, _ in graph.installation_inputs()
            if dep.record.ref.package_name == input_name and has_rtl_inputs(dep.record)
        ]
        if len(matches) != 1:
            raise InvalidPackage(f"Expected one RTL input named {input_name}, found {len(matches)}")
        record = matches[0]
        return graph, record.ref, declared_sources(graph, record, target, is_root=True)
    if isinstance(project, Ref):
        return graph, graph.root_ref, declared_sources(graph, graph.record, target, is_root=True)
    return graph, graph.root_ref, working_sources(project, target)


def _resolve_components(
    graph: Graph,
    selections: Mapping[Ref, ComponentSources],
    context: BuildContext,
) -> dict[Ref, SourceList]:
    resolved = {}
    for ref, selection in selections.items():
        with section(
            log,
            "RTL inputs for %s: target %s, file sets %s",
            ref,
            selection.configuration.name,
            ", ".join(selection.configuration.filesets),
        ):
            resolved[ref] = selection.resolve(ref, graph.options(ref), context)

    return resolved


def _discover_incdirs(selections: Mapping[Ref, ComponentSources], *, default: bool) -> list[Path]:
    directories: list[Path] = []
    for ref, selection in selections.items():
        enabled = default if selection.auto_incdirs is None else selection.auto_incdirs
        if not enabled:
            log.debug("Skipping header discovery for %s (auto_incdirs=false)", ref)
            continue
        start = perf_counter()
        local = selection.paths.header_directories()
        log.debug(
            "Discovered %d header directories under %s in %.1f ms",
            len(local),
            selection.root,
            (perf_counter() - start) * 1000,
        )
        directories.extend(local)
    return directories


def _merge_sources(
    root: Ref,
    resolved: Mapping[Ref, SourceList],
    macros: tuple[Ref, ...],
    *,
    selections: Mapping[Ref, ComponentSources],
    config: RtlOptions,
) -> SourceList:
    blocks = resolved.values()
    discovered = _discover_incdirs(selections, default=config.auto_incdirs)
    blackboxes = (name for block in blocks for name in block.blackboxes)
    # Every explicit search path takes priority over discovered directories.
    explicit = (path for block in blocks for path in block.incdirs)
    files = dict.fromkeys(path for block in blocks for path in block.files)
    libraries = dict.fromkeys(path for block in blocks for path in block.vlibs)
    excluded = dict.fromkeys(
        path
        for block in blocks
        for path in block.excluded_files
        if path not in files and path not in libraries
    )
    return SourceList(
        files=tuple(files),
        target=resolved[root].target,
        context=resolved[root].context,
        incdirs=tuple(dict.fromkeys(chain(explicit, discovered))),
        tools=selections[root].configuration.definition.tools,
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        macros=macros,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        blackbox_incdirs=tuple(
            dict.fromkeys(p for block in blocks for p in block.blackbox_incdirs)
        ),
        blackbox_files=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_files)),
        blackbox_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_vlibs)),
        blackboxes=tuple(dict.fromkeys(blackboxes)),
        excluded_files=tuple(excluded),
        _layout=_source_layout(root, resolved, selections, config),
    )


def _source_layout(
    root: Ref,
    resolved: Mapping[Ref, SourceList],
    selections: Mapping[Ref, ComponentSources],
    config: RtlOptions,
) -> SourceLayout:
    blocks = resolved.values()
    return SourceLayout(
        groups=_merge_source_order(blocks),
        auto_incdirs_overrides={
            str(ref): selection.auto_incdirs
            for ref, selection in selections.items()
            if selection.auto_incdirs is not None and selection.auto_incdirs != config.auto_incdirs
        },
        target_overrides=tuple(
            item for selection in selections.values() for item in selection.overrides
        ),
        library_owners=tuple(
            (path, ref) for ref, block in resolved.items() for path in block.vlibs
        ),
        root=root,
    )


def _merge_source_order(sources: Iterable[SourceList]) -> tuple[SourceOrderBlock, ...]:
    seen: set[Path] = set()
    order = []
    for component in sources:
        for block in component._layout.groups:
            files = tuple(path for path in block.files if path not in seen)
            if files:
                order.append(block if files == block.files else replace(block, files=files))
                seen.update(files)
    return tuple(order)


def _merge_defines(groups: Mapping[Ref, tuple[str, ...]]) -> tuple[str, ...]:
    origins: dict[str, Ref] = {}
    for ref, definitions in groups.items():
        for definition in definitions:
            origins.setdefault(definition, ref)

    variants: dict[str, list[str]] = defaultdict(list)
    for definition in origins:
        variants[definition.partition("=")[0]].append(definition)
    for name, definitions_for_name in variants.items():
        if len(definitions_for_name) > 1:
            details = ", ".join(f"{value!r} ({origins[value]})" for value in definitions_for_name)
            log.warning("Conflicting RTL definitions for %s: %s", name, details)
    return tuple(origins)
