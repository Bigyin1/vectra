"""Translate one Conan resolution into the inputs used by RTL target selection."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.catalog import Graph
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import Context, Package
from vectra.api.runtime.dependencies import Dependencies, DependencyGraph
from vectra_rtl.context import RtlContext
from vectra_rtl.packages import RtlSources
from vectra_rtl.recipes import RtlModelsRecipe

from ...filters import has_rtl_inputs, is_macro_package, rtl_kind_of
from ..metadata import is_rtl_model_package, rtl_metadata
from ..model import BuildContext, MacroInput
from ..sources.manifest import SourcesManifest
from ..sources.paths import HDL_SUFFIXES, PACKAGED_SOURCES_MANIFEST
from .component import ComponentSources

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog

log = logging.getLogger("vectra." + __name__)


@dataclass(frozen=True)
class RtlGraph:
    """Selected RTL inputs in dependency order, with the project last."""

    root_ref: Ref
    components: Mapping[Ref, ComponentSources]
    children: Mapping[Ref, Mapping[str, Ref]]
    options: Mapping[Ref, Mapping[str, str]]
    macros: tuple[Ref, ...]
    macro_inputs: Mapping[Ref, MacroInput]
    macro_names: tuple[str, ...]


def prepare_graph(  # noqa: PLR0913 - Catalog and context have different entry points.
    catalog: Catalog | Context,
    project: PackageRecipe | Package | Ref | None,
    *,
    context: BuildContext,
    config: VectraConfig | None,
    lockfile: Path | None,
    exclude_macros: bool,
    target: str | None,
) -> RtlGraph:
    """Reuse the active tool graph, or prepare a working or published project."""
    if isinstance(catalog, Context):
        graph, recipe = _active_project(catalog, project)
    else:
        graph, recipe = _resolve_project(
            catalog, project, context=context, config=config, lockfile=lockfile
        )
    return _collect(graph, recipe, exclude_macros, target)


def _active_project(
    ctx: Context, project: PackageRecipe | Package | Ref | None
) -> tuple[Graph, PackageRecipe | None]:
    graph = Graph.from_context(ctx)
    if isinstance(project, Package):
        return graph.for_package(project), None
    recipe = graph.loaded_recipe(ctx.ref)
    if not isinstance(recipe, PackageRecipe):
        raise InvalidPackage(f"Expected a working RTL recipe for {ctx.ref}")
    return graph, recipe


def _resolve_project(
    catalog: Catalog,
    project: PackageRecipe | Package | Ref | None,
    *,
    context: BuildContext,
    config: VectraConfig | None,
    lockfile: Path | None,
) -> tuple[Graph, PackageRecipe | None]:
    if project is None:
        raise InvalidPackage("Specify an RTL project")
    if isinstance(project, (Ref, Package)):
        return catalog.resolve(project, lockfile=lockfile), None
    if lockfile is not None:
        raise InvalidPackage("A working recipe uses its own lockfile")
    if issubclass(project.context_type, RtlContext):
        execution = catalog.prepare(project, build_context=context, config=config or VectraConfig())
    else:
        execution = catalog.prepare(project)
    return Graph.from_context(execution.context), project


def _collect(
    graph: Graph, recipe: PackageRecipe | None, exclude_macros: bool, target: str | None
) -> RtlGraph:
    log.info("Collecting RTL sources for %s (target %s)", graph.root_ref, target or "default")
    if recipe is None:
        check_rtl_schema(graph, graph.record)
    dependencies = rtl_dependencies(graph, exclude_macros=exclude_macros)
    macros = tuple(item.ref for item in dependencies.topological() if is_macro_package(item))
    skipped = set(macros) if exclude_macros else set()
    refs = tuple(item.ref for item in dependencies.topological() if item.ref not in skipped)
    log.debug("Selected %d RTL dependencies (exclude macros: %s)", len(refs), exclude_macros)
    selected = refs if recipe else (*refs, graph.root_ref)
    components = {
        record.ref: declared_sources(graph, record)
        for record in graph.get(selected, with_sources=True)
    }
    if recipe:
        components[graph.root_ref] = working_sources(recipe)

    root = replace(components[graph.root_ref], target=target)
    components[graph.root_ref] = root
    if targets := root.configuration.definition.dependency_targets:
        _validate_root_targets(graph, refs, exclude_macros, targets)
    return RtlGraph(
        root_ref=graph.root_ref,
        components=components,
        children=_rtl_children(graph.root_ref, dependencies),
        options={ref: graph.options(ref) for ref in components},
        macros=macros,
        macro_inputs=macro_dependencies(graph, macros) if exclude_macros else {},
        macro_names=_macro_blackboxes(graph, macros) if exclude_macros else (),
    )


def check_rtl_schema(graph: Graph, record: Record) -> None:
    """Check the selected reader. Other formats can also expose an RTL manifest."""
    contract = graph.reader(record.ref).interface_type(RtlSources.id) or RtlSources
    contract.check_interface(record)
    if rtl_kind_of(record) is None:
        raise InvalidPackage(f"{record.ref} is not an RTL source package")


def macro_dependencies(graph: Graph, refs: tuple[Ref, ...]) -> dict[Ref, MacroInput]:
    result = {}
    for ref in refs:
        info = graph.info(ref)
        kind = rtl_kind_of(info)
        if kind is None or not is_macro_package(info):
            raise InvalidPackage(f"Expected a physical component for {ref}")
        result[ref] = MacroInput(kind, graph.package_id(ref))
    return result


def rtl_dependencies(graph: Graph, *, exclude_macros: bool) -> DependencyGraph:
    dependencies = Dependencies(graph, scope="runtime").graph(
        select=has_rtl_inputs,
        stop_at=lambda item: (
            not has_rtl_inputs(item) or (exclude_macros and is_macro_package(item))
        ),
    )
    for item in dependencies.topological():
        check_rtl_schema(graph, graph.info(item.ref))
    return dependencies


def _rtl_children(root: Ref, graph: DependencyGraph) -> dict[Ref, dict[str, Ref]]:
    def children(package: Package | None) -> dict[str, Ref]:
        return {child.ref.package_name: child.ref for child in graph.dependencies(package)}

    return {root: children(None), **{item.ref: children(item) for item in graph.topological()}}


def _macro_blackboxes(graph: Graph, macros: tuple[Ref, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            configuration.top
            for ref in macros
            if (configuration := rtl_metadata(graph.info(ref))) is not None
            and configuration.top is not None
        )
    )


def working_sources(recipe: PackageRecipe) -> ComponentSources:
    models: tuple[Path, ...]
    if recipe.track_sources:
        root = Path(recipe.recipe_folder).resolve()
        manifest, models = SourcesManifest.load(root), ()
    else:
        root, manifest, models = _packaged_sources(recipe.package_ref, recipe.declared_files())
    return ComponentSources(
        root,
        manifest,
        None,
        models,
        recipe.package_ref,
        recipe.source_variables_hook if isinstance(recipe, RtlModelsRecipe) else None,
    )


def declared_sources(graph: Graph, record: Record) -> ComponentSources:
    native_recipe = graph.loaded_recipe(record.ref) if record.is_editable else None
    recipe = native_recipe if isinstance(native_recipe, RtlModelsRecipe) else None
    from_checkout = record.has_source
    if record.is_editable:
        from_checkout = (
            recipe.track_sources if recipe is not None else not is_rtl_model_package(record)
        )
    fixed_top = _published_top(record)
    if not from_checkout:
        root, manifest, models = _packaged_sources(record.ref, record.files)
    else:
        root = graph.recipe_source_directory(record)
        manifest, models = SourcesManifest.load(root), ()
    reader = graph.reader(record.ref)
    contract = reader.interface_type(RtlSources.id)
    hook = getattr(contract, "source_variables_hook", None)
    if hook is None:
        hook = getattr(reader, "source_variables_hook", None)
    return ComponentSources(
        root,
        manifest,
        None,
        models,
        record.ref,
        recipe.source_variables_hook if recipe else hook,
        fixed_top,
        soft_ip=rtl_kind_of(record) == "soft-ip",
        auto_incdirs=manifest.auto_incdirs if "auto_incdirs" in manifest.model_fields_set else None,
    )


def _published_top(record: Record) -> str | None:
    configuration = rtl_metadata(record)
    if not is_macro_package(record):
        return None
    if configuration is None or configuration.top is None:
        raise InvalidPackage(
            f"Hard macro or compiled memory {record.ref} requires a published RTL top"
        )
    return configuration.top


def _packaged_sources(
    ref: Ref,
    files: Mapping[str, Path],
) -> tuple[Path, SourcesManifest, tuple[Path, ...]]:
    if manifest := files.get(PACKAGED_SOURCES_MANIFEST):
        root = manifest.parent.resolve()
        return root, SourcesManifest.load(root, manifest_path=manifest), ()
    models = tuple(
        path.resolve()
        for name, path in files.items()
        if name.startswith("rtl/") and path.suffix.lower() in HDL_SUFFIXES
    )
    if not models:
        raise InvalidPackage(f"RTL component {ref} has no models under rtl/")
    if missing := next((path for path in models if not path.is_file()), None):
        raise InvalidPackage(f"Missing RTL model {missing} for {ref}")
    return models[0].parent, SourcesManifest(), models


def _validate_root_targets(
    graph: Graph, refs: tuple[Ref, ...], exclude_macros: bool, targets: Mapping[str, str]
) -> None:
    unknown = targets.keys() - {ref.package_name for ref in refs}
    if unknown and exclude_macros:
        all_rtl = rtl_dependencies(graph, exclude_macros=False)
        unknown.difference_update(item.ref.package_name for item in all_rtl.topological())
    if unknown:
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown RTL dependencies of {graph.root_ref}: {names}")
