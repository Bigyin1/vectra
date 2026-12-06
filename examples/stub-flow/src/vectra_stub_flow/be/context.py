"""Typed inputs and macro layouts for backend stages."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage

from ..packages import TechnologyLibrary
from ..runtime import StageContext, input_summary
from .packages import MacroLayout, macro_layouts


class BackendStage(StageContext):
    """Provide the physical views used by a backend tool."""

    include_gds: ClassVar[bool] = False

    def _extra_input_metadata(self) -> dict[str, JSON]:
        macros, _ = self._physical_inputs(include_technology=False)
        return {
            "macros": {
                f"{macro.ref.namespace}.{macro.ref.component}": input_summary(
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

    def _physical_inputs(
        self, *, include_technology: bool = True
    ) -> tuple[tuple[MacroLayout, ...], tuple[TechnologyLibrary, ...]]:
        rtl = RtlPackage(self._catalog.info(self.rtl_ref))
        macros, libraries = rtl.physical_dependencies(
            self._catalog, lockfile=self.lockfile, include_technology=include_technology
        )
        return macro_layouts(self._catalog, macros), tuple(map(TechnologyLibrary, libraries))

    def _views(self, package: MacroLayout | TechnologyLibrary) -> dict[str, Path]:
        views = {"liberty": package.liberty, "lef": package.lef}
        if self.include_gds:
            views["gds"] = package.gds
        return views

    def _tool_inputs(self) -> dict[str, tuple[Path, ...]]:
        macros, libraries = self._physical_inputs()
        inputs = {"backend_scripts": self.backend_scripts}
        for prefix, packages in (("macro", macros), ("techlib", libraries)):
            views = [self._views(package) for package in packages]
            for name in ("liberty", "lef", "gds") if self.include_gds else ("liberty", "lef"):
                if views or prefix == "macro":
                    inputs[f"{prefix}_{name}"] = tuple(view[name] for view in views)
        return inputs
