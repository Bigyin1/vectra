"""Common inputs and reports for the BE and DFT stub tools."""

from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.runtime import Package, StageContext, StageResult

from ..components.packages import PhysicalFiles
from ..components.physical import PhysicalInputs
from .reports import StageReport, input_summary


class StubContext(StageContext):
    """Provide shared inputs on demand and write receipts for the example tool."""

    @cached_property
    def physical(self) -> PhysicalInputs:
        return PhysicalInputs(self)

    @property
    def tcl_scripts(self) -> tuple[Path, ...]:
        return tuple(
            path
            for package in self.dependencies.all(Package)
            for path in package.files.values()
            if path.suffix == ".tcl"
        )

    def write_outputs(
        self,
        result: StageResult,
        **tool_inputs: Path | tuple[Path | str, ...] | PhysicalFiles,
    ) -> StageResult:
        report = StageReport(self.stage.name)
        for name, value in tool_inputs.items():
            report.add(name, value)
        report.write(result.outputs.values())
        return result

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}

    def describe_inputs(self) -> dict[str, JSON]:
        """Inspect the inputs without running the stage."""
        return {
            "stage": self.stage.name,
            "upstream": {
                key: input_summary(package.ref, package.files)
                for key, package in self.upstream.items()
            },
            "dependencies": {
                key: input_summary(package.ref, package.files)
                for key, package in self.dependencies.items()
            },
            **self.input_metadata(),
        }
