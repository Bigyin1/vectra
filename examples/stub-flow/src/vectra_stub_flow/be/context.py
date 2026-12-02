"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path

from vectra.api.records import JSON, Ref
from vectra.api.rtl import RtlPackage, macro_artifacts

from ..packages import ArtifactType
from ..runtime import StageContext, input_summary
from .packages import BackendResultPackage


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

    def _macro_layouts(self) -> tuple[BackendResultPackage, ...]:
        """Resolve the layout packages for macros used by the upstream RTL."""
        rtl = RtlPackage(self._catalog.info(self.rtl_ref))
        sources = rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)
        records = macro_artifacts(self._catalog, sources, ArtifactType.BACKEND_RESULT.value)
        return tuple(BackendResultPackage(record) for record in records)
