"""Find active SystemVerilog package references and order their providers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING

from ....api.errors import SingleUnitCheckError
from . import debug
from .compiler import check_compilation, compilation_errors, compile_sources, user_packages
from .directives import active_barriers, check_directive_order
from .graph import Constraint, package_order
from .snapshot import verify_package_order

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs, InputLocation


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
    """Collect provider-before-user constraints."""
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
    packages: dict[str, InputLocation | None] = {}
    for token, use in active.uses:
        name = token.valueText
        if name not in packages:
            package = providers.get(name)
            packages[name] = compilation.location(package.location) if package is not None else None
        before = packages[name]
        if before is not None and (after := compilation.location(token.location)) is not None:
            edges.append(Constraint(before, after, f"package {name} must precede its {use}"))
    return edges


def sort_and_check(
    sources: SourceList, options: SingleUnitOptions
) -> tuple[SourceList, CompiledInputs]:
    """Use only active package edges and check the final single unit."""
    original = compile_sources(sources)
    barriers = active_barriers(original)
    ordered = package_order(sources, package_edges(original), barriers, options)
    check_directive_order(sources, barriers, options)
    if ordered == sources.files:
        check_compilation(original, sources)
        return sources, original

    debug.changes(sources.files, ordered)
    packages = frozenset(sources.package_files)
    result = replace(
        sources, files=ordered, package_files=tuple(path for path in ordered if path in packages)
    )
    baseline = compilation_errors(original, sources, report_omissions=False)
    final = compile_sources(result, original)
    # Force elaboration before comparing instance counts. Even a failed
    # compilation can reveal a preprocessor branch changed by the move.
    errors = compilation_errors(final, result)
    verify_package_order(original, final, repairing=bool(baseline or errors))
    if errors:
        raise SingleUnitCheckError(result, errors)
    return result, final
