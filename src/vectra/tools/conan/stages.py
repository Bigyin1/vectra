"""Flow-configured branch inspection and explicit lock creation."""

from collections.abc import Callable, Mapping
from pathlib import Path

import typer
from rich.console import Console
from rich.text import Text
from rich.tree import Tree

from ..._internal.stages import ComponentStages
from ..._internal.stages.lock import stage_ref
from ..._internal.stages.resolver import StageResolver
from ..._internal.stages.selection import StagePlan
from ...api.catalog import Catalog
from ...api.errors import InvalidPackage
from ...api.recipes import ComponentRecipe
from ..common.context import catalog_for_context, command_errors
from ..common.options import RecipeOption


def _tree(catalog: Catalog, plan: StagePlan, component: str, *, verbose: bool) -> Tree:
    request = plan.components.get(component)
    if request is None:
        raise InvalidPackage(f"Unknown component {component}")
    lock = StageResolver(catalog, request).freeze(plan.locked().get(component), update=False)
    tree = Tree(Text(str(request.primary)))
    _branches(tree, catalog, request, lock.pins().stages, verbose=verbose)
    for name, binary in lock.stages.items():
        if binary is None:
            tree.add(Text(f"{name} (unavailable in snapshot)"))
    return tree


def _branches(
    tree: Tree,
    catalog: Catalog,
    request: ComponentStages,
    selected: Mapping[str, str],
    *,
    verbose: bool,
) -> None:
    for stage in request.packages:
        for ref, pins, reason in StageResolver(catalog, request).candidates(stage):
            if pins is None and verbose:
                tree.add(Text(f"{ref}: {reason}"))
            if pins is None:
                continue
            binary = pins.stages[stage]
            label = binary if verbose else f"{stage}/{ref.version}"
            mark = " ✓" if selected.get(stage) == binary else ""
            node = tree.add(Text(label + mark))
            _history(node, pins.stages, stage, verbose=verbose)


def _history(node: Tree, pins: Mapping[str, str], stage: str, *, verbose: bool) -> None:
    for name, upstream in pins.items():
        if name != stage:
            node.add(Text(upstream if verbose else f"{name}/{stage_ref(upstream).version}"))


def _component_recipe(_ctx: typer.Context, catalog: Catalog, path: Path) -> ComponentRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, ComponentRecipe):
        raise InvalidPackage(f"{path} must inherit from ComponentRecipe")
    return recipe


def add_stage_commands(
    app: typer.Typer,
    *,
    recipe_factory: Callable[[typer.Context, Catalog, Path], ComponentRecipe] = _component_recipe,
    catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context,
) -> None:
    """Register stage-lock and stages for a flow-defined primary recipe."""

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
            recipe = recipe_factory(ctx, catalog, path)
            typer.echo(
                recipe.lock_components(catalog, update=update, refresh=refresh, component=component)
            )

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
            plan = catalog.context(recipe_factory(ctx, catalog, path))._stage_plan
            Console().print(_tree(catalog, plan, component, verbose=verbose), soft_wrap=True)
