"""Stub-flow recipes for ready-to-use technology and memory components."""

from dataclasses import dataclass
from typing import ClassVar

from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind, Ref
from vectra.api.rtl import RtlMetadata


@dataclass(frozen=True)
class PhysicalViews:
    """Source paths for Liberty, LEF and GDS, relative to the recipe."""

    liberty: str
    lef: str
    gds: str


class _PhysicalComponentRecipe(RtlRecipe):
    track_sources = False
    top: ClassVar[str | None] = None
    rtl_targets: ClassVar[tuple[str, ...]] = ()
    rtl_models: ClassVar[tuple[str, ...]] = ()
    views: ClassVar[PhysicalViews | None] = None
    _kind: ClassVar[ComponentKind]

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if cls.name is None or cls.version is None:
            return

        component = Ref(f"{cls.name}/{cls.version}").component
        names = PhysicalViews(f"{component}.lib", f"{component}.lef", f"{component}.gds")
        sources = cls.views or names
        models = ("rtl/modules.yml", *(f"rtl/{model}" for model in cls.rtl_models))
        cls.rtl = RtlMetadata(cls._kind, top=cls.top, targets=cls.rtl_targets)
        cls.artifacts = {
            **{path: path for path in models},
            names.liberty: sources.liberty,
            names.lef: sources.lef,
            names.gds: sources.gds,
        }


class TechnologyLibraryRecipe(_PhysicalComponentRecipe):
    """Publish technology models and their physical views as one component."""

    _kind = ComponentKind.TECHLIB


class CompiledMemoryRecipe(_PhysicalComponentRecipe):
    """Publish one compiled memory configuration with a fixed RTL top."""

    _kind = ComponentKind.COMPILED_MEMORY
