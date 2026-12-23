# Follow an SoC through Stub Flow

[Recipes](../examples/stub-flow/projects) · [Run the example](advanced/stub-run.md)

The [flow](../examples/stub-flow/src/vectra_stub_flow) uses Python functions
in place of EDA tools. Its [synthesis example](api/extensions.md#use-synthesis-without-a-flow)
also runs independently of Stub Flow. It publishes real Conan packages. Each row describes
a direct request. The projects choose versions in their own `conanfile.py`.

| Consumer | Inputs |
| --- | --- |
| CPU DFT insertion | CPU RTL |
| CPU synthesis | CPU DFT RTL |
| CPU Scan Tcl | CPU synthesis |
| CPU PnR | CPU synthesis and Scan Tcl |
| CPU DFT simulation | CPU PnR |
| SoC RTL | CPU RTL, standard library, IRQ router, two memories and technology library, plus CPU PnR as a build input |
| SoC physical lint | The SoC RTL graph and the CPU layout selected by the RTL recipe |
| SoC synthesis | SoC DFT RTL, CPU PnR, both memories, technology library and backend scripts |
| SoC PnR | SoC synthesis and Scan Tcl, CPU PnR, both memories, technology library and backend scripts |

The [SoC RTL recipe](../examples/stub-flow/projects/soc/rtl/conanfile.py)
pairs the CPU's RTL and physical views in one declaration.

```python
from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro, rtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc--rtl"
    version = "1.0"
    inputs = (
        Macro("demo-cpu", rtl="1.0", pnr="1.0"),
        rtl.source("stdlib/1.0"),
    )
```

Use `rtl.source("demo-cpu--rtl/1.0")` for a standalone RTL dependency, whether it is
a soft IP or a hard macro. The [physical input policy](../examples/stub-flow/src/vectra_stub_flow/rtl/policy.py)
cuts branches tagged `hard-macro` or `compiled-memory` for synthesis,
DFT insertion and physical lint. Simulation includes their models.
Stub Flow owns this filter. The RTL extension runs the callbacks supplied by
the flow. The macro recipe sets `tags = ("hard-macro",)` and `fixed_top = True`.
These settings classify the release and fix its exported top independently.
The physical filter treats packages with unknown or absent tags as ordinary
RTL. Extend the flow predicate to recognize other vendors' labels. Direct
build inputs use the groups declared by `build.memory` and `build.technology` regardless
of package tags.
Preparing a recipe with a PnR package in
`rtl.source(...)` raises `InvalidPackage` because the expected result is `RtlSources`.

Use `Macro("demo-cpu", rtl="1.0", pnr="3.2")` to select `demo-cpu--rtl/1.0`
and `demo-cpu--pnr/3.2`. For custom names, supply both full references
by keyword, as in `Macro(rtl="cpu--source/1.0", pnr="cpu--layout/3.2")`.
Only explicit pairs appear in `HardMacro.MacroContext.macros`. The ordinary
lock includes both views. During preparation, Stub Flow checks that the
selected PnR was built from the selected RTL. Physical lint reads the layout
on demand. Declaring the pair does not run lint. For early development
without a layout, use `rtl.source("demo-cpu--rtl/1.0")`.
An editable view has no verifiable published history. Local runs warn about
the unchecked pair and publication rejects editable inputs.
The RTL team's [PhysicalModel](../examples/stub-flow/src/vectra_stub_flow/rtl/packages.py)
reads LEF and Liberty through the layout and timing interfaces. The backend publishes
the full layout using its own `PnRResult` class.
The RTL source list excludes development and build inputs.

Stub Flow keeps input declarations in `inputs` and imports the result
interfaces from [independent extensions](api/extensions.md). Qualify the names when both
occur together.

```python
from vectra_stub_flow import inputs
import vectra_physical as physical

declaration = inputs.Netlist.own("2.1")
netlist = ctx.build_inputs.one(physical.Netlist)
```

## Read data across different package types

A tool can use the same timing or layout interface for memories, technology
libraries and routed designs. Stub Flow collects them from direct inputs.

```python
import vectra_physical as physical

models = physical.libraries(ctx.build_inputs, corner="ss")
abstracts = physical.layouts(ctx.build_inputs)
```

A library recipe can set `payload = {"timing": {"corner": "ss"}}`.
Omit the filter to include models without a declared corner.

## Choose inputs by role

Use `.own(version)` for a previous stage of the current component. For
example, the PnR recipe for `demo-soc--pnr` can declare

```python
from vectra_stub_flow.inputs import Netlist, ScanTcl, build

inputs = (
    Netlist.own("2.1"),
    ScanTcl.own("1.2"),
    build.macro_pnr("demo-cpu/3.2"),
)
```

This selects `demo-soc--synth/2.1`, `demo-soc--scan-tcl/1.2` and
`demo-cpu--pnr/3.2`. Stub Flow expands these references before Conan
runs. Use `"2.1#abc123"` to select a recipe revision. The recipe needs
a [`component--stage` name](../examples/stub-flow/src/vectra_stub_flow/naming.py) for `.own()`. Duplicate inputs and dependencies
on the recipe itself are rejected after expansion.

The other relative roles are `Rtl.own(...)` for `rtl`, `DftRtl.own(...)`
for `dft-rtl` and `PnR.own(...)` for `pnr` in DFT simulation. Full references
such as `Netlist("demo-soc--synthesis/2.1")` also work.

`build.macro_pnr` selects an external layout. It accepts a component shorthand
or a full stage reference such as `build.macro_pnr("demo-cpu--layout/3.2")`.
For a standalone layout package, pass `build.macro_pnr(Ref("layout/3.2"))` with
`Ref` from `vectra.api.records`. Mixing `build.macro_pnr` and `PnR` raises an error.

The input helpers select the scope. Stub Flow
also assigns local group names. In a synthesis or DFT recipe, `Rtl.own(...)`
selects the `design` group. `build.memory(...)` and `build.technology(...)` select
`memories` and `technology`. All three packages can expose RTL, while
`ctx.build_inputs.group("design").one(RtlSources)` selects only the design.
The remaining groups are `macros`, `netlist`, `scan`, `layout` and `scripts`.
No extra arguments are required in project recipes.

Stub Flow defines the group names in [Groups](../examples/stub-flow/src/vectra_stub_flow/inputs/).
DFT insertion and synthesis share its [DesignContext](api/rtl.md#use-a-design-input).
Both read `ctx.rtl_sources`. Synthesis uses the DFT provider when the recipe
declares `DftRtl`. Declaring `Rtl` selects the original sources even when the
same package also publishes the transformed design.

Import `rtl` for RTL recipes and `build` for backend and DFT recipes from
`vectra_stub_flow.inputs`. Their functions immediately return typed inputs.
Using a helper from the wrong module fails while loading the recipe.
Stage references such as `Netlist.own(...)` need the consuming recipe's name
and expand when its class is defined.

| RTL recipe | Backend or DFT recipe |
|---|---|
| `rtl.source(...)` | `Rtl(...)` or `Rtl.own(...)` |
| `Macro(component, rtl=..., pnr=...)` | `build.macro_pnr(...)` |
| — | `DftRtl`, `Netlist`, `ScanTcl`, `PnR` |
| `rtl.memory(...)`, `rtl.technology(...)` | `build.memory(...)`, `build.technology(...)` |
| `rtl.scripts(...)` | `build.scripts(...)` |

In a `Macro` pair, RTL is a runtime input and PnR is a build input.
Only `rtl.scripts(...)` needs `lock --dev` among the RTL helpers.
Backend and DFT helpers declare build inputs. Conan checks shared versions
across the graph. Each stage declares the inputs it needs directly.

Stub Flow checks that previous stages of the current design have the same
component prefix as their consumer. Two standalone names are also accepted.
A `Macro` pair with two explicit prefixes must agree on the prefix.

The [SoC PnR recipe](../examples/stub-flow/projects/soc/backend/pnr/conanfile.py)
uses build inputs for its netlist, scan script, CPU layout, memories, technology
library and scripts. Its lint report separates `build_inputs` and runtime
`dependencies`. A consumer downloading the layout can inspect the build
graph without downloading the intermediate archives. Stub Flow uses
`ctx.build_dependencies(netlist).all(PnRResult)` to check that PnR and the
published synthesis result use the same direct macro layouts. This check
also catches a missing layout that would cause no Conan version conflict.

## Add an extension input

Use an ordinary `Input` alongside the built-in roles. For example, the
[standalone SDC extension](api/extensions.md#write-a-standalone-extension)
adds a private build dependency to synthesis.

```python
from examples.constraints import constraints
from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "cpu--synth"
    version = "1.0"
    inputs = (Rtl.own("1.0"), constraints("cpu-sdc/1.0"))
```

`Rtl.own("1.0")` selects `cpu--rtl/1.0`. The
`constraints()` function returns an `Input` with its own scope. Leave its group unset or choose a new name. Stub Flow reserves
the groups above for its built-in roles. The tool decides how to use the
path returned by `ctx.build_inputs.one(Constraints).sdc`.

## Consume external Soft IP

A published UART from another flow can be a regular runtime dependency.
Use its exact Conan reference. The package needs a compatible `vectra.rtl`
interface with Git sources and `sources.yaml` or packaged RTL under `rtl/`.

```python
from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl


class Soc(HardMacro.RtlRecipe):
    name = "soc--rtl"
    version = "1.0"
    inputs = (rtl.source("vendor-uart/2.1"),)
```

The consumer installs its own flow and RTL extension. The UART needs no
Stub Flow naming convention or tags. If it requires `vendor-fifo/1.0`
at runtime, the source list includes FIFO, UART and SoC in that order.
A shared FIFO appears once. Conflicting runtime versions fail during Conan
resolution. Conan resolves the producer's build requirements, but only runtime
inputs enter the RTL source list. Local groups and dev inputs stay with the producer.

## Inspect the RTL graph

The SoC combines several package formats. Inspect their metadata in one
dependency-first traversal before downloading any models.

```python
from vectra_rtl.filters import has_rtl_inputs
from vectra_stub_flow.rtl.policy import is_physical_block

packages = ctx.dependencies.topological(
    select=has_rtl_inputs,
    stop_at=lambda package: not has_rtl_inputs(package),
    metadata_only=True,
)
for package in packages:
    print(package.ref, is_physical_block(package))
```

This includes the technology library and both memories. CPU PnR stays
outside the RTL traversal. For a tool run, `ctx.sources(target="sim")`
selects the files and applies the target rules.

## CPU branches

Start with `demo-cpu--rtl/1.0`. The example contains multiple versions of some
generated packages. Follow the exact references in the chosen PnR recipe
back to its producers. The default SoC recipes request `demo-cpu--pnr/1.0`.
Publishing another PnR version leaves those declarations unchanged.

The flow asks `vectra_dft.scan_tcl()` to check that a supplied scan script
depends on the selected synthesis package. This uses the scan package's
build history. RTL simulation uses the RTL inputs. Vector simulation uses
the routed netlist and requires ATPG data on the routed design.
