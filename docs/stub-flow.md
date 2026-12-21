# Follow an SoC through Stub Flow

[Recipes](../examples/stub-flow/projects) · [Run the example](advanced/stub-run.md)

The [flow](../examples/stub-flow/src/vectra_stub_flow) uses Python functions
in place of EDA tools. It publishes real Conan packages. Each row describes
a direct request. The projects choose versions in their own `conanfile.py`.

| Consumer | Inputs |
| --- | --- |
| CPU DFT insertion | CPU RTL |
| CPU synthesis | CPU DFT RTL |
| CPU Scan Tcl | CPU synthesis |
| CPU PnR | CPU synthesis and Scan Tcl |
| CPU DFT simulation | CPU PnR |
| SoC RTL | CPU RTL, standard library, IRQ router, two memories and technology library |
| SoC physical lint | The same RTL graph plus CPU PnR as a development input |
| SoC synthesis | SoC DFT RTL, CPU PnR, both memories, technology library and backend scripts |
| SoC PnR | SoC synthesis and Scan Tcl, CPU PnR, both memories, technology library and backend scripts |

The [SoC RTL recipe](../examples/stub-flow/projects/soc/rtl/conanfile.py)
pairs the CPU's RTL and physical views in one declaration.

```python
from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro, SoftRtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc"
    version = "1.0"
    inputs = (
        Macro(rtl="demo-cpu/1.0", pnr="demo-cpu-pnr/1.0"),
        SoftRtl("stdlib/1.0"),
    )
```

`HardMacro.MacroContext.macros` provides each pair. A normal invocation gets
the RTL and `pnr=None`. Physical lint enables development inputs and checks
the PnR history against the selected CPU RTL before reading the layout.
The RTL source list excludes development and build inputs.
An explicit `pnr` pins the layout in the regular lock. Omit it until the
layout is available. The first recipe that selects it establishes the pin.
The flow also propagates memory and technology library constraints.
Conan rejects conflicting selections even across DFT and synthesis.
Internal RTL utilities, scripts and intermediate results stay private
to their consumers.

The [SoC PnR recipe](../examples/stub-flow/projects/soc/backend/pnr/conanfile.py)
uses build inputs for its netlist, scan script, CPU layout, memories, technology
library and scripts. Its lint report separates `build_inputs` and runtime
`dependencies`. A consumer downloading the layout can inspect the build
history without resolving the intermediate packages.

## CPU branches

Start with `demo-cpu/1.0`. The example contains multiple versions of some
generated packages. Follow the exact references in the chosen PnR recipe
back to its producers. The default SoC recipes request `demo-cpu-pnr/1.0`.
Publishing another PnR version leaves those declarations unchanged.

The flow checks that a supplied scan script depends on the selected
synthesis package. It uses `ctx.built_from(scan, netlist)` to check this
relationship in the scan package metadata. The flow also decides which physical files
to read. Simulation uses just the RTL inputs.
