"""Hierarchical tapeout. All files after ROHD are illustrative traces."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from vectra_physical import Netlist, PhysicalData, PhysicalLayout, RoutedDesign, TimingModels
from vectra_rtl import rtl

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe, Transformation
from vectra.api.runtime import Artifact, Context, Interface, Metadata, Result

from .compatibility import require_same_inputs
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


@dataclass(frozen=True, kw_only=True)
class TileContext(Context):
    module: str

    def validate_inputs(self) -> None:
        fabric = self.build_inputs.one(ImplementationFabric)
        if self.module not in fabric.interface(DeviceDescriptor).geometry.tiles:
            raise InvalidPackage(f"{fabric.ref} does not contain {self.module}")


def harden(ctx: TileContext, directory: Path) -> Result:
    module = ctx.module
    fabric = ctx.build_inputs.one(ImplementationFabric)
    scripts = fabric.interface(FabricScripts)
    pdk = ctx.build_inputs.one(Pdk)
    netlist = emit(
        directory,
        f"{module}.v",
        fabric.interface(GeneratedRtl).rtl,
        scripts.synth,
        pdk.liberty,
    )
    lef = emit(directory, f"{module}.lef", netlist, scripts.pnr, pdk.tech_lef)
    return Result.combine(
        TimingModels.create(liberty=emit(directory, f"{module}.lib", netlist, pdk.liberty)),
        PhysicalLayout.create(lef=lef, gds=emit(directory, f"{module}.gds", lef, pdk.cells)),
        TileInfo.create(module=module),
    )


class TileRecipe(PackageRecipe):
    module: ClassVar[str]
    result = Tile
    transform = Transformation(TileContext, harden)

    def context_options(self) -> dict[str, object]:
        return {"module": self.module}


def synthesize(ctx: Context, directory: Path) -> Result:
    design = ctx.build_inputs.one(ImplementationFabric)
    pdk = ctx.build_inputs.one(Pdk)
    inputs = rtl.sources(ctx, root=design, target="synth", resolver=FABRIC_RTL)
    script = design.interface(FabricScripts).synth
    return Netlist.create(netlist=emit(directory, "synth.v", *inputs.files, script, pdk.liberty))


class AssemblyContext(Context):
    def validate_inputs(self) -> None:
        tiles = self.build_inputs.all(Tile)
        for producer in (self.build_inputs.one(Netlist), *tiles):
            require_same_inputs(self, producer, ImplementationFabric, Pdk)
        fabric = self.build_inputs.one(ImplementationFabric)
        expected = sorted(fabric.interface(DeviceDescriptor).geometry.tiles)
        selected = sorted(tile.module for tile in tiles)
        if selected != expected:
            raise InvalidPackage(f"{self.ref} requires tiles {expected}, selected {selected}")


def place(ctx: AssemblyContext, directory: Path) -> Result:
    netlist = ctx.build_inputs.one(Netlist).netlist
    fabric = ctx.build_inputs.one(ImplementationFabric)
    script = fabric.interface(FabricScripts).pnr
    pdk = ctx.build_inputs.one(Pdk)
    files = [path for tile in ctx.build_inputs.all(Tile) for path in (tile.lef, tile.liberty)]
    layout = emit(directory, "placed.def", netlist, script, pdk.tech_lef, *files)
    return Result.combine(
        Placement.create(layout=layout, timing=emit(directory, "timing.rpt", layout, pdk.liberty)),
        RoutedDesign.create(routed_netlist=emit(directory, "routed.v", netlist, layout)),
    )


class StreamContext(Context):
    def validate_inputs(self) -> None:
        require_same_inputs(self, self.build_inputs.one(Placement), Pdk, Tile)


def stream(ctx: StreamContext, directory: Path) -> Result:
    layout = ctx.build_inputs.one(Placement).layout
    pdk = ctx.build_inputs.one(Pdk)
    macros = (tile.gds for tile in ctx.build_inputs.all(Tile))
    return Tapeout.create(gds=emit(directory, "fabric.gds", layout, pdk.cells, *macros))


class VerificationContext(Context):
    def validate_inputs(self) -> None:
        require_same_inputs(self, self.build_inputs.one(Tapeout), Pdk)


def verify(ctx: VerificationContext, directory: Path) -> Result:
    tapeout = ctx.build_inputs.one(Tapeout)
    rules = ctx.build_inputs.one(Pdk).rules
    return Report.create(report=emit(directory, "drc.rpt", tapeout.gds, rules))
