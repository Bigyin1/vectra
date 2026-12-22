"""Macro RTL and its optional physical view for development tools."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

from vectra_rtl import RtlSources
from vectra_rtl.context import RtlContext
from vectra_rtl.recipes import RtlRecipe as BaseRtlRecipe

from vectra import get_logger
from vectra.api.catalog import Graph
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Interface

from ..inputs import Macro, RtlInput, rtl_inputs
from ..rtl.packages import PhysicalModel
from ..rtl.policy import HardMacroRtl


@dataclass(frozen=True)
class MacroViews:
    rtl: RtlSources
    pnr: PhysicalModel | None


@dataclass(frozen=True, kw_only=True)
class MacroContext(RtlContext):
    declarations: tuple[Macro, ...]

    def validate_inputs(self) -> None:
        for macro in self.declarations:
            rtl, layout = Ref(macro.rtl), Ref(macro.pnr)
            graph = Graph.from_context(self)
            if graph.info(rtl).is_editable or graph.info(layout).is_editable:
                get_logger(__name__).warning(
                    "Cannot verify the build history of %s against %s with editable inputs",
                    layout,
                    rtl,
                )
            elif not self.built_from(layout, rtl):
                raise InvalidPackage(f"{layout} was not built from {rtl}")

    @property
    def macros(self) -> tuple[MacroViews, ...]:
        """Only fetch the views when a tool requests them."""
        return tuple(
            MacroViews(
                self.dependencies.one(RtlSources, name=Ref(macro.rtl).package_name),
                self.dev_inputs.one(PhysicalModel, name=Ref(macro.pnr).package_name)
                if self.dev
                else None,
            )
            for macro in self.declarations
        )


class RtlRecipe(BaseRtlRecipe):
    result: ClassVar[tuple[type[Interface], ...]] = (RtlSources, HardMacroRtl)
    fixed_top = True
    context_type = MacroContext
    inputs: ClassVar[tuple[RtlInput, ...]] = ()

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        return rtl_inputs(cls.inputs)

    def context_options(self) -> dict[str, object]:
        return {"declarations": tuple(item for item in self.inputs if isinstance(item, Macro))}
