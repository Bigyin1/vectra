"""ROHD producer and the consumer's manifest-free RTL adapter."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from vectra_rtl import BuildContext, RtlInputs, RtlProvider, RtlResolver

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input, PackageRecipe, Transformation
from vectra.api.runtime import Artifact, Context, Interface, Metadata, Result


class GeneratedRtl(Interface):
    id = "aegis.generated-rtl"
    version = "1.0"
    rtl = Artifact("rtl/fabric.sv")
    top = Metadata(str)


def fabric(
    ref: str,
    *,
    variant: Literal["small", "large"] | None = None,
    config_clk: bool | None = None,
) -> Input:
    """Select the generated RTL of a particular FPGA configuration."""
    options: dict[str, str | bool] = {}
    if variant is not None:
        options["variant"] = variant
    if config_clk is not None:
        options["config_clk"] = config_clk
    return Input(ref, GeneratedRtl, "build", pin=True, options=options)


class FabricProvider(RtlProvider[GeneratedRtl]):
    interface = GeneratedRtl

    def sources(
        self,
        model: GeneratedRtl,
        *,
        target: str,  # noqa: ARG002 - Same RTL for all targets.
        context: BuildContext,  # noqa: ARG002 - Fixed RTL
    ) -> RtlInputs:
        return RtlInputs(files=(model.rtl,), tops=(model.top,))


FABRIC_RTL = RtlResolver(providers=(FabricProvider(),))


class Geometry(BaseModel, frozen=True):
    variant: Literal["small", "large"]
    config_clk: bool
    width: int
    height: int
    tracks: int
    bram: int
    clock_tiles: int
    tiles: tuple[str, ...]
    top: str


class DeviceDescriptor(Interface):
    id = "aegis.device"
    version = "1.0"
    descriptor = Artifact("device.json")

    @property
    def geometry(self) -> Geometry:
        return Geometry.model_validate_json(self.descriptor.read_bytes())


class FabricScripts(Interface):
    id = "aegis.scripts"
    version = "1.0"
    synth = Artifact("synthesis/synth.tcl")
    pnr = Artifact("physical/pnr.tcl")


class FpgaTechnology(Interface):
    id = "aegis.technology"
    version = "1.0"
    techmap = Artifact("synthesis/techmap.v")


class FabricContext(Context):
    @property
    def variant(self) -> str:
        return self.options["variant"]

    @property
    def config_clk(self) -> bool:
        return self.options["config_clk"] == "True"


def generate(ctx: FabricContext, directory: Path) -> Result:
    dart = shutil.which("dart")
    if not dart or not (ctx.recipe_dir / ".dart_tool/package_config.json").is_file():
        raise InvalidPackage(
            "Install Dart and run dart pub get --enforce-lockfile in projects/fabric"
        )
    # Run the prepared ROHD project directly. Only the producer needs the SDK.
    subprocess.run(  # noqa: S603 - Fixed local Dart entry point and Conan options.
        [dart, "bin/generate.dart", str(directory), ctx.variant, str(ctx.config_clk).lower()],
        cwd=ctx.recipe_dir,
        check=True,
        timeout=60,
    )
    descriptor = directory / "device.json"
    device = Geometry.model_validate_json(descriptor.read_bytes())
    if (device.variant, device.config_clk) != (ctx.variant, ctx.config_clk):
        raise InvalidPackage("Generated device does not match the requested Conan options")
    synth = directory / "synth.tcl"
    synth.write_text(f"hierarchy -top {device.top}\n")
    pnr = directory / "pnr.tcl"
    pnr.write_text(f"set fabric_width {device.width}\n")
    techmap = directory / "techmap.v"
    techmap.write_text(f"// Stub mapping for {device.tracks} routing tracks\n")
    return Result.combine(
        GeneratedRtl.create(rtl=directory / "fabric.sv", top=device.top),
        DeviceDescriptor.create(descriptor=descriptor),
        FabricScripts.create(synth=synth, pnr=pnr),
        FpgaTechnology.create(techmap=techmap),
    )


class FabricRecipe(PackageRecipe):
    result = (GeneratedRtl, DeviceDescriptor, FabricScripts, FpgaTechnology)
    transform = Transformation(FabricContext, generate)
