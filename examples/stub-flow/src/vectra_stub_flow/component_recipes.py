"""Stub-flow recipes for ready-to-use technology and memory components."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind, Ref
from vectra.api.rtl import RtlMetadata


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


class PhysicalComponentRecipe(RtlRecipe):
    """Publish a primary package with RTL models and physical views."""

    track_sources = False
    top: ClassVar[str | None] = None
    rtl_target: ClassVar[str | None] = None
    rtl_models: ClassVar[tuple[str, ...]] = ()
    views: ClassVar[PhysicalViews | None] = None
    external_names: ClassVar[frozenset[str]] = frozenset()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if cls.name is None or cls.version is None:
            return

        component = Ref(f"{cls.name}/{cls.version}").component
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
        cls.rtl = RtlMetadata(top=cls.top, target=cls.rtl_target)
        cls.artifacts = {
            **{path: path for path in models},
            **{names[view]: path for view, path in physical_files.items()},
        }


class TechnologyLibraryRecipe(PhysicalComponentRecipe):
    """Publish technology models and their physical views as one component."""

    component_kind = ComponentKind.TECHLIB


class CompiledMemoryRecipe(PhysicalComponentRecipe):
    """Publish one compiled memory configuration with a fixed RTL top."""

    component_kind = ComponentKind.COMPILED_MEMORY
