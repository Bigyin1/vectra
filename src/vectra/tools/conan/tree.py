"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.text import Text
from rich.tree import Tree

from ..._internal.packages.history import ROOT
from ...api.catalog import Catalog
from ..common.context import catalog_for_context, command_errors
from ..common.options import RecipeOption

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..._internal.packages.history import PinSources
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
    if item is not None and item.group:
        label.append(f" [group={item.group}]", style="dim")
    if options := graph.options(ref):
        values = ", ".join(f"{name}={value}" for name, value in sorted(options.items()))
        label.append(f" [{values}]", style="dim")
    return label


def dependency_tree(graph: Graph, *, explain_pins: bool = False) -> Tree:
    """Show resolved package options and expand each subtree once."""
    inputs = graph._declarations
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
    _add_pins(root, graph, explain=explain_pins)
    return root


def _add_pins(root: Tree, graph: Graph, *, explain: bool) -> None:
    pins = graph._selected_pins() if explain else graph._inherited_pins()
    if not pins:
        return
    title = "Pinned dependencies" if explain else "Inherited pins"
    section = root.add(Text(title, style="bold"))
    for selection in pins:
        ref = selection.pin.ref.without_revision()
        if explain:
            _explain_pin(section.add(Text(str(ref))), selection.steps)
        else:
            parents = (key.partition("#")[0] for key in selection.root.via)
            section.add(Text(f"{ref} via {', '.join(parents)}"))


def _explain_pin(root: Tree, steps: PinSources) -> None:
    """Expand each published declaration once, even when multiple stages inherit it."""
    expanded: set[str] = set()

    def expand(branch: Tree, key: str) -> None:
        step = steps.get(key)
        if step is None:
            branch.add(Text("Earlier history unavailable", style="dim"))
            return
        if step.declared:
            branch.add(Text("[declared here]", style="cyan"))
        for parent in step.via:
            label = Text(parent.partition("#")[0])
            if parent in expanded:
                label.append(" (*)", style="dim")
                branch.add(label)
                continue
            expanded.add(parent)
            expand(branch.add(label), parent)

    expand(root, ROOT)


def add_tree_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``tree`` to show the recipe's resolved Conan dependencies."""

    @app.command()
    def tree(
        ctx: typer.Context,
        *,
        path: RecipeOption = Path("conanfile.py"),
        dev: bool = False,
        explain_pins: bool = typer.Option(
            False, "--explain-pins", help="Trace pin declarations through build inputs."
        ),
    ) -> None:
        """Show the dependency tree. (*) marks a subtree shown above."""
        with command_errors():
            catalog = catalog_factory(ctx)
            graph = catalog.read_recipe(path)._resolve(catalog, dev=dev)
            Console().print(dependency_tree(graph, explain_pins=explain_pins), soft_wrap=True)
