"""Describe the selected Conan graph for terminal and editor clients."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from rich.text import Text
from rich.tree import Tree

from .._internal.conan.graph import host_inputs, input_scope
from .._internal.conan.types import NativeGraph, NativePackage, NativeRequirement, resolved_options
from .._internal.packages.recipe import published_artifacts
from .._internal.packages.records import ArtifactRoles
from ..api import PackageRecipe


@dataclass
class PackageNode:
    ref: str
    options: dict[str, str]
    scope: str | None = None
    editable: bool = False
    kind: str | None = None
    repeated: bool = False
    artifacts: ArtifactRoles = field(default_factory=dict)
    children: list[PackageNode] = field(default_factory=list)

    def render(self) -> Tree:
        label = Text(self.ref.partition("#")[0], style="bold" if self.scope is None else "")
        if self.options:
            values = ", ".join(f"{key}={value}" for key, value in sorted(self.options.items()))
            label.append(f" [{values}]", style="dim")
        if self.editable:
            label.append(" (editable)", style="dim")
        if self.scope:
            label.append(f" [{self.scope}]", style="dim")
        if self.repeated:
            label.append(" (*)", style="dim")
        tree = Tree(label, guide_style="dim")
        tree.children.extend(child.render() for child in self.children)
        return tree


def dependency_tree(graph: NativeGraph, *, include_artifacts: bool = False) -> PackageNode:
    """Expand each shared subtree once without loading package contents."""
    expanded: dict[str, bool] = {}
    editable = {node.ref for node in graph.nodes if node.recipe == "Editable"}
    kinds = {
        node.ref: node.conanfile.component_kind
        for node in graph.nodes
        if isinstance(node.conanfile, PackageRecipe)
    }
    consumer = graph.root.conanfile
    root = PackageNode(str(consumer.ref), resolved_options(consumer), kind=kinds.get(consumer.ref))

    def add_children(
        branch: PackageNode, children: Iterable[tuple[NativeRequirement, NativePackage]]
    ) -> None:
        for edge, package in sorted(children, key=lambda pair: str(pair[1].ref)):
            ref = package.ref.repr_notime()
            node = PackageNode(
                ref,
                resolved_options(package),
                scope=input_scope(edge),
                editable=package.ref in editable,
                kind=kinds.get(package.ref),
            )
            branch.children.append(node)
            if include_artifacts and not node.editable and package.ref in kinds:
                node.artifacts = published_artifacts((package.conan_data or {}).get("vectra"))
            if edge.build:
                continue
            if ref in expanded:
                node.repeated = expanded[ref]
                continue
            direct = tuple(host_inputs(package, direct=True, public_only=True).items())
            expanded[ref] = bool(direct)
            add_children(node, direct)

    inputs = host_inputs(consumer, direct=True)
    add_children(root, [*inputs.items(), *consumer.dependencies.direct_build.items()])
    return root
