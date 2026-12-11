"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from rich.tree import Tree

if TYPE_CHECKING:
    from .._internal.dependency_graph import Graph
    from ..api.records import Record, Ref


def _package_label(graph: Graph, ref: Ref, *, style: str = "") -> Text:
    label = Text(str(ref.without_revision()), style=style)
    if options := graph.options(ref):
        values = ", ".join(f"{name}={value}" for name, value in sorted(options.items()))
        label.append(f" [{values}]", style="dim")
    return label


def dependency_tree(graph: Graph) -> Tree:
    """Show resolved package options and expand each subtree once."""
    expanded: dict[Ref, bool] = {}
    root = Tree(_package_label(graph, graph.root_ref, style="bold"), guide_style="dim")

    def add_children(branch: Tree, dependencies: tuple[Record, ...]) -> None:
        for record in dependencies:
            ref = record.ref
            label = _package_label(graph, ref)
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
    return root
