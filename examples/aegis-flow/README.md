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
from vectra_aegis_flow.fabric import fabric

inputs = (fabric("aegis-fabric/1.0", variant="large", config_clk=True),)
```

The helper declares a pinned build input for generated RTL. Host profile
settings override its defaults. Selecting Fabric in PnR only configures that
direct input. Use the same settings for each tile and synthesis.

Keep the profile alongside the Conan locks. Switching the profile changes
the package IDs of Fabric, the tiles, synthesis, PnR and GDS while preserving
their recipe revisions. The PDK stays unchanged. A missing tile configuration
stops resolution before the placement tool runs.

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

The diagram shows the main file transfers. The [recipes](projects) also declare
inputs used for consistency checks. Each tile pins its fabric and PDK.
The [PnR recipe](projects/pnr/conanfile.py) inherits those pins across the
three tile inputs and synthesis. Mixing a small BRAM with a large top fails
when creating the lock. The GDS stage additionally checks that the exact tile
revisions supplied for stream-out were used for placement.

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
