"""Common inputs and reports for the BE and DFT stub tools."""

from collections.abc import Iterable
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from vectra_physical import PhysicalInputs
from vectra_rtl import RtlResolver, SourceList, rtl

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.records import JSON
from vectra.api.runtime import Context, Package

from ..inputs import Groups, StageInput, tool_inputs
from ..naming import component_name
from ..rtl.policy import PHYSICAL_RTL


class StubContext(Context):
    """Select shared inputs for the backend and DFT tools on demand."""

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

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}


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

    inputs: ClassVar[tuple[Input | StageInput, ...]] = ()
    own_layout: ClassVar[bool] = False

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        return tool_inputs(cls.inputs, owner=cls.name, own_layout=cls.own_layout)

    track_sources = True
    context_type: ClassVar[type[StubContext]] = StubContext
