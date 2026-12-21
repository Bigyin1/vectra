"""Common inputs and reports for the BE and DFT stub tools."""

from collections.abc import Iterable
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from vectra.api.recipes import Input, PackageRecipe
from vectra.api.records import JSON
from vectra.api.runtime import Context, Package, Result

from ..components.packages import PhysicalFiles
from ..components.physical import PhysicalInputs
from ..inputs import ToolInput, tool_inputs
from .reports import StageReport, input_summary


class StubContext(Context):
    """Provide shared inputs on demand and write receipts for the example tool."""

    command: ClassVar[str]

    @cached_property
    def physical(self) -> PhysicalInputs:
        return PhysicalInputs(self.build_inputs)

    @property
    def tcl_scripts(self) -> tuple[Path, ...]:
        return tuple(
            path
            for package in self.build_inputs.all(Package)
            for path in package.files.values()
            if path.suffix == ".tcl"
        )

    def write_outputs(
        self,
        result: Result,
        **tool_inputs: Path | tuple[Path | str, ...] | PhysicalFiles,
    ) -> Result:
        report = StageReport(self.command)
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
            "stage": self.command,
            "build_inputs": {
                package.ref.package_name: input_summary(package.ref, package.file_names)
                for package in self.build_inputs.direct(metadata_only=True)
            },
            "dependencies": {
                package.ref.package_name: input_summary(package.ref, package.file_names)
                for package in self.dependencies.direct(metadata_only=True)
            },
            **self.input_metadata(),
        }


class GeneratedRecipe(PackageRecipe):
    """Team tools share Git tracking and a context with a CLI command name."""

    inputs: ClassVar[tuple[ToolInput, ...]] = ()

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        return tool_inputs(cls.inputs)

    track_sources = True
    context_type: ClassVar[type[StubContext]] = StubContext
