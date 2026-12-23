from vectra.api import ComponentKind, RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.soc"
    version = "1.0"
    component_kind = ComponentKind.HARD_MACRO
    # Optional CPU layout for local physical checks.
    test_requires = "demo.cpu.be.result/3.0"
    requires = (
        "demo.cpu/1.0",
        "demo.stdlib/1.0",
        "demo.irq-router/1.0",
        "demo.sram-256x32.mem.result/1.0",
        "demo.sram-512x64.mem.result/1.0",
        "demo.techlib.tech.library/1.0",
    )
