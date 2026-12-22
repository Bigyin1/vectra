# Compose Python extensions

[API](README.md) · [Interfaces](runtime.md#consumer-defined-readers) · [Stub Flow](../stub-flow.md)

An extension is an ordinary Python package. A flow imports the interfaces
and functions it needs. There is no registration step. The core can resolve
a Conan graph without installing the producer's Python flow.

| Distribution | Depends on | Provides |
| --- | --- | --- |
| [`vectra-rtl`](../../extensions/rtl/README.md) | Core | `RtlSources`, recipes, source list assembly and optional CLI tools |
| [`vectra-physical`](../../extensions/physical/src/vectra_physical) | Core | Netlists, layout and timing interfaces, graph queries |
| [`vectra-dft`](../../extensions/dft/src/vectra_dft) | Core | `DftRtl`, `ScanTcl`, `DftSimulation` and scan ancestry checks |
| [`vectra-cells`](../../extensions/cells/src/vectra_cells) | Core, physical | Cell labels and, with the `rtl` extra, memory and technology recipes |

The table shows dependencies within the Vectra workspace. In this checkout
`uv sync --frozen` installs the development environment. Use
`uv build --all-packages` to build separate wheels for deployment.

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

| Decision | Owner |
|---|---|
| Which package revisions to resolve and when to fetch files | Conan and Vectra |
| Which interfaces a tool needs | Its reader declares `requires_interfaces` |
| Which published versions and metadata the reader understands | The consuming extension implements `accepts_version()` and `validate_metadata()` |
| Which input plays a role, which graph branches to visit and how to combine their files | The flow uses input groups, predicates and tool-specific adapters |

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
from vectra_physical import PhysicalData, PhysicalInputs, PnRResult

build = ctx.build_inputs
inputs = PhysicalInputs(
    macros=(
        *build.group("macros").all(PnRResult),
        *build.group("memories").all(PhysicalData),
    ),
    libraries=build.group("technology").all(PhysicalData),
)
macro_lefs = inputs.lef.macros
library_lefs = inputs.lef.libraries
```

## Combine independently developed interfaces

The PnR tool reads a physical netlist and an optional scan script. The DFT
helper accepts a generic package and checks its identity in the script's
build history. Multiple scripts or unrelated results raise `InvalidPackage`.

```python
from vectra_dft import scan_tcl
from vectra_physical import Netlist

netlist = ctx.build_inputs.one(Netlist)
scan = scan_tcl(ctx, netlist)
script = scan.scan_tcl if scan else None
```

The two distributions can evolve independently. The flow owns its commands,
transformations, naming conventions and pin policy.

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
