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
from vectra_rtl.providers import RtlProvider, RtlResolver
from vectra_rtl.recipes import RtlModelsRecipe

from ..metadata import rtl_metadata
from ..model import BuildContext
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
    omitted: tuple[Ref, ...]
    blackboxes: tuple[str, ...]


def prepare_graph(  # noqa: PLR0913 - Catalog and context have different entry points.
    catalog: Catalog | Context,
    project: PackageRecipe | Package | Ref | None,
    *,
    context: BuildContext,
    config: VectraConfig | None,
    lockfile: Path | None,
    resolver: RtlResolver,
    target: str | None,
) -> RtlGraph:
    """Reuse the active tool graph, or prepare a working or published project."""
    if isinstance(catalog, Context):
        graph, recipe = _active_project(catalog, project)
    else:
        graph, recipe = _resolve_project(
            catalog, project, context=context, config=config, lockfile=lockfile
        )
    return _collect(graph, recipe, resolver, target)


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
    graph: Graph, recipe: PackageRecipe | None, resolver: RtlResolver, target: str | None
) -> RtlGraph:
    log.info("Collecting RTL sources for %s (target %s)", graph.root_ref, target or "default")
    if recipe is None:
        check_rtl_schema(graph, graph.record)
    dependencies = _rtl_dependencies(graph, resolver)
    packages = dependencies.topological()
    omitted = {p.ref: p for p in packages if resolver.select and not resolver.select(p)}
    blackboxes = tuple(
        name
        for item in omitted.values()
        if resolver.blackboxes
        for name in resolver.blackboxes(item)
    )
    components = _components(graph, recipe, resolver, packages, omitted=omitted)
    root = replace(components[graph.root_ref], target=target)
    components[graph.root_ref] = root
    if targets := root.configuration.definition.dependency_targets:
        _validate_root_targets(graph, tuple(p.ref for p in packages), resolver, targets)
    return RtlGraph(
        root_ref=graph.root_ref,
        components=components,
        children=_rtl_children(graph.root_ref, dependencies),
        options={ref: graph.options(ref) for ref in components},
        omitted=tuple(omitted),
        blackboxes=blackboxes,
    )


def _validate_providers(graph: Graph, providers: Mapping[Ref, RtlProvider | None]) -> None:
    for ref, provider in providers.items():
        if provider is None:
            check_rtl_schema(graph, graph.info(ref))


def _components(
    graph: Graph,
    recipe: PackageRecipe | None,
    resolver: RtlResolver,
    packages: tuple[Package, ...],
    *,
    omitted: Mapping[Ref, Package],
) -> dict[Ref, ComponentSources]:
    providers = {p.ref: resolver.provider(p) for p in packages if p.ref not in omitted}
    _validate_providers(graph, providers)
    log.debug("Selected %d RTL dependencies, omitted %d", len(providers), len(omitted))
    requested = tuple(providers) if recipe else (*providers, graph.root_ref)
    records = {r.ref: r for r in graph.get(requested, with_sources=True)} if requested else {}
    components = {}
    for package in packages:
        ref = package.ref
        if ref in omitted:
            # Keep the node for target propagation without loading its files.
            components[ref] = ComponentSources.empty(ref)
        elif (provider := providers[ref]) is not None:
            components[ref] = ComponentSources.external(Package(records[ref]), provider)
        else:
            components[ref] = declared_sources(graph, records[ref])
    if recipe is None:
        components[graph.root_ref] = declared_sources(graph, records[graph.root_ref])
    else:
        components[graph.root_ref] = working_sources(recipe)

    return components


def check_rtl_schema(graph: Graph, record: Record) -> None:
    """Check the selected reader. Other formats can also expose an RTL manifest."""
    contract = graph.reader(record.ref).interface_type(RtlSources.id) or RtlSources
    contract.check_interface(record)


def _rtl_dependencies(graph: Graph, resolver: RtlResolver) -> DependencyGraph:
    def stop(package: Package) -> bool:
        if not resolver.supports(package):
            return True
        return resolver.stop_at is not None and resolver.stop_at(package)

    return Dependencies(graph, scope="runtime").graph(select=resolver.supports, stop_at=stop)


def _rtl_children(root: Ref, graph: DependencyGraph) -> dict[Ref, dict[str, Ref]]:
    def children(package: Package | None) -> dict[str, Ref]:
        return {child.ref.package_name: child.ref for child in graph.dependencies(package)}

    return {root: children(None), **{item.ref: children(item) for item in graph.topological()}}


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
    if record.is_editable and recipe is not None:
        from_checkout = recipe.track_sources
    metadata = rtl_metadata(record)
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
        metadata.top if metadata else None,
        auto_incdirs=manifest.auto_incdirs if "auto_incdirs" in manifest.model_fields_set else None,
    )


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
    graph: Graph, refs: tuple[Ref, ...], resolver: RtlResolver, targets: Mapping[str, str]
) -> None:
    unknown = targets.keys() - {ref.package_name for ref in refs}
    if unknown and resolver.stop_at is not None:
        all_rtl = _rtl_dependencies(graph, replace(resolver, stop_at=None))
        unknown.difference_update(item.ref.package_name for item in all_rtl.topological())
    if unknown:
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown RTL dependencies of {graph.root_ref}: {names}")
