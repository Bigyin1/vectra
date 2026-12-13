"""Catalog failures with distinct absence, conflict and invalid-package cases."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .rtl import SourceList


class CatalogError(Exception):
    """A catalog operation failed; the message and cause describe the failure."""


class NotFound(CatalogError):
    """An exact identity does not exist."""


class Conflict(CatalogError):
    """Dependency versions or recipe revisions conflict."""


class InvalidPackage(CatalogError):
    """A package description, stored recipe or dependency graph is invalid."""


class SingleUnitCheckError(InvalidPackage):
    """Slang rejected a prepared list that a flow can still pass to another tool."""

    def __init__(
        self,
        sources: SourceList,
        diagnostics: tuple[str, ...],
        *,
        order_errors: tuple[str, ...] = (),
    ) -> None:
        from .._internal.log_sections import display_errors

        self.sources = sources
        self.diagnostics = order_errors + diagnostics
        mode = "Single-unit" if sources.single_unit else "Multi-unit"
        super().__init__(f"{mode} compilation failed\n{display_errors(diagnostics, order_errors)}")


__all__ = ["CatalogError", "Conflict", "InvalidPackage", "NotFound", "SingleUnitCheckError"]
