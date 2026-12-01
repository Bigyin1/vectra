"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from vectra.api.records import JSON

from ..packages import ArtifactType, LayoutPackage
from ..runtime import StageContext, input_summary


class BackendStage(StageContext):
    """Provide macro inputs from the stage's locked dependencies."""

    def macro_inputs(self, *, with_gds: bool) -> dict[str, JSON]:
        """Summarize LIB/LEF and optional GDS inputs."""
        inputs: dict[str, JSON] = {}
        for record in self.stage_dependencies:
            if record.ref.type != ArtifactType.LAYOUT:
                continue
            layout = LayoutPackage(record)
            abstracts = (layout.liberty, layout.lef)
            files = (*abstracts, layout.gds) if with_gds else abstracts
            component = f"{layout.ref.namespace}.{layout.ref.component}"
            inputs[component] = input_summary(layout, {path.name: path for path in files})
        return {"macros": inputs}
