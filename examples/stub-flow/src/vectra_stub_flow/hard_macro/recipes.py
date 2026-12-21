"""Macro RTL and its optional physical view for development tools."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

from vectra_rtl import RtlPackage
from vectra_rtl.context import RtlContext
from vectra_rtl.recipes import RtlRecipe as BaseRtlRecipe

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref

from ..be.packages import BackendResultPackage
from ..inputs import Macro, RtlInput, rtl_inputs


@dataclass(frozen=True)
class MacroViews:
    rtl: RtlPackage
    pnr: BackendResultPackage | None


@dataclass(frozen=True, kw_only=True)
class MacroContext(RtlContext):
    declarations: tuple[Macro, ...]

    def validate_inputs(self) -> None:
        if self.dev:
            for macro in self.declarations:
                if macro.pnr is not None and not self.built_from(Ref(macro.pnr), Ref(macro.rtl)):
                    raise InvalidPackage(f"{macro.pnr} was not built from {macro.rtl}")

    @property
    def macros(self) -> tuple[MacroViews, ...]:
        """Only fetch the views when a tool requests them."""
        return tuple(
            MacroViews(
                self.dependencies.one(RtlPackage, name=Ref(macro.rtl).package_name),
                self.dev_inputs.one(BackendResultPackage, name=Ref(macro.pnr).package_name)
                if self.dev and macro.pnr is not None
                else None,
            )
            for macro in self.declarations
        )


class RtlRecipe(BaseRtlRecipe):
    rtl_kind = "hard-macro"
    context_type = MacroContext
    inputs: ClassVar[tuple[RtlInput, ...]] = ()

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        return rtl_inputs(cls.inputs)

    def context_options(self) -> dict[str, object]:
        return {"declarations": tuple(item for item in self.inputs if isinstance(item, Macro))}
