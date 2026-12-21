"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.text import Text
from rich.tree import Tree

from ...api.catalog import Catalog
from ..common.context import catalog_for_context, command_errors
from ..common.options import RecipeOption

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ...api.recipes import Input
    from ...api.records import Record, Ref


def _package_label(graph: Graph, ref: Ref, *, style: str = "", item: Input | None = None) -> Text:
    label = Text(str(ref.without_revision()), style=style)
    if item is not None:
        traits: list[str] = [item.scope]
        if item.pin:
            traits.append("pinned")
        if item.scope == "dev" and not graph.dev:
            traits.append("constraint only")
        label.append(f" [{', '.join(traits)}]", style="cyan")
    if options := graph.options(ref):
        values = ", ".join(f"{name}={value}" for name, value in sorted(options.items()))
        label.append(f" [{values}]", style="dim")
    return label


def dependency_tree(graph: Graph) -> Tree:
    """Show resolved package options and expand each subtree once."""
    inputs = getattr(graph.loaded_recipe(graph.root_ref), "_inputs", {})
    expanded: dict[Ref, bool] = {}
    root = Tree(_package_label(graph, graph.root_ref, style="bold"), guide_style="dim")

    def add_children(branch: Tree, dependencies: tuple[Record, ...]) -> None:
        for record in dependencies:
            ref = record.ref
            item = inputs.get(ref.package_name) if branch is root else None
            label = _package_label(graph, ref, item=item)
            if record.is_editable:
                label.append(" (editable)", style="dim")
            if ref in expanded:
                if expanded[ref]:
                    label.append(" (*)", style="dim")
                branch.add(label)
                continue
            children = graph.dependencies(ref)
            expanded[ref] = bool(children)
            add_children(branch.add(label), children)

    add_children(root, graph.dependencies())
    _add_inherited_pins(root, graph)
    return root


def _add_inherited_pins(root: Tree, graph: Graph) -> None:
    pins = graph._inherited_pins()
    if not pins:
        return
    section = root.add(Text("Inherited pins", style="bold"))
    for selection in pins:
        section.add(Text(f"{selection.pin.ref.without_revision()} via {selection.source}"))


def add_tree_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``tree`` to show the recipe's resolved Conan dependencies."""

    @app.command()
    def tree(
        ctx: typer.Context, *, path: RecipeOption = Path("conanfile.py"), dev: bool = False
    ) -> None:
        """Show the dependency tree. (*) marks a subtree shown above."""
        with command_errors():
            catalog = catalog_factory(ctx)
            graph = catalog.read_recipe(path)._resolve(catalog, dev=dev)
            Console().print(dependency_tree(graph), soft_wrap=True)
