"""Identify compilation-unit state directives in Slang's preprocessed syntax."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ....api.config import Ordering
from ....api.errors import InvalidPackage
from ...log_sections import source_location
from ..syntax import buffer_text

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang import BufferID
    from pyslang.parsing import Token
    from pyslang.syntax import SyntaxNode

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs


STATE_DIRECTIVES = {
    "accelerate",
    "begin_keywords",
    "celldefine",
    "default_decay_time",
    "default_nettype",
    "default_trireg_strength",
    "delay_mode_distributed",
    "delay_mode_path",
    "delay_mode_unit",
    "delay_mode_zero",
    "disable_portfaults",
    "enable_portfaults",
    "end_keywords",
    "endcelldefine",
    "endprotect",
    "endprotected",
    "line",
    "noaccelerate",
    "nosuppress_faults",
    "nounconnected_drive",
    "pragma",
    "protect",
    "protected",
    "resetall",
    "suppress_faults",
    "timescale",
    "unconnected_drive",
    "uselib",
}


_STATE_TOKENS = frozenset("`" + name for name in STATE_DIRECTIVES | {"undefineall"})


def _state_tokens(token: Token) -> Iterator[Token]:
    from pyslang.parsing import TriviaKind

    for item in token.trivia:
        if item.kind != TriviaKind.Directive:
            continue
        directive = item.syntax().getFirstToken()
        if directive.rawText in _STATE_TOKENS:
            yield directive


def _directive_buffers(compiled: CompiledInputs) -> tuple[set[BufferID], set[BufferID]]:
    """Find possible state changes and buffers whose bodies need no preprocessing."""
    from pyslang import BufferKind

    manager = compiled.driver.sourceManager
    candidates = set()
    plain = set()
    for buffer in compiled.buffers:
        if manager.getBufferKind(buffer) not in {BufferKind.DesignFile, BufferKind.IncludeFile}:
            continue
        text = buffer_text(manager, buffer)
        if "`" not in text:
            plain.add(buffer)
        elif any(token in text for token in _STATE_TOKENS):
            candidates.add(buffer)
    return candidates, plain


def _boundary_tokens(root: SyntaxNode) -> Iterator[Token]:
    """Directives between declarations attach to the next declaration or EOF."""
    from pyslang.syntax import CompilationUnitSyntax

    if isinstance(root, CompilationUnitSyntax):
        for member in root.members:
            yield member.getFirstToken()
        yield root.endOfFile


def _body_directives(compiled: CompiledInputs, plain: set[BufferID]) -> list[Token]:
    from pyslang.parsing import Token

    found: list[Token] = []

    def collect(node: object) -> None:
        if isinstance(node, Token):
            found.extend(_state_tokens(node))

    for member in compiled.design_members(skip=plain):
        member.visit(collect)
    return found


def _active_directives(compiled: CompiledInputs) -> list[Token]:
    """Check declaration boundaries first, then inspect bodies only if needed."""
    pending, plain = _directive_buffers(compiled)
    if not pending:
        return []
    found: list[Token] = []
    for tree in compiled.model.getSyntaxTrees():
        if not tree.isLibraryUnit:
            for token in _boundary_tokens(tree.root):
                found.extend(_state_tokens(token))

    # One active directive already pins its entire source. Slang assigns
    # a distinct buffer to each textual inclusion.
    pending.difference_update(d.location.buffer for d in found)
    if pending:
        found.extend(_body_directives(compiled, plain))
    return found


def active_barriers(compiled: CompiledInputs) -> frozenset[Path]:
    """Pin primary inputs with active state changes, including via headers."""
    return frozenset(
        location.owner
        for directive in _active_directives(compiled)
        if (location := compiled.location(directive.location))
    )


def check_directive_order(
    sources: SourceList, barriers: frozenset[Path], options: SingleUnitOptions
) -> None:
    """A glob's expansion order cannot establish precedence between state changes."""
    if len(barriers) <= 1:
        return
    for block in sources._order:
        if (block.ordering or options.ordering) is Ordering.NONE:
            continue
        affected = [path for path in block.files if path in barriers]
        if len(affected) > 1 and not set(affected).issubset(block.explicit):
            paths = ", ".join(map(source_location, affected))
            raise InvalidPackage(
                f"Ambiguous compiler directive order in {paths}. "
                "List these files explicitly in sources.yaml in the intended order."
            )
