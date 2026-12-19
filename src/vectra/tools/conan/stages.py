"""Flow-configured branch inspection and explicit lock creation."""

from collections.abc import Callable, Mapping
from pathlib import Path

import typer
from rich.console import Console
from rich.text import Text
from rich.tree import Tree

from ..._internal.stages import LockedStages
from ..._internal.stages.lock import stage_ref
from ..._internal.stages.resolver import StageResolver
from ...api.catalog import Catalog
from ...api.errors import InvalidPackage
from ...api.recipes import StageRecipe
from ..common.context import catalog_for_context, command_errors
from ..common.options import RecipeOption


def _selected(
    resolver: StageResolver, locked: LockedStages | None, declared: set[str], *, verbose: bool
) -> Tree:
    pins = resolver.resolve(locked)
    source = "components.lock" if locked is not None else "live selection"
    tree = Tree(Text(f"{pins.primary} ({source})"))
    if verbose:
        tree.add(Text(f"package_id: {pins.package_id}"))
    reasons = {
        stage: f"requested {version}" if stage in declared else "default final, latest"
        for stage, version in resolver.request.results.items()
    }
    for stage in pins.stages:
        reasons.setdefault(stage, "predecessor")
    for stage, reason in reasons.items():
        binary = pins.stages.get(stage)
        if binary is None:
            state = "pending in components.lock" if locked is not None else "unavailable"
            tree.add(Text(f"{stage} ({reason}, {state})"))
        else:
            label = f"{stage}: {binary}" if verbose else f"{stage}/{stage_ref(binary).version}"
            tree.add(Text(f"{label} ({reason})"))
    return tree


def _tree(resolver: StageResolver, locked: LockedStages | None, *, verbose: bool) -> Tree:
    request = resolver.request
    lock = resolver.freeze(locked, update=False)
    tree = Tree(Text(str(request.primary)))
    _branches(tree, resolver, lock.pins().stages, verbose=verbose)
    for name, binary in lock.stages.items():
        if binary is None:
            tree.add(Text(f"{name} (unavailable in snapshot)"))
    return tree


def _branches(
    tree: Tree,
    resolver: StageResolver,
    selected: Mapping[str, str],
    *,
    verbose: bool,
) -> None:
    for stage in resolver.request.packages:
        for ref, pins, reason in resolver.candidates(stage):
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


def _primary_recipe(_ctx: typer.Context, catalog: Catalog, path: Path) -> StageRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, StageRecipe) or not recipe.is_primary:
        raise InvalidPackage(f"{path} must declare a primary stage")
    return recipe


def add_stage_commands(
    app: typer.Typer,
    *,
    recipe_factory: Callable[[typer.Context, Catalog, Path], StageRecipe] = _primary_recipe,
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
        selected: bool = typer.Option(
            False, "--selected", help="Show only the chosen results and why they were selected."
        ),
    ) -> None:
        """Inspect published stage histories and the selected branch."""
        with command_errors():
            catalog = catalog_factory(ctx)
            recipe = recipe_factory(ctx, catalog, path)
            plan = catalog.context(recipe)._stage_plan
            resolver = StageResolver(catalog, plan.request(component))
            locked = plan.locked().get(component)
            if selected:
                declared = {stage.name for stage in recipe.component_results.get(component, {})}
                tree = _selected(resolver, locked, declared, verbose=verbose)
            else:
                tree = _tree(resolver, locked, verbose=verbose)
            Console().print(tree, soft_wrap=True)
