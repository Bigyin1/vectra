"""Flow-configured branch inspection and explicit lock creation."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import typer
from rich.console import Console
from rich.text import Text
from rich.tree import Tree

from ..._internal.packages.selection import StageResolver
from ...api.catalog import Catalog
from ...api.errors import InvalidPackage
from ...api.runtime import RtlContext
from ...api.stages import StagePlan
from ..common.context import catalog_for_context, command_errors, read_rtl_recipe
from ..common.options import RecipeOption


def _tree(catalog: Catalog, plan: StagePlan, component: str, *, verbose: bool) -> Tree:
    request = plan.components.get(component)
    if request is None:
        raise InvalidPackage(f"Unknown component {component}")
    resolver = StageResolver(catalog, request)
    lock = resolver.freeze(plan.locked().get(component), update=False)
    tree = Tree(Text(str(request.primary)))
    _branches(tree, resolver, lock.pins().stages, verbose=verbose)
    for name, binary in lock.stages.items():
        if binary is None:
            tree.add(Text(f"{name} (unavailable in snapshot)"))
    return tree


def _branches(
    tree: Tree, resolver: StageResolver, selected: dict[str, str], *, verbose: bool
) -> None:
    request = resolver.request
    nodes: dict[str, Tree] = {}
    for stage in request.ancestors:
        query = replace(request, final_stage=stage, constraints={})
        view = StageResolver(resolver.catalog, query)
        for ref, pins, reason in view.candidates():
            if pins is None and verbose:
                tree.add(Text(f"{ref}: {reason}"))
            if pins is None:
                continue
            parents = (pins.stages.get(key, "") for key in reversed(tuple(request.ancestors)))
            parent = next((nodes[key] for key in parents if key in nodes), tree)
            binary = pins.stages[stage]
            label = binary if verbose else f"{stage}/{ref.version}"
            mark = " ✓" if selected.get(stage) == binary else ""
            nodes[binary] = parent.add(Text(label + mark))


def _rtl_plan(_ctx: typer.Context, catalog: Catalog, path: Path) -> StagePlan:
    return RtlContext(catalog, read_rtl_recipe(catalog, path)).stage_plan


def add_stage_commands(
    app: typer.Typer,
    *,
    plan_factory: Callable[[typer.Context, Catalog, Path], StagePlan] = _rtl_plan,
    catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context,
) -> None:
    """Register stage-lock and stages for an RTL primary or a custom stage plan."""

    @app.command()
    def stage_lock(
        ctx: typer.Context,
        *,
        path: RecipeOption = Path("conanfile.py"),
        update: bool = False,
        refresh: bool = False,
        component: str | None = None,
    ) -> None:
        """Freeze stage results. --update fills gaps and --refresh reselects all stages."""
        with command_errors():
            catalog = catalog_factory(ctx)
            plan = plan_factory(ctx, catalog, path)
            if plan.path is None:
                raise InvalidPackage("Only a primary recipe can create vectra.lock")
            lock = plan.freeze(catalog, update=update, refresh=refresh, component=component)
            if update or refresh or not plan.path.exists():
                lock.save(plan.path)
            typer.echo(plan.path)

    @app.command()
    def stages(
        ctx: typer.Context,
        component: str,
        *,
        path: RecipeOption = Path("conanfile.py"),
        verbose: bool = False,
    ) -> None:
        """Inspect published stage histories and the selected branch."""
        with command_errors():
            catalog = catalog_factory(ctx)
            plan = plan_factory(ctx, catalog, path)
            Console().print(_tree(catalog, plan, component, verbose=verbose), soft_wrap=True)
