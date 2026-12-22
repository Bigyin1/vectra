"""Hierarchical tapeout. All files after ROHD are illustrative traces."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from vectra_physical import Netlist, PhysicalData, PhysicalLayout, RoutedDesign, TimingModels
from vectra_rtl import rtl

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe, Transformation
from vectra.api.runtime import Artifact, Context, Interface, Metadata, Package, Result

from .fabric import FABRIC_RTL, DeviceDescriptor, FabricScripts, GeneratedRtl, ImplementationFabric
from .stubs import Report, emit


class Pdk(Interface):
    id = "aegis.pdk"
    version = "1.0"
    tech_lef = Artifact()
    liberty = Artifact()
    cells = Artifact()
    rules = Artifact()


class TileInfo(Interface):
    id = "aegis.tile"
    version = "1.0"
    module = Metadata(str)


class Tile(PhysicalData):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (TileInfo,)

    @property
    def module(self) -> str:
        return self.interface(TileInfo).module


class Placement(Interface):
    id = "aegis.placement"
    version = "1.0"
    layout = Artifact()
    timing = Artifact()


class Tapeout(Interface):
    id = "aegis.tapeout"
    version = "1.0"
    gds = Artifact()


class PhysicalContext(Context):
    @property
    def pdk(self) -> Pdk:
        return self.build_inputs.one(Pdk)

    def require_inputs(self, result: Package, *inputs: Package) -> None:
        for item in inputs:
            if not self.built_from(result, item, direct=True):
                raise InvalidPackage(f"{result.ref} was not built directly with {item.ref}")


class ImplementationContext(PhysicalContext):
    @property
    def fabric(self) -> ImplementationFabric:
        return self.build_inputs.one(ImplementationFabric)


@dataclass(frozen=True, kw_only=True)
class TileContext(ImplementationContext):
    module: str

    def validate_inputs(self) -> None:
        if self.module not in self.fabric.interface(DeviceDescriptor).geometry.tiles:
            raise InvalidPackage(f"{self.fabric.ref} does not contain {self.module}")


def harden(ctx: TileContext, directory: Path) -> Result:
    module = ctx.module
    scripts = ctx.fabric.interface(FabricScripts)
    netlist = emit(
        directory,
        f"{module}.v",
        ctx.fabric.interface(GeneratedRtl).rtl,
        scripts.synth,
        ctx.pdk.liberty,
    )
    lef = emit(directory, f"{module}.lef", netlist, scripts.pnr, ctx.pdk.tech_lef)
    return Result.combine(
        TimingModels.create(liberty=emit(directory, f"{module}.lib", netlist, ctx.pdk.liberty)),
        PhysicalLayout.create(lef=lef, gds=emit(directory, f"{module}.gds", lef, ctx.pdk.cells)),
        TileInfo.create(module=module),
    )


class TileRecipe(PackageRecipe):
    module: ClassVar[str]
    result = Tile
    transform = Transformation(TileContext, harden)

    def context_options(self) -> dict[str, object]:
        return {"module": self.module}


def synthesize(ctx: ImplementationContext, directory: Path) -> Result:
    design = ctx.fabric
    inputs = rtl.sources(ctx, root=design, target="synth", resolver=FABRIC_RTL)
    script = design.interface(FabricScripts).synth
    return Netlist.create(
        netlist=emit(directory, "synth.v", *inputs.files, script, ctx.pdk.liberty)
    )


class AssemblyContext(ImplementationContext):
    def validate_inputs(self) -> None:
        tiles = self.build_inputs.all(Tile)
        for producer in (self.build_inputs.one(Netlist), *tiles):
            self.require_inputs(producer, self.fabric, self.pdk)
        modules = self.fabric.interface(DeviceDescriptor).geometry.tiles
        if sorted(tile.module for tile in tiles) != sorted(modules):
            raise InvalidPackage(f"{self.ref} requires one tile for each of {modules}")


def place(ctx: AssemblyContext, directory: Path) -> Result:
    netlist = ctx.build_inputs.one(Netlist).netlist
    script = ctx.fabric.interface(FabricScripts).pnr
    files = [path for tile in ctx.build_inputs.all(Tile) for path in (tile.lef, tile.liberty)]
    layout = emit(directory, "placed.def", netlist, script, ctx.pdk.tech_lef, *files)
    return Result.combine(
        Placement.create(
            layout=layout, timing=emit(directory, "timing.rpt", layout, ctx.pdk.liberty)
        ),
        RoutedDesign.create(routed_netlist=emit(directory, "routed.v", netlist, layout)),
    )


class StreamContext(PhysicalContext):
    def validate_inputs(self) -> None:
        placement = self.build_inputs.one(Placement)
        self.require_inputs(placement, self.pdk)
        placed = self.build_dependencies(placement).all(Tile)
        tiles = self.build_inputs.all(Tile)
        if len(tiles) != len(placed):
            raise InvalidPackage(f"{self.ref} needs all {len(placed)} tiles from {placement.ref}")
        self.require_inputs(placement, *tiles)


def stream(ctx: StreamContext, directory: Path) -> Result:
    layout = ctx.build_inputs.one(Placement).layout
    macros = (tile.gds for tile in ctx.build_inputs.all(Tile))
    return Tapeout.create(gds=emit(directory, "fabric.gds", layout, ctx.pdk.cells, *macros))


def verify(ctx: PhysicalContext, directory: Path) -> Result:
    tapeout = ctx.build_inputs.one(Tapeout)
    ctx.require_inputs(tapeout, ctx.pdk)
    return Report.create(report=emit(directory, "drc.rpt", tapeout.gds, ctx.pdk.rules))
