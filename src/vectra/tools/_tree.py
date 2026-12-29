"""Describe the selected Conan graph for terminal and editor clients."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from rich.text import Text
from rich.tree import Tree

from .._internal.conan.graph import host_inputs, input_scope
from .._internal.conan.types import (
    NativeGraph,
    NativeNode,
    NativePackage,
    NativeRequirement,
    resolved_options,
)
from .._internal.packages.artifacts import ArtifactRoles
from .._internal.packages.recipe import read_artifacts
from .._internal.packages.records import package_types
from .._internal.rtl.discovery import local_manifest
from ..api import PackageRecipe


@dataclass
class PackageNode:
    ref: str
    options: dict[str, str]
    scope: str | None = None
    editable: bool = False
    pkg_types: tuple[str, ...] = ()
    has_sources_yaml: bool = False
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


def _node_metadata(node: NativeNode, recipe: PackageRecipe) -> tuple[tuple[str, ...], bool]:
    metadata = (recipe.conan_data or {}).get("vectra")
    if node.recipe != "Editable" and isinstance(metadata, dict):
        return package_types(metadata.get("pkg_types")), metadata.get("has_sources_yaml") is True
    return recipe._package_types, local_manifest(Path(recipe.recipe_folder)).is_file()


def _published_artifacts(
    package: NativePackage, ref: str, cache: dict[str, ArtifactRoles]
) -> ArtifactRoles:
    if ref not in cache:
        metadata = (package.conan_data or {}).get("vectra")
        cache[ref] = read_artifacts(metadata, ref).published() if isinstance(metadata, dict) else {}
    return cache[ref]


def dependency_tree(graph: NativeGraph, *, include_artifacts: bool = False) -> PackageNode:
    """Expand each shared subtree once without loading package contents."""
    expanded: dict[str, bool] = {}
    editable = {node.ref for node in graph.nodes if node.recipe == "Editable"}
    metadata = {
        node.ref: _node_metadata(node, node.conanfile)
        for node in graph.nodes
        if isinstance(node.conanfile, PackageRecipe)
    }
    consumer = graph.root.conanfile
    types, has_sources = metadata.get(consumer.ref, ((), False))
    root = PackageNode(
        str(consumer.ref),
        resolved_options(consumer),
        pkg_types=types,
        has_sources_yaml=has_sources,
    )

    artifacts: dict[str, ArtifactRoles] = {}

    def add_children(
        branch: PackageNode, children: Iterable[tuple[NativeRequirement, NativePackage]]
    ) -> None:
        for edge, package in sorted(children, key=lambda pair: str(pair[1].ref)):
            ref = package.ref.repr_notime()
            kinds, available = metadata.get(package.ref, ((), False))
            node = PackageNode(
                ref,
                resolved_options(package),
                scope=input_scope(edge),
                editable=package.ref in editable,
                pkg_types=kinds,
                has_sources_yaml=available,
            )
            branch.children.append(node)
            if include_artifacts and not node.editable and package.ref in metadata:
                node.artifacts = _published_artifacts(package, ref, artifacts)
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
