"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON, Ref
from vectra.api.rtl import RtlPackage, macro_artifacts

from ..packages import ArtifactType, TechnologyLibrary
from ..runtime import StageContext, input_summary
from .packages import MacroLayout, macro_layout


@dataclass(frozen=True)
class MacroInput:
    """Physical files of a resolved hard macro available to a stage."""

    ref: Ref
    liberty: Path
    lef: Path
    gds: Path | None = None

    @property
    def files(self) -> dict[str, Path]:
        paths: tuple[Path, ...] = (self.liberty, self.lef)
        if self.gds is not None:
            paths = (*paths, self.gds)
        return {path.name: path for path in paths}


class BackendStage(StageContext):
    """Provide the physical views of macros used by the upstream RTL release."""

    @property
    @abstractmethod
    def macro_inputs(self) -> tuple[MacroInput, ...]:
        """Return the physical files this stage uses for each macro."""

    def _extra_input_metadata(self) -> dict[str, JSON]:
        return {
            "macros": {
                f"{macro.ref.namespace}.{macro.ref.component}": input_summary(
                    macro.ref, macro.files
                )
                for macro in self.macro_inputs
            }
        }

    @property
    def backend_scripts(self) -> tuple[Path, ...]:
        """Return Tcl scripts supplied by this stage's private dependencies."""
        return tuple(
            path
            for package in self.stage_dependencies
            for path in package.files.values()
            if path.suffix == ".tcl"
        )

    @cached_property
    def _rtl(self) -> RtlPackage:
        return RtlPackage(self._catalog.info(self.rtl_ref))

    def _macro_layouts(self) -> tuple[MacroLayout, ...]:
        """Resolve the layout packages for macros used by the upstream RTL."""
        sources = self._rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)
        records = macro_artifacts(self._catalog, sources, ArtifactType.BACKEND_RESULT.value)
        return tuple(macro_layout(record) for record in records)

    def _technology_inputs(self, *, include_gds: bool = False) -> dict[str, tuple[Path, ...]]:
        """Select the technology views needed by this tool."""
        libraries = TechnologyLibrary.for_rtl(self._catalog, self._rtl, lockfile=self.lockfile)
        if not libraries:
            return {}
        inputs = {
            "techlib_liberty": tuple(library.liberty for library in libraries),
            "techlib_lef": tuple(library.lef for library in libraries),
        }
        if include_gds:
            inputs["techlib_gds"] = tuple(library.gds for library in libraries)
        return inputs
