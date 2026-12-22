from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import DftRtl, build


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-soc--synth"
    version = "1.0"
    inputs = (
        DftRtl.own("1.0"),
        build.macro_pnr("demo-cpu/1.0"),
        build.memory("sram-256x32/1.0"),
        build.memory("sram-512x64/1.0"),
        build.technology("techlib/1.0"),
        build.scripts("backend-scripts/1.0"),
    )
