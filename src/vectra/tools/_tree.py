"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from rich.tree import Tree

if TYPE_CHECKING:
    from .._internal.dependency_graph import Graph
    from ..api.records import Record, Ref


def dependency_tree(graph: Graph) -> Tree:
    """Expand each resolved node once and mark references to repeated subtrees."""
    expanded: dict[Ref, bool] = {}
    root = Tree(Text(str(graph.root_ref.without_revision()), style="bold"), guide_style="dim")

    def add_children(branch: Tree, dependencies: tuple[Record, ...]) -> None:
        for record in dependencies:
            ref = record.ref
            label = Text(str(ref.without_revision()))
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
