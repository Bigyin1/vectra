"""Read and tokenize HDL without preprocessing it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from ...api.errors import InvalidPackage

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


def source_tokens(text: str, *, keep_defines: bool = False) -> Iterator[str]:
    for match in _TOKENS.finditer(text):
        if match.lastgroup == "define":
            if keep_defines:
                yield "`define"
        elif match.lastgroup != "skip":
            yield match.group()


def unit_name(tokens: Iterator[str]) -> str:
    name = next(tokens, "")
    if name in ("automatic", "static"):
        name = next(tokens, "")
    return name.removeprefix("\\") if _IDENTIFIER.fullmatch(name) else ""
