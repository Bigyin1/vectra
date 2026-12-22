# Compose Python extensions

[API](README.md) · [Interfaces](runtime.md#consumer-defined-readers) · [Stub Flow](../stub-flow.md)

An extension is an ordinary Python package. A flow imports the interfaces
and functions it needs. There is no registration step. The core can resolve
a Conan graph without installing the producer's Python flow.

| Distribution | Depends on | Provides |
| --- | --- | --- |
| [`vectra-rtl`](../../extensions/rtl/README.md) | Core | `RtlSources`, recipes, source list assembly and optional CLI tools |
| [`vectra-physical`](../../extensions/physical/src/vectra_physical) | Core | Netlists, layout and timing interfaces, graph queries |
| [`vectra-dft`](../../extensions/dft/src/vectra_dft) | Core | DFT results and scan ancestry checks. Optional RTL adapter and simulation inputs |
| [`vectra-cells`](../../extensions/cells/src/vectra_cells) | Core, physical | Cell labels and, with the `rtl` extra, memory and technology recipes |

The table shows dependencies within the Vectra workspace. In this checkout
`uv sync --frozen` installs the development environment. Use
`uv build --all-packages` to build separate wheels for deployment.

## Write a standalone extension

The [SDC example](../../examples/constraints.py) depends only on Vectra.
It defines a file contract, a recipe that publishes `design.sdc` and an
optional shortcut for consumers. The shortcut is a regular Python function.

```python
from vectra.api.recipes import Input
from vectra.api.runtime import Artifact, Interface


class Constraints(Interface):
    id = "example.sdc"
    version = "1.0"
    sdc = Artifact("constraints.sdc")


def constraints(ref: str) -> Input:
    return Input(ref, Constraints, "build")
```

In this checkout, put the producer's `conanfile.py` next to `design.sdc`.
For a separate project, move the example module into an importable Python
package and adjust the imports.

```python
from examples.constraints import ConstraintsRecipe


class Recipe(ConstraintsRecipe):
    name = "cpu-sdc"
    version = "1.0"
```

After publishing the producer, a consumer can use the shortcut directly.

```python
from examples.constraints import constraints
from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "analysis"
    version = "1.0"
    inputs = (constraints("cpu-sdc/1.0"),)
```

In the tool or transformation, import `Constraints` and read
`ctx.build_inputs.one(Constraints).sdc` to obtain the local path. Vectra
checks compatibility when preparing the recipe and fetches the file on
demand. The same shortcut works [alongside Stub Flow roles](../stub-flow.md#add-an-extension-input).

## Use synthesis without a flow

The [standalone example](../../examples/stub-tools/src/vectra_stub_tools/synthesis.py)
ships in the `vectra-stub-tools` wheel. It depends only on Vectra, RTL and
physical interfaces. Its stub writes a JSON record of the selected inputs
to the netlist path. It does not synthesize hardware.

```python
from vectra.api.recipes import Input
from vectra_physical import TimingModels
from vectra_rtl import RtlSources
from vectra_stub_tools.synthesis import SynthesisRecipe


class Recipe(SynthesisRecipe):
    name = "mapped"
    version = "1.0"
    inputs = (
        Input("core/1.0", RtlSources, "build"),
        Input("library/1.0", TimingModels, "build"),
    )
```

The standalone recipe uses the default `Context`. Its `synthesis_inputs(ctx)`
function selects one direct build input declared with the RTL interface and
requests the `synth` target. Zero or multiple designs produce an error before
file downloads. It selects Liberty and LEF through the timing and layout
interfaces requested by the recipe. A library declared with `TimingModels`
can also publish RTL models without becoming a second design.

```python
inputs = ctx.build_inputs
design = inputs.one(RtlSources, declared_only=True)
libraries = inputs.all(TimingModels, declared_only=True)
```

Omit `declared_only` to discover every provider, including a library's
optional RTL models. If two declared RTL inputs serve different purposes,
the caller can select one by name or [input group](runtime.md#query-dependencies).

The tool consumes `SynthesisInputs`. A developer can supply a source list
directly without creating a catalog or loading a recipe.

```python
from pathlib import Path
from vectra_rtl import SourceList
from vectra_stub_tools.synthesis import SynthesisInputs, synthesize

sources = SourceList((Path("core.sv"),), target="synth")
result = synthesize(SynthesisInputs(sources=sources), Path("out"))
```

[Stub Flow](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
calls the same function with its own selection of original or DFT RTL,
macro views, libraries and Tcl scripts. Its CLI and development tools can
inspect `ctx.synthesis_inputs` before launching the transformation.

## Query a dependency graph

A tool that only needs Liberty can import one extension. Pass the input
group that the tool is allowed to see.

```python
import vectra_physical as physical

models = physical.libraries(ctx.build_inputs, corner="ss", transitive=True)
liberty = [model.liberty for model in models]
```

By default, `libraries()` and `layouts()` inspect direct inputs. With
`transitive=True` they also follow runtime dependencies in dependency order.
A shared dependency appears once. The corner filter uses metadata before
fetching archives. A parent without the requested corner can still have
matching children. Omit `corner` to include unlabelled timing models.

## Divide responsibility between Vectra and extensions

The following split is one example. A standalone tool can make the same
choices in its own Python code. Vectra has no required flow class, registry,
package naming convention or set of group names.

| Decision | Owner in this example |
|---|---|
| Package names, versions and options to request | The project recipe |
| Input groups, naming conventions, pinning and CLI commands | The flow |
| Package revisions and dependency conflicts | Conan |
| Graph queries, history, interface checks and lazy access to files | Vectra |
| Which interfaces a tool needs | The tool requests individual interfaces or a composite reader with `requires_interfaces` |
| Which published versions and metadata the reader understands | The consuming extension implements `accepts_version()` and `validate_metadata()` |
| How to turn selected packages into tool inputs | Extensions supply algorithms and the flow chooses traversal rules and adapters |

Vectra checks the requested IDs and invokes the consumer's compatibility
rules. Two extensions can share an interface without importing each other.
They must agree on artifact roles, metadata and their meaning. When the data
formats differ, the consumer can provide an [RTL adapter](rtl.md#adapt-another-format)
or a separate transformation.

## Supply inputs to a tool

The [example flow](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py)
selects macros, memories and libraries by their declared groups. A third-party
memory can supply the same timing and layout interfaces as a technology library.
The project decides which group receives it, even when the producer omits tags.

```python
from vectra_physical import PhysicalInputs

build = ctx.build_inputs
inputs = PhysicalInputs.from_groups(
    macros=build.group("macros"),
    memories=build.group("memories"),
    libraries=build.group("technology"),
)
macro_lefs = inputs.lef.macros
library_lefs = inputs.lef.libraries
```

Vectra supplies the group lookup. The flow assigns names to the direct inputs
in its recipe. The physical extension accepts the resulting groups under any
names. It puts routed macros before memories and keeps libraries separate.
For other arrangements construct `PhysicalInputs(macros=..., libraries=...)`
directly from tuples of `PhysicalData`.

## Combine independently developed interfaces

The PnR tool reads a physical netlist and an optional scan script. The DFT
helper accepts a generic package and checks its identity in the script's
build history. Multiple scripts or unrelated results raise `InvalidPackage`.

```python
from vectra_dft import scan_tcl
from vectra_physical import Netlist

netlist = ctx.build_inputs.one(Netlist)
scan = scan_tcl(ctx, netlist, scripts=ctx.build_inputs.group("scan"))
script = scan.scan_tcl if scan else None
```

The base `vectra-dft` wheel requires only Vectra. Install the extras used by
your tools.

- `vectra-dft[rtl]` provides `vectra_dft.rtl.DftRtlProvider`. It reads the
  `dft-rtl` artifact and contributes it to the [RTL source list](rtl.md#use-a-design-input).
- `vectra-dft[physical]` provides `simulation_inputs()`. It checks the selected
  routed design for ATPG data before fetching files.

```python
from vectra_dft.physical import simulation_inputs
from vectra_physical import RoutedDesign

layout = ctx.build_inputs.group("implementation").one(RoutedDesign)
simulation = simulation_inputs(layout)
run_tool(simulation.routed_netlist, simulation.atpg_data)
```

The example chooses the group `implementation`. Stub Flow uses `layout`,
requests a full `PnRResult` and checks the component name. Both flows can
use the same DFT helper without sharing their group names.

## Use a recipe without Stub Flow

```python
from vectra_cells.recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "sram-256x32"
    version = "1.0"
    rtl_models = ("sram_256x32.sv",)
    requires = ("techlib/1.0",)
```

See the [SRAM project](../../examples/stub-flow/projects/sram-256x32)
for the expected file layout. `TechnologyLibraryRecipe` and
`CompiledMemoryRecipe` publish RTL and physical data in one Conan package.

## Migrating an existing example

Import physical and DFT interfaces from `vectra_physical` and `vectra_dft`.
Use `vectra_physical.PhysicalData` for timing and layout and
`vectra_rtl.RtlSources` for RTL models. Each reader checks only the interfaces
it uses. A change to the RTL version leaves the physical reader usable.
Install `vectra-cells[rtl]` for publishers of cell models.
Recipe bases remain in `vectra_cells.recipes`. The independent extensions use these IDs.

| Former ID | Current ID |
|---|---|
| `stub.netlist` | `vectra.physical.netlist` |
| `stub.layout` | `vectra.physical.routed-design` |
| `stub.dft-rtl` | `vectra.dft.rtl` |
| `stub.scan-tcl` | `vectra.dft.scan-tcl` |
| `stub.dft-simulation` | `vectra.dft.simulation` |

Use `requires_interfaces` on consumer readers. Conan recipe dependencies
still use `requires`. Move classification into [flow selection rules](runtime.md#package-tags).
Published build histories that contain tags inside pin entries must be regenerated.
Package-level tags remain valid.

There are no aliases for the old IDs. Republish affected inputs in dependency
order and refresh consumer locks before publishing their results. Interface
format versions and the IDs `vectra.rtl`, `vectra.timing` and
`vectra.physical.layout` stay unchanged.
