"""Read and tokenize HDL without preprocessing it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage

if TYPE_CHECKING:
    from pyslang import BufferID, SourceManager

# Keep literals and escaped identifiers intact, and skip macro definitions including continuations.
_TOKENS = re.compile(
    r"(?P<skip>//[^\n]*|/\*[\s\S]*?\*/)|(?P<define>\x60define\b(?:\\[\s\S]|[^\\\n])*)"
    r'|\(\*[\s\S]*?\*\)|"(?:\\[\s\S]|[^"\\])*"|\\\S+|\x60?[A-Za-z_$][A-Za-z0-9_$]*|::|\S'
)
_IDENTIFIER = re.compile(r"(?:[A-Za-z_$][A-Za-z0-9_$]*|\\\S+)")


def read_source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as error:
        raise InvalidPackage(f"Cannot read RTL source file {path}") from error


def buffer_text(manager: SourceManager, buffer: BufferID) -> str:
    """Preserve non-UTF-8 bytes in comments when inspecting a Slang buffer."""
    try:
        text: str = manager.getSourceText(buffer)
        return text
    except UnicodeDecodeError as error:
        return error.object.decode("utf-8", errors="surrogateescape")


def source_tokens(text: str) -> Iterator[str]:
    for match in _TOKENS.finditer(text):
        if match.lastgroup is None:
            yield match.group()


def package_names(path: Path) -> tuple[str, ...]:
    """Identify literal package declarations for reporting and header discovery."""
    text = read_source(path)
    if "package" not in text:
        return ()
    tokens = source_tokens(text)
    return tuple(unit_name(tokens) for keyword in tokens if keyword == "package")


def unit_name(tokens: Iterator[str]) -> str:
    name = next(tokens, "")
    if name in ("automatic", "static"):
        name = next(tokens, "")
    return name.removeprefix("\\") if _IDENTIFIER.fullmatch(name) else ""
