"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from vectra.api.rtl import RtlPackage, macro_artifacts

from ..packages import ArtifactType, BackendResultPackage
from ..runtime import StageContext


class BackendStage(StageContext):
    """Provide the physical views of macros used by the upstream RTL release."""

    def _macro_layouts(self) -> tuple[BackendResultPackage, ...]:
        """Resolve the layout packages for macros used by the upstream RTL."""
        rtl = RtlPackage(self._catalog.info(self.rtl_ref))
        sources = rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)
        records = macro_artifacts(self._catalog, sources, ArtifactType.BACKEND_RESULT.value)
        return tuple(BackendResultPackage(record) for record in records)
