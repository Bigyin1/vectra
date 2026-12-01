"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from vectra.api.records import JSON
from vectra.api.rtl import macro_artifacts, source_list

from ..packages import ArtifactType, LayoutPackage, StageName
from ..runtime import ExtraInputs, StageContext, input_summary


class BackendContext(StageContext):
    """Provide backend inputs derived from the exact upstream RTL release."""

    def macro_layouts(self) -> tuple[LayoutPackage, ...]:
        """Resolve the layouts of the hard macros reached from the release top."""
        sources = source_list(self._catalog, self.rtl_ref, exclude_macros=True)
        records = macro_artifacts(self._catalog, sources, ArtifactType.LAYOUT.value)
        return tuple(LayoutPackage(record) for record in records)

    def macro_inputs(self, *, with_gds: bool) -> ExtraInputs:
        """Summarize LIB/LEF and optional GDS inputs and return their pinned references."""
        layouts = self.macro_layouts()
        inputs: dict[str, JSON] = {}
        for layout in layouts:
            abstracts = (layout.liberty, layout.lef)
            files = (*abstracts, layout.gds) if with_gds else abstracts
            component = f"{layout.ref.namespace}.{layout.ref.component}"
            inputs[component] = input_summary(layout, {path.name: path for path in files})
        return {"macros": inputs}, tuple(layout.ref for layout in layouts)

    def prepare(self) -> ExtraInputs:
        """Select LIB/LEF for synthesis and include GDS for physical implementation."""
        return self.macro_inputs(with_gds=self.stage is StageName.ROUTE)
