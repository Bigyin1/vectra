"""Read and tokenize HDL without preprocessing it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from ...api.errors import InvalidPackage

# Keep literals and escaped identifiers intact, and skip macro definitions including continuations.
_TOKENS = re.compile(
    r"(?P<skip>//[^\n]*|/\*[\s\S]*?\*/|\x60define\b(?:\\[\s\S]|[^\\\n])*)"
    r'|\(\*[\s\S]*?\*\)|"(?:\\[\s\S]|[^"\\])*"|\\\S+|\x60?[A-Za-z_$][A-Za-z0-9_$]*|::|\S'
)
_IDENTIFIER = re.compile(r"(?:[A-Za-z_$][A-Za-z0-9_$]*|\\\S+)")
_BLACKBOX = re.compile(r"\b(?:blackbox|black_box|syn_black_box|whitebox)\b")


def read_source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as error:
        raise InvalidPackage(f"Cannot read RTL source file {path}") from error


def source_tokens(text: str) -> Iterator[str]:
    return (match.group() for match in _TOKENS.finditer(text) if match.lastgroup != "skip")


def unconditional_definitions(text: str) -> Iterator[tuple[str, str]]:
    """Find concrete declarations outside preprocessor branches."""
    tokens = source_tokens(text)
    for keyword, blackbox in _unconditional_tokens(tokens):
        if keyword == "extern":
            next(tokens, None)
            continue
        if keyword not in ("package", "module", "macromodule", "program"):
            continue
        name = unit_name(tokens)
        if name and (not blackbox or keyword == "package"):
            yield ("module" if keyword == "macromodule" else keyword, name)


def _unconditional_tokens(tokens: Iterator[str]) -> Iterator[tuple[str, bool]]:
    depth = 0
    blackbox = False
    for word in tokens:
        if word in ("`ifdef", "`ifndef"):
            depth += 1
        elif word == "`endif":
            depth = max(0, depth - 1)
        elif depth == 0:
            if word.startswith("(*"):
                blackbox |= _BLACKBOX.search(word) is not None
                continue
            yield word, blackbox
            blackbox = False


def unit_name(tokens: Iterator[str]) -> str:
    name = next(tokens, "")
    if name in ("automatic", "static"):
        name = next(tokens, "")
    return name.removeprefix("\\") if _IDENTIFIER.fullmatch(name) else ""
