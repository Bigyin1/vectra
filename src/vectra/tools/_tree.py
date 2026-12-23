"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from collections.abc import Iterable

from rich.text import Text
from rich.tree import Tree

from .._internal.conan.types import NativeGraph, NativePackage, resolved_options
from .._internal.packages.records import Ref


def _package_label(package: NativePackage, *, style: str = "") -> Text:
    label = Text(str(package.ref), style=style)
    if options := resolved_options(package):
        values = ", ".join(f"{name}={value}" for name, value in sorted(options.items()))
        label.append(f" [{values}]", style="dim")
    return label


def dependency_tree(graph: NativeGraph) -> Tree:
    """Render Conan's direct host edges and expand each subtree once."""
    expanded: dict[str, bool] = {}
    editable = {node.ref for node in graph.nodes if node.recipe == "Editable"}
    consumer = graph.root.conanfile
    root = Tree(_package_label(consumer, style="bold"), guide_style="dim")

    def add_children(branch: Tree, children: Iterable[NativePackage]) -> None:
        for package in sorted(children, key=lambda child: Ref(str(child.ref))):
            ref = package.ref.repr_notime()
            label = _package_label(package)
            if package.ref in editable:
                label.append(" (editable)", style="dim")
            if ref in expanded:
                if expanded[ref]:
                    label.append(" (*)", style="dim")
                branch.add(label)
                continue
            direct = tuple(package.dependencies.direct_host.values())
            expanded[ref] = bool(direct)
            add_children(branch.add(label), direct)

    add_children(root, consumer.dependencies.direct_host.values())
    return root
