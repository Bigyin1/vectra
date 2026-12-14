"""Read and tokenize HDL without preprocessing it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage

if TYPE_CHECKING:
    from pyslang import BufferID, SourceManager

# Keep literals and escaped identifiers intact, and skip macro definitions including continuations.
_TOKENS = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|\x60define\b(?:\\[\s\S]|[^\\\n])*"
    r'|\(\*[\s\S]*?\*\)|"(?:\\[\s\S]|[^"\\])*"|\\\S+|\x60?[A-Za-z_$][A-Za-z0-9_$]*'
)


def buffer_text(manager: SourceManager, buffer: BufferID) -> str:
    """Preserve non-UTF-8 bytes in comments when inspecting a Slang buffer."""
    try:
        text: str = manager.getSourceText(buffer)
        return text
    except UnicodeDecodeError as error:
        return error.object.decode("utf-8", errors="surrogateescape")


def has_package(path: Path) -> bool:
    """Quick inventory when neither ordering nor top selection requires a compiler pass."""
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as error:
        raise InvalidPackage(f"Cannot read RTL source file {path}") from error
    return "package" in text and any(token.group() == "package" for token in _TOKENS.finditer(text))
