"""Stub-flow recipes for ready-to-use technology and memory components."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar

from vectra_rtl.context import RtlContext
from vectra_rtl.recipes import RtlModelsRecipe, RtlRecipe

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Stage, StageContext

from .packages import CompiledMemoryPackage, TechnologyLibrary


class PhysicalView(str, Enum):
    """Physical views a technology or memory recipe can keep on shared storage."""

    LIBERTY = "lib"
    LEF = "lef"
    GDS = "gds"


@dataclass(frozen=True)
class PhysicalViews:
    """Paths for Liberty, LEF and GDS, with external views marked explicitly."""

    liberty: str
    lef: str
    gds: str
    external: frozenset[PhysicalView] = frozenset()


class PhysicalComponentRecipe(RtlModelsRecipe):
    """Publish a primary package with RTL models and physical views."""

    track_sources = False
    rtl_models: ClassVar[tuple[str, ...]] = ()
    views: ClassVar[PhysicalViews | None] = None

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if cls.name is None or cls.version is None:
            return

        component = cls.name
        names = {view: f"{component}.{view.value}" for view in PhysicalView}
        views = cls.views or PhysicalViews(
            names[PhysicalView.LIBERTY], names[PhysicalView.LEF], names[PhysicalView.GDS]
        )
        physical_files = {
            PhysicalView.LIBERTY: views.liberty,
            PhysicalView.LEF: views.lef,
            PhysicalView.GDS: views.gds,
        }
        for view in views.external:
            if not Path(physical_files[view]).is_absolute():
                raise InvalidPackage(f"External {view.name} requires an absolute path")
        cls.external_names = frozenset(names[view] for view in views.external)
        models = tuple(f"rtl/{model}" for model in cls.rtl_models)
        cls.artifacts = {
            **{path: path for path in models},
            **{names[view]: path for view, path in physical_files.items()},
        }


class TechnologyLibraryRecipe(PhysicalComponentRecipe):
    """Publish technology models and their physical views as one component."""

    definition: ClassVar[Stage[TechnologyLibrary, StageContext]] = Stage(
        "technology", TechnologyLibrary, StageContext
    )


class CompiledMemoryRecipe(PhysicalComponentRecipe, RtlRecipe):
    """Publish one compiled memory configuration with a fixed RTL top."""

    definition: ClassVar[Stage[CompiledMemoryPackage, RtlContext]] = Stage(
        "rtl", CompiledMemoryPackage, RtlContext
    )
    component_kind = "compiled-memory"
