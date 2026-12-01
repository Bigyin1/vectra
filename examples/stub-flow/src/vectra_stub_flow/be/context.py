"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from functools import cached_property
from typing import ClassVar

from vectra.api.rtl import RtlPackage, macro_artifacts

from ..packages import ArtifactType, LayoutPackage
from ..runtime import MacroInput, StageContext


class BackendStage(StageContext):
    """Provide the physical views of macros used by the upstream RTL release."""

    _uses_macro_gds: ClassVar[bool] = False

    @cached_property
    def macro_inputs(self) -> tuple[MacroInput, ...]:
        """Resolve LIB and LEF inputs and include GDS for physical implementation."""
        rtl = RtlPackage(self._catalog.info(self.rtl_ref))
        sources = rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)
        records = macro_artifacts(self._catalog, sources, ArtifactType.LAYOUT.value)
        inputs = []
        for record in records:
            layout = LayoutPackage(record)
            gds = layout.gds if self._uses_macro_gds else None
            inputs.append(MacroInput(layout.ref, layout.liberty, layout.lef, gds))
        return tuple(inputs)
