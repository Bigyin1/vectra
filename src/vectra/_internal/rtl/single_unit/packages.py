"""Find active SystemVerilog package references and order their providers."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from . import debug
from .compiler import user_packages
from .directives import active_barriers, check_directive_order
from .graph import Constraint, FileOrder

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs
    from .macros import MacroLocation


class _PackageUses:
    """Collect active package uses, ignoring names shadowed by a local class."""

    def __init__(self) -> None:
        self.uses: list[tuple[Token, str]] = []
        self.classes: dict[str, set[SyntaxNode]] = defaultdict(set)

    def add_class(self, node: ClassDeclarationSyntax) -> None:
        self.classes[node.name.valueText].add(node.parent)

    def add_import(self, node: PackageImportItemSyntax) -> None:
        from pyslang.syntax import SyntaxKind

        if node.parent.kind == SyntaxKind.PackageImportDeclaration:
            self.uses.append((node.package, "import"))

    def add_scope(self, node: ScopedNameSyntax) -> None:
        from pyslang.parsing import TokenKind
        from pyslang.syntax import SyntaxKind

        if (
            node.separator.kind != TokenKind.DoubleColon
            or node.left.kind != SyntaxKind.IdentifierName
        ):
            return
        token = node.left.identifier
        if scopes := self.classes.get(token.valueText):
            parent = node.parent
            while parent is not None:
                if parent in scopes:
                    return
                parent = parent.parent
        self.uses.append((token, "qualified use"))


def _possible_package_uses(compilation: CompiledInputs) -> Iterator[SyntaxNode]:
    """Skip self-contained members with no package or preprocessor syntax."""
    plain = {
        buffer
        for buffer, text in compilation.design_buffers()
        if not any(marker in text for marker in ("::", "import", "class", "`"))
    }
    return compilation.design_members(skip=plain)


def package_edges(compilation: CompiledInputs) -> list[Constraint]:
    """Collect provider-before-user constraints shared by both ordering modes."""
    from pyslang.syntax import SyntaxKind

    providers = user_packages(compilation.model)
    if not providers:
        return []
    active = _PackageUses()
    visitors = {
        SyntaxKind.PackageImportItem: active.add_import,
        SyntaxKind.ScopedName: active.add_scope,
        SyntaxKind.ClassDeclaration: active.add_class,
    }
    for member in _possible_package_uses(compilation):
        member.visit(lookup_table=visitors)
    edges: list[Constraint] = []
    packages: dict[str, MacroLocation | None] = {}
    for token, use in active.uses:
        name = token.valueText
        if name not in packages:
            package = providers.get(name)
            packages[name] = compilation.location(package.location) if package is not None else None
        before = packages[name]
        if before is not None and (after := compilation.location(token.location)) is not None:
            edges.append(Constraint(before, after, f"package {name} must precede its {use}"))
    return edges


def package_order(
    sources: SourceList, compiled: CompiledInputs, options: SingleUnitOptions
) -> tuple[Path, ...]:
    """Preserve non-package order and keep every provider in its own component."""
    edges = package_edges(compiled)
    barriers = active_barriers(compiled)
    positions = {path: i for i, path in enumerate(sources.files)}
    result = sources.files
    if any(positions[edge.before.owner] > positions[edge.after.owner] for edge in edges):
        # Only package providers can move ahead of earlier users, including literal paths.
        ordering = FileOrder(sources, barriers, options)
        for edge in edges:
            ordering.add(edge, package=True)
        debug.constraints(None, sources.files, ordering.graph.edges(data="reason"))
        result = ordering.files_in_order()
    check_directive_order(sources, barriers, options)
    return result
