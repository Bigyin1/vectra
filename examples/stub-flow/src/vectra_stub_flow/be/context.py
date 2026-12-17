"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage
from vectra.api.stages import StagePins, merge_pins

from ..packages import TechnologyLibrary, ToolPackage
from ..runtime import StageContext, input_summary
from ..selection import macro_plan
from .packages import MacroLayout, macro_layouts


class BackendStage(StageContext):
    """Provide the physical views used by a backend tool."""

    include_gds: ClassVar[bool] = False

    def _extra_input_metadata(self) -> dict[str, JSON]:
        _, macros, _ = self._physical
        return {
            "macros": {
                (
                    macro.rtl_ref if isinstance(macro, ToolPackage) else macro.ref
                ).package_name: input_summary(
                    macro.ref, (path.name for path in self._views(macro).values())
                )
                for macro in macros
            }
        }

    @property
    def backend_scripts(self) -> tuple[Path, ...]:
        """Return Tcl scripts supplied by this stage's private dependencies."""
        return tuple(
            path
            for package in self.stage_dependencies
            for path in package.files.values()
            if path.suffix == ".tcl"
        )

    @cached_property
    def _physical(
        self,
    ) -> tuple[Mapping[str, StagePins], tuple[MacroLayout, ...], tuple[TechnologyLibrary, ...]]:
        owner = self._catalog.info(self.rtl_ref)
        rtl = RtlPackage(owner)
        macros, libraries = rtl.physical_dependencies(self._catalog, lockfile=self.lockfile)
        inherited: dict[str, StagePins] = {}
        for parent in self.upstream.values():
            if isinstance(parent, ToolPackage):
                inherited = merge_pins(inherited, parent.selected_stages)
        plan = macro_plan(macros, owner, inherited)
        lock = plan.resolve(self._catalog)
        return (
            lock,
            macro_layouts(self._catalog, macros, lock),
            tuple(map(TechnologyLibrary, libraries)),
        )

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self._physical[0]

    def _views(self, package: MacroLayout | TechnologyLibrary) -> dict[str, Path]:
        views = {"liberty": package.liberty, "lef": package.lef}
        if self.include_gds:
            views["gds"] = package.gds
        return views

    def _tool_inputs(self) -> dict[str, tuple[Path, ...]]:
        _, macros, libraries = self._physical
        inputs = {"backend_scripts": self.backend_scripts}
        for prefix, packages in (("macro", macros), ("techlib", libraries)):
            views = [self._views(package) for package in packages]
            for name in ("liberty", "lef", "gds") if self.include_gds else ("liberty", "lef"):
                if views or prefix == "macro":
                    inputs[f"{prefix}_{name}"] = tuple(view[name] for view in views)
        return inputs
