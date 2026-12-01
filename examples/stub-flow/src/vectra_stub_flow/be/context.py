"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage, macro_artifacts

from ..packages import ArtifactType, LayoutPackage
from ..runtime import StageContext, input_summary


class BackendStage(StageContext):
    """Find physical views for the hard macros used by the upstream RTL release."""

    def macro_inputs(self, *, with_gds: bool) -> dict[str, JSON]:
        """Summarize LIB/LEF and optional GDS inputs."""
        rtl = RtlPackage(self._catalog.info(self.rtl_ref))
        sources = rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)
        records = macro_artifacts(self._catalog, sources, ArtifactType.LAYOUT.value)
        inputs: dict[str, JSON] = {}
        for record in records:
            layout = LayoutPackage(record)
            abstracts = (layout.liberty, layout.lef)
            files = (*abstracts, layout.gds) if with_gds else abstracts
            component = f"{layout.ref.namespace}.{layout.ref.component}"
            inputs[component] = input_summary(layout, {path.name: path for path in files})
        return {"macros": inputs}
