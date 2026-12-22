# Aegis FPGA integration example

This small independent flow borrows the idea of two hardware routes from
[Aegis](https://github.com/LilithSemi/aegis/tree/dce7edc5706d6c2539fa2e17bdb7e3528c987e09).
[Intel ROHD](https://github.com/intel/rohd) builds a real SystemVerilog hierarchy
from the [Dart sources](projects/fabric/lib). The example uses its own small
fabric, geometry and projects.

**Only the fabric generator runs a hardware tool.** The PDK is illustrative.
Downstream transformations read actual package files and write JSON traces
containing input names and SHA-256 digests, including for files named `.gds`,
`.def`, `.v` or `.bin`. Those traces demonstrate data flow and cannot be
used for fabrication, programming a device or checking hardware correctness.

## Run locally

Use Dart SDK 3.11.2 and uv. From the Vectra repository root, run

```sh
uv sync --frozen
(cd examples/aegis-flow/projects/fabric && dart pub get --enforce-lockfile)
uv run --frozen pytest -m aegis tests/test_aegis_flow.py -q
```

The opt-in suite starts temporary Conan HTTP registries, copies the projects,
creates a lock per recipe, and publishes inputs before their consumers.
It runs both routes after moving the generator checkout and removing Dart
from the downstream PATH. No remote credentials, real PDK, EDA installs or
Aegis checkout are required. The default pytest selection excludes this suite.

To inspect just the generated HDL, run from [projects/fabric](projects/fabric)

```sh
dart bin/generate.dart .build/demo large true
```

## Declare inputs and validate a stage

The [input helpers](src/vectra_aegis_flow/inputs.py) bind each role to its
reader and the `build` scope. The example recipes share two ordered tuples.
`IMPLEMENTATION` selects Fabric and the PDK for synthesis, tile generation
and PnR. `TILES` selects the same three physical packages for PnR and GDS.

```python
from vectra_aegis_flow import inputs as build

# PnR
inputs = (*build.IMPLEMENTATION, build.netlist("aegis-synth/1.0"), *build.TILES)

# GDS assembly
inputs = (build.PDK, build.placement("aegis-pnr/1.0"), *build.TILES)
```

A recipe can supply its own selection with `build.pdk("lab-pdk/2.0")`
or `build.tiles("logic/1.0", "memory/2.0", "io/1.0")`. Each helper returns
a regular Vectra `Input` or a tuple of inputs.

Generators and tools such as synthesis use the standard `Context`.
The flow defines specialized contexts for recipe parameters and checks
that run during `catalog.prepare()`. For example, GDS assembly calls
`require_same_inputs(ctx, placement, Pdk, Tile)`. The [flow check](src/vectra_aegis_flow/compatibility.py)
compares the complete direct selections for each contract by recipe revision
and package ID. Order is irrelevant for compatibility. Diagnostics list
only differing packages, with resolved options when available.

## Four binaries from one recipe

Choose the fabric through the Conan host profile used during lock creation,
publication and consumption. For example, put these entries in its options section.

```ini
[options]
aegis-fabric/*:variant=large
aegis-fabric/*:config_clk=True
```

| Variant | Matrix | Tracks | BRAM models | Clock inputs |
| --- | --- | --- | --- | --- |
| small (default) | 4 × 4 | 1 | 2 | 1 |
| large | 8 × 8 | 4 | 8 | 2 |

`config_clk` defaults to `False`. Enabling it adds a configuration clock port.
The [recipe](projects/fabric/conanfile.py) keeps the same interfaces, top and
file names for all four package IDs. The binary contains the selected geometry
in `device.json`, generated `rtl/fabric.sv`, two example scripts and a techmap
placeholder. The Dart source stays with the producer.

A direct consumer can also choose its own defaults in the recipe.

```python
from vectra_aegis_flow import inputs as build

inputs = (build.fabric(build.FABRIC_REF, variant="large", config_clk=True), build.PDK)
```

The helper declares a `build` input with defaults for the Fabric options.
Conan resolves a shared Fabric configuration for the whole host graph.
Use a common profile when building several stages independently. A later
choice of configuration cannot create a missing binary of an earlier stage.

Keep the profile alongside the Conan locks. A lock records recipe revisions.
The option values select binaries. Each Fabric variant changes the package
IDs of synthesis, the tiles, PnR and GDS while preserving a single recipe
revision for each stage. The PDK stays unchanged. If only the small BRAM
binary exists, preparing large PnR fails before placement.

For configuration-specific data, read `device.json` from the selected binary.
The recipe metadata only describes interfaces and fields shared by all
variants. Use `catalog.context(ref).package` to inspect the selected package ID
and options, or `catalog.get(ref)` to fetch its files.

## Follow the files

```mermaid
flowchart LR
    F[ROHD fabric] --> T[Logic, BRAM and IO tiles]
    F --> S[Top synthesis]
    F --> P[Placement and routing]
    D[PDK] --> T & S & P & G & V
    S --> P
    T -->|LEF and Liberty| P
    T -->|GDS| G[GDS assembly]
    P -->|DEF| G
    G --> V[Physical verification]
    F --> R[RTL verification]
    F --> M[Mapping] & B[Bitstream] & X[Simulation]
    U[Blinky and constraints] --> M --> B --> X
```

The [recipes](projects) use ordinary Conan host requirements with Vectra's
`build` scope. The PDK and Blinky recipes simply package existing files.
The remaining recipes declare a transformation with the context it needs.

- [PnR](projects/pnr/conanfile.py) checks that the netlist and every tile
  used the selected Fabric and PDK. Each module in `device.json` must have
  exactly one tile.
- [GDS assembly](projects/gds/conanfile.py) checks its tiles against the
  published PnR inputs. It reads placement, tile and PDK files. Fabric is
  only a transitive build dependency here. Physical verification checks that
  its PDK matches the one used for GDS assembly.
- Mapping reads the technology map and device description. Bitstream generation
  and simulation each check the device used by the previous stage.

These checks also catch substitutions under different package names, which
Conan can legitimately resolve together. For example, inspect the layout
inputs of a published design without downloading any archives.

```python
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra_aegis_flow.physical import Placement, Tile

ctx = Catalog().context(Ref("aegis-gds/1.0"))
placement = ctx.build_dependencies(ctx.ref).one(Placement)
for tile in ctx.build_dependencies(placement).all(Tile):
    print(tile.module, tile.ref, tile.package_id)
```

The [provider](src/vectra_aegis_flow/fabric.py) exposes the packaged RTL directly
without a Git checkout or `sources.yaml`. For a published fabric, use the
same resolver as the synthesis and verification stages.

```python
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra_aegis_flow.fabric import FABRIC_RTL
from vectra_rtl import source_list

sources = source_list(Catalog(), Ref("aegis-fabric/1.0"), target="synth", resolver=FABRIC_RTL)
print(sources.tops, sources.files)
```

See the [integration tests](../../tests/test_aegis_flow.py) for the complete
publication sequence and the separate consumer caches.
