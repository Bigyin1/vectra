"""Common inputs and reports for the BE and DFT stub tools."""

from collections.abc import Iterable
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from vectra_physical import PhysicalFiles, PhysicalInputs
from vectra_rtl import RtlResolver, SourceList, rtl

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.records import JSON
from vectra.api.runtime import Context, Package, Result

from ..inputs import Groups, MacroPnR, PnR, Role, component_name, tool_inputs
from ..rtl.policy import PHYSICAL_RTL
from .reports import StageReport, input_summary


class StubContext(Context):
    """Provide shared inputs on demand and write receipts for the example tool."""

    command: ClassVar[str]

    def require_own_stage(self, package: Package) -> None:
        """A previous stage shares this design's prefix, including standalone pairs."""
        if component_name(self.ref) != component_name(package.ref):
            raise InvalidPackage(
                f"{self.ref} expects a previous stage of the same component, got {package.ref}. "
                "Check the component--stage prefixes."
            )

    @cached_property
    def physical(self) -> PhysicalInputs:
        inputs = self.build_inputs
        return PhysicalInputs.from_groups(
            macros=inputs.group(Groups.MACROS),
            memories=inputs.group(Groups.MEMORIES),
            libraries=inputs.group(Groups.TECHNOLOGY),
        )

    @property
    def tcl_scripts(self) -> tuple[Path, ...]:
        return tuple(
            path
            for package in self.build_inputs.group(Groups.SCRIPTS).direct()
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


class DesignContext(StubContext):
    """DFT insertion and synthesis consume one design alongside physical models."""

    @cached_property
    def design(self) -> Package:
        inputs = self.build_inputs.group(Groups.DESIGN)
        if len(inputs) != 1:
            names = ", ".join(inputs) or "none"
            raise InvalidPackage(
                f"{self.ref} requires exactly one input in {Groups.DESIGN.value!r}, got {names}"
            )
        # Keep the declared reader if the package offers both original and DFT RTL.
        return inputs.direct()[0]

    @property
    def resolver(self) -> RtlResolver:
        return PHYSICAL_RTL

    def validate_inputs(self) -> None:
        self.require_own_stage(self.design)
        if not self.resolver.supports(self.design):
            raise InvalidPackage(
                f"No RTL provider for {self.design.ref} in {Groups.DESIGN.value!r}"
            )

    @cached_property
    def rtl_sources(self) -> SourceList:
        return rtl.sources(self, root=self.design, target="synth", resolver=self.resolver)


class GeneratedRecipe(PackageRecipe):
    """Team tools share Git tracking and a context with a CLI command name."""

    inputs: ClassVar[tuple[Input | Role, ...]] = ()
    layout_input: ClassVar[type[PnR] | type[MacroPnR]] = MacroPnR

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        return tool_inputs(cls.inputs, cls.layout_input, owner=cls.name)

    track_sources = True
    context_type: ClassVar[type[StubContext]] = StubContext
