"""Common inputs and reports for the BE and DFT stub tools."""

from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.runtime import OutputKind, StageContext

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
            for package in self.stage_dependencies
            for path in package.files.values()
            if path.suffix == ".tcl"
        )

    def write_outputs(
        self,
        outputs: dict[OutputKind, Path],
        **tool_inputs: Path | tuple[Path | str, ...] | PhysicalFiles,
    ) -> dict[OutputKind, Path]:
        report = StageReport(self.definition.name)
        for name, value in tool_inputs.items():
            report.add(name, value)
        report.write(outputs.values())
        return outputs

    def describe_inputs(self) -> dict[str, JSON]:
        """Inspect the inputs without running the stage."""
        return {
            "stage": self.definition.name,
            "rtl_anchor": str(self.primary_ref),
            "upstream": {
                key: input_summary(package.ref, package.files)
                for key, package in self.upstream.items()
            },
            "stage_dependencies": {
                package.ref.package_name: input_summary(package.ref, package.files)
                for package in self.stage_dependencies
            },
            **self.input_metadata(),
        }
