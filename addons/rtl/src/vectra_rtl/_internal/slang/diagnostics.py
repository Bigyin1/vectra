"""Structured diagnostics shared by the RTL API, YAML reports and CLI."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import Diagnostic

    from ..model import SourceList
    from .compilation import CompiledInputs


Group = Literal["order_errors", "design_errors", "order_warnings", "design_warnings"]
Origin = Literal["local", "inherited", "unknown"]


@dataclass(frozen=True)
class RtlDiagnostic:
    """One finding. The rendered excerpt is reserved for human-readable output."""

    group: Group
    code: str
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None
    component: str | None = None
    origin: Origin = "unknown"
    hint: str | None = None
    rendered: str = field(default="", repr=False)
    occurrences: int = 1

    @property
    def severity(self) -> str:
        return "error" if self.group.endswith("errors") else "warning"

    def record(self) -> dict[str, object]:
        """Serialize without snippets, ANSI formatting or terminal links."""
        data: dict[str, object] = {
            "code": self.code,
            "message": self.message,
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "component": self.component,
            "origin": self.origin,
        }
        if self.occurrences > 1:
            data["occurrences"] = self.occurrences
        if self.hint:
            data["hint"] = self.hint
        return data


class Ownership:
    """Index the component that supplied each compilation input."""

    def __init__(self, sources: SourceList) -> None:
        self.root = next(
            (scope.component for scope in sources._layout.top_scopes if scope.tops is None), None
        )
        self.files = {
            path: block.component for block in sources._layout.groups for path in block.files
        }
        self.libraries = {path.resolve(): ref for path, ref in sources._layout.library_owners}

    def lookup(self, path: Path) -> tuple[str | None, Origin]:
        ref = self.files.get(path) or self.libraries.get(path) or self.libraries.get(path.parent)
        if ref is None:
            return None, "local" if self.root is None else "unknown"
        return str(ref), "local" if ref == self.root else "inherited"


def compiler_issue(
    compiled: CompiledInputs,
    item: Diagnostic,
    group: Group,
    *,
    rendered: str = "",
    hint: str | None = None,
) -> RtlDiagnostic:
    """Read PySlang metadata directly, attributing headers to their primary input."""
    code = str(item.code).removeprefix("DiagCode(").removesuffix(")")
    message = compiled.driver.diagEngine.formatMessage(item)
    manager = compiled.driver.sourceManager
    if not item.location or not manager.getLineNumber(item.location):
        return RtlDiagnostic(group, code, message, rendered=rendered, hint=hint)
    loc = manager.getFileLoc(item.location)
    path = manager.getFullPath(loc.buffer)
    owner = compiled.location(item.location)
    component, origin = compiled.ownership.lookup(owner.owner if owner else path)
    return RtlDiagnostic(
        group,
        code,
        message,
        str(path),
        manager.getLineNumber(loc),
        manager.getColumnNumber(loc),
        component,
        origin,
        hint,
        rendered,
    )


@dataclass
class Counts:
    errors: int = 0
    warnings: int = 0

    def add(self, issue: RtlDiagnostic) -> None:
        if issue.severity == "error":
            self.errors += issue.occurrences
        else:
            self.warnings += issue.occurrences

    def record(self) -> dict[str, int]:
        return {"errors": self.errors, "warnings": self.warnings}


class Rollup:
    """Count all occurrences before any display limits are applied."""

    def __init__(self, report: SlangReport) -> None:
        self.total = Counts()
        self.origins = {name: Counts() for name in ("local", "inherited", "unknown")}
        self.components: dict[tuple[str | None, Origin], Counts] = {}
        self.causes: Counter[tuple[str, str, str]] = Counter()
        for issue in report.issues:
            self.total.add(issue)
            self.origins[issue.origin].add(issue)
        for issue in report.visible_issues:
            self.components.setdefault((issue.component, issue.origin), Counts()).add(issue)
            # Width and type warnings often differ only in operands. Summarize them by code.
            message = "" if issue.group == "design_warnings" else issue.message
            self.causes[issue.severity, issue.code, message] += issue.occurrences

    def record(self) -> dict[str, object]:
        return {
            **self.total.record(),
            "by_origin": {key: counts.record() for key, counts in self.origins.items()},
            "by_component": [
                {"component": ref, "origin": origin, **counts.record()}
                for (ref, origin), counts in self.components.items()
            ],
            "by_cause": [
                {"severity": severity, "code": code, "message": message or None, "count": count}
                for (severity, code, message), count in self.causes.most_common()
            ],
        }


@dataclass(frozen=True)
class SlangReport:
    """Diagnostics shared by the Python API, CLI and YAML."""

    issues: tuple[RtlDiagnostic, ...] = ()
    local_only: bool = field(default=False, kw_only=True)

    @cached_property
    def visible_issues(self) -> tuple[RtlDiagnostic, ...]:
        """Keep global diagnostics, including failures without a source location."""
        if not self.local_only:
            return self.issues
        return tuple(i for i in self.issues if i.origin != "inherited")

    @cached_property
    def _summary(self) -> Rollup:
        return Rollup(self)

    @property
    def failed(self) -> bool:
        return self._summary.total.errors > 0

    @property
    def rollup(self) -> dict[str, object]:
        """Count all diagnostics, with component and cause details for visible issues."""
        return self._summary.record()

    def _render(self, group: Group) -> tuple[str, ...]:
        return tuple(i.rendered or i.message for i in self.issues if i.group == group)

    @property
    def order_errors(self) -> tuple[str, ...]:
        return self._render("order_errors")

    @property
    def order_warnings(self) -> tuple[str, ...]:
        return self._render("order_warnings")

    @property
    def design_errors(self) -> tuple[str, ...]:
        return self._render("design_errors")

    @property
    def design_warnings(self) -> tuple[str, ...]:
        return self._render("design_warnings")

    @property
    def diagnostics(self) -> tuple[str, ...]:
        """All blocking errors, with order and input errors first."""
        return self.order_errors + self.design_errors
