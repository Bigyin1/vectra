"""Render Conan dependencies without loading package contents."""

from __future__ import annotations

from collections.abc import Iterable

from rich.text import Text
from rich.tree import Tree

from .._internal.conan.graph import host_inputs, input_scope
from .._internal.conan.types import NativeGraph, NativePackage, NativeRequirement, resolved_options


def _package_label(package: NativePackage, *, style: str = "", editable: bool = False) -> Text:
    label = Text(str(package.ref), style=style)
    if options := resolved_options(package):
        values = ", ".join(f"{name}={value}" for name, value in sorted(options.items()))
        label.append(f" [{values}]", style="dim")
    if editable:
        label.append(" (editable)", style="dim")
    return label


def dependency_tree(graph: NativeGraph) -> Tree:
    """Render the project inputs and their public dependencies once."""
    expanded: dict[str, bool] = {}
    editable = {node.ref for node in graph.nodes if node.recipe == "Editable"}
    consumer = graph.root.conanfile
    root = Tree(_package_label(consumer, style="bold"), guide_style="dim")

    def add_children(
        branch: Tree, children: Iterable[tuple[NativeRequirement, NativePackage]]
    ) -> None:
        for edge, package in sorted(children, key=lambda pair: str(pair[1].ref)):
            label = _package_label(package, editable=package.ref in editable)
            label.append(f" [{input_scope(edge)}]", style="dim")
            if edge.build:
                branch.add(label)
                continue
            ref = package.ref.repr_notime()
            if ref in expanded:
                if expanded[ref]:
                    label.append(" (*)", style="dim")
                branch.add(label)
                continue
            direct = tuple(host_inputs(package, direct=True, public_only=True).items())
            expanded[ref] = bool(direct)
            add_children(branch.add(label), direct)

    inputs = host_inputs(consumer, direct=True)
    add_children(root, [*inputs.items(), *consumer.dependencies.direct_build.items()])
    return root
