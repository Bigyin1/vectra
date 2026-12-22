"""Translate one Conan resolution into the inputs used by RTL target selection."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref
from vectra.api.runtime import Context, Interface, Package
from vectra.api.runtime.dependencies import DependencyGraph
from vectra_rtl.context import RtlContext
from vectra_rtl.providers import RtlProvider, RtlResolver, RtlSelection

from ..model import BuildContext, RtlInputs
from .manifest import ManifestProvider

if TYPE_CHECKING:
    from typing import Any

    from vectra.api.catalog import Catalog

log = logging.getLogger("vectra." + __name__)


@dataclass(frozen=True)
class BoundProvider:
    provider: RtlProvider[Any]
    model: Interface

    def inputs(self, selection: RtlSelection, context: BuildContext) -> RtlInputs:
        inputs = self.provider.sources(self.model, target=selection.name, context=context)
        if selection.fixed_top:
            return replace(inputs, tops=(selection.fixed_top,))
        return inputs


@dataclass(frozen=True)
class RtlGraph:
    """Providers in dependency order. A transparent node only forwards requests."""

    root_ref: Ref
    components: Mapping[Ref, BoundProvider | None]
    children: Mapping[Ref, Mapping[str, Ref]]
    omitted: tuple[Ref, ...]
    blackboxes: tuple[str, ...]
    context: BuildContext

    def select(self, ref: Ref, target: str) -> RtlSelection:
        node = self.components[ref]
        if node is None:
            return RtlSelection(target, target)
        return node.provider.select_target(node.model, target=target, context=self.context)


def project_context(
    catalog: Catalog | Context,
    project: PackageRecipe | Package | Ref | None,
    *,
    context: BuildContext,
    config: VectraConfig | None,
    lockfile: Path | None,
) -> Context:
    """Reuse the active tool graph, or prepare a working or published project."""
    if isinstance(catalog, Context):
        return catalog.for_package(project) if isinstance(project, (Package, Ref)) else catalog
    if project is None:
        raise InvalidPackage("Specify an RTL project")
    if isinstance(project, (Ref, Package)):
        return catalog.context(project, lockfile=lockfile)
    if lockfile is not None:
        raise InvalidPackage("A working recipe uses its own lockfile")
    if issubclass(project.context_type, RtlContext):
        return catalog.prepare(
            project, build_context=context, config=config or VectraConfig()
        ).context
    return catalog.prepare(project).context


def prepare_graph(ctx: Context, resolver: RtlResolver, context: BuildContext) -> RtlGraph:
    dependencies = _rtl_dependencies(ctx, resolver)
    components: dict[Ref, BoundProvider | None] = {}
    omitted = []
    blackboxes: list[str] = []
    for package in dependencies.topological():
        if not resolver.supports(package):
            components[package.ref] = None
        elif resolver.select and not resolver.select(package):
            components[package.ref] = None
            omitted.append(package.ref)
            if resolver.blackboxes:
                blackboxes.extend(resolver.blackboxes(package))
        else:
            components[package.ref] = _bind(ctx, package, resolver, context)
    components[ctx.ref] = _bind(ctx, ctx.package, resolver, context)
    _fetch_inputs(ctx, components)
    return RtlGraph(
        ctx.ref,
        components,
        _rtl_children(ctx.ref, dependencies),
        tuple(omitted),
        tuple(blackboxes),
        context,
    )


def _bind(
    ctx: Context, package: Package, resolver: RtlResolver, context: BuildContext
) -> BoundProvider:
    provider = resolver.provider(package, context) or ManifestProvider(ctx, package)
    return BoundProvider(provider, package.interface(provider.interface))


def _fetch_inputs(ctx: Context, components: Mapping[Ref, BoundProvider | None]) -> None:
    models, checkouts = [], []
    for node in components.values():
        if node is None or node.provider.metadata_only:
            continue
        models.append(node.model)
        if node.provider.needs_checkout(node.model):
            checkouts.append(node.model)
    log.debug("Selected %d RTL packages for materialization", len(models))
    ctx.materialize(models, sources=checkouts)


def _rtl_dependencies(ctx: Context, resolver: RtlResolver) -> DependencyGraph:
    def visible(package: Package) -> bool:
        return resolver.supports(package) or bool(
            resolver.traverse_unknown and resolver.traverse_unknown(package)
        )

    def stop(package: Package) -> bool:
        return not visible(package) or bool(resolver.stop_at and resolver.stop_at(package))

    return ctx.dependencies.graph(select=visible, stop_at=stop, metadata_only=True)


def _rtl_children(root: Ref, graph: DependencyGraph) -> dict[Ref, dict[str, Ref]]:
    def children(package: Package | None) -> dict[str, Ref]:
        return {child.ref.package_name: child.ref for child in graph.dependencies(package)}

    return {root: children(None), **{item.ref: children(item) for item in graph.topological()}}


def validate_root_targets(
    ctx: Context, refs: tuple[Ref, ...], resolver: RtlResolver, targets: Mapping[str, str]
) -> None:
    unknown = targets.keys() - {ref.package_name for ref in refs if ref != ctx.ref}
    if unknown and resolver.stop_at is not None:
        all_rtl = _rtl_dependencies(ctx, replace(resolver, stop_at=None))
        unknown.difference_update(item.ref.package_name for item in all_rtl.topological())
    if unknown:
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown RTL dependencies of {ctx.ref}: {names}")
