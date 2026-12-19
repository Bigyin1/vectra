"""Stop before elaborating a syntax tree with a flood of parser errors."""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from vectra.api.diagnostics import source_location
from vectra.api.errors import InvalidPackage

from .diagnostics import Ownership, RtlDiagnostic, SlangReport

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from pyslang import BufferID, Diagnostic, SourceManager
    from pyslang.syntax import SyntaxTree

    from ..model import SourceList

_LIMIT = 50
# Three wrapped lines or one long run. This is a hint, never a decryption attempt.
_BASE64 = re.compile(r"(?m)^[ \t]*(?:[A-Za-z0-9+/]{256}|(?:[A-Za-z0-9+/]{48,128}\r?\n){3})")


class ParseErrorLimit(InvalidPackage):
    """Keep one small diagnostic per file without printing vendor payloads."""

    def __init__(self, report: SlangReport) -> None:
        self.report = report
        examples = "\n".join(i.rendered for i in report.visible_issues if i.occurrences >= _LIMIT)
        super().__init__(f"PySlang reached {_LIMIT} parse errors in one file.\n{examples}")


def _buffer_text(manager: SourceManager, buffer: BufferID) -> str:
    """Preserve non-UTF-8 bytes in comments when inspecting a Slang buffer."""
    try:
        text: str = manager.getSourceText(buffer)
        return text
    except UnicodeDecodeError as error:
        return error.object.decode("utf-8", errors="surrogateescape")


def _hint(manager: SourceManager, first: Diagnostic) -> str:
    loc = manager.getFileLoc(first.location)
    text = _buffer_text(manager, loc.buffer)
    sample = text[max(0, loc.offset - 2048) : loc.offset + 2048]
    if _BASE64.search(sample):
        return (
            "Possible encrypted model (Base64 data). Put it in a separate File Set with "
            "'blackbox: true' in sources.yaml and remove any direct include of it."
        )
    return "Check the file syntax and format before retrying."


def _summary(
    manager: SourceManager, owners: Ownership, first: Diagnostic, count: int
) -> RtlDiagnostic:
    loc = manager.getFileLoc(first.location)
    path = manager.getFullPath(loc.buffer)
    line = manager.getLineNumber(loc)
    code = str(first.code).removeprefix("DiagCode(").removesuffix(")")
    message = f"{count} parse errors. First diagnostic: {code}." if count > 1 else code
    hint = _hint(manager, first) if count >= _LIMIT else None
    owner = loc
    while parent := manager.getIncludedFrom(owner.buffer):
        owner = manager.getFileLoc(parent)
    component, origin = owners.lookup(manager.getFullPath(owner.buffer))
    return RtlDiagnostic(
        "order_errors",
        "ParseErrorLimit" if hint else code,
        message,
        str(path),
        line,
        manager.getColumnNumber(loc),
        component,
        origin,
        hint=hint,
        rendered=f"{source_location(path, line)}: {message} {hint or ''}".rstrip(),
        occurrences=count,
    )


def check_parse_limit(
    trees: Iterable[SyntaxTree], manager: SourceManager, sources: SourceList, *, local_only: bool
) -> None:
    """Count by physical file, including headers in a shared compilation unit."""
    batches = [tree.diagnostics for tree in trees]
    if sum(map(len, batches)) < _LIMIT:
        return
    counts, first = _count_errors(batches, manager)
    if max(counts.values(), default=0) < _LIMIT:
        return
    owners = Ownership(sources)
    issues = tuple(
        _summary(manager, owners, first[path], count) for path, count in counts.most_common()
    )
    raise ParseErrorLimit(SlangReport(issues, local_only=local_only))


def _count_errors(
    batches: Iterable[Iterable[Diagnostic]], manager: SourceManager
) -> tuple[Counter[Path], dict[Path, Diagnostic]]:
    from pyslang import DiagSubsystem

    paths: dict[BufferID, Path] = {}
    counts: Counter[Path] = Counter()
    first: dict[Path, Diagnostic] = {}
    for batch in batches:
        for item in batch:
            if (
                not item.isError()
                or not item.location
                or item.code.getSubsystem() == DiagSubsystem.Preprocessor
            ):
                continue
            buffer = manager.getFileLoc(item.location).buffer
            if buffer not in paths:
                paths[buffer] = manager.getFullPath(buffer)
            path = paths[buffer]
            counts[path] += 1
            first.setdefault(path, item)
    return counts, first
