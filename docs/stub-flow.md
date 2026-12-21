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
from vectra_stub_flow.inputs import Macro, Rtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc--rtl"
    version = "1.0"
    inputs = (
        Macro(rtl="demo-cpu--rtl/1.0", pnr="demo-cpu--pnr/1.0"),
        Rtl("stdlib/1.0"),
    )
```

Use `Rtl("demo-cpu--rtl/1.0")` for a standalone RTL dependency, whether it is
a soft IP or a hard macro. The producer's `rtl_kind` determines how
`exclude_macros` treats it. Preparing a recipe with a PnR package in
`Rtl(...)` raises `InvalidPackage` because the expected result is `RtlPackage`.

Use `Macro(rtl=..., pnr=...)` when both references are known. Only these
explicit pairs appear in `HardMacro.MacroContext.macros`. A normal invocation gets
the RTL and `pnr=None`. Physical lint enables development inputs and checks
the PnR history against the selected CPU RTL before reading the layout.
The RTL team's [PhysicalModel](../examples/stub-flow/src/vectra_stub_flow/rtl/packages.py)
reads LEF and Liberty from `stub.layout` version `2.x`. The backend publishes
the full layout using its own `BackendResultPackage` class.
The RTL source list excludes development and build inputs.
The first recipe that selects a layout pins it in the regular lock.
The helpers `rtl()`, `dft_rtl()`, `netlist()`, `scan_tcl()` and `pnr()`
declare `build` inputs. A SoC stage inherits pins from other `demo-soc--`
stages it builds on. Use `pnr("demo-cpu--pnr/1.0", pin=True)` to fix the
CPU layout for later SoC stages. The CPU's own pins stay private.
When both references in `Macro` use `component--stage` names, their
component prefixes must match.

`Memory()` and `TechLib()` supply runtime models to RTL and private build
inputs to physical tools. By default both pin their selection for subsequent
steps. Use `TechLib("cells/1.0", pin=False)` or the same option on
`Memory` to keep a choice local. An inherited pin still applies.

The [SoC PnR recipe](../examples/stub-flow/projects/soc/backend/pnr/conanfile.py)
uses build inputs for its netlist, scan script, CPU layout, memories, technology
library and scripts. Its lint report separates `build_inputs` and runtime
`dependencies`. A consumer downloading the layout can inspect the build
history without resolving the intermediate packages.

## Inspect the RTL graph

The SoC combines several package formats. Inspect their metadata in one
dependency-first traversal before downloading any models.

```python
from vectra_rtl.filters import has_rtl_inputs, rtl_kind_of

packages = ctx.dependencies.topological(
    select=has_rtl_inputs,
    stop_at=lambda package: not has_rtl_inputs(package),
    metadata_only=True,
)
for package in packages:
    print(package.ref, rtl_kind_of(package))
```

This includes the technology library and both memories. CPU PnR stays
outside the RTL traversal. For a tool run, `ctx.sources(target="sim")`
selects the files and applies the target rules.

## CPU branches

Start with `demo-cpu--rtl/1.0`. The example contains multiple versions of some
generated packages. Follow the exact references in the chosen PnR recipe
back to its producers. The default SoC recipes request `demo-cpu--pnr/1.0`.
Publishing another PnR version leaves those declarations unchanged.

The flow checks that a supplied scan script depends on the selected
synthesis package. It uses `ctx.built_from(scan, netlist)` to check this
relationship in the scan package metadata. The flow also decides which physical files
to read. Simulation uses just the RTL inputs.
