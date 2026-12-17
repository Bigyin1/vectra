# Experimental stub flow

`vectra-stub-flow` is a Python package with separate RTL, DFT, and backend
CLIs. The CPU and SoC examples each have one repository per team. The stages
publish packages tied to the same primary RTL release. The tool stubs write
reports with the file names passed to each stage. The Conan recipe records the
exact upstream references.
[Flow design](flow-design.md)

## A component's package chain

The CPU and SoC recipes import `HardMacro` from `vectra_stub_flow`.
Their [RTL recipes](../examples/stub-flow/projects/cpu/rtl/conanfile.py)
inherit from `HardMacro.PrimaryRecipe`. Each downstream recipe uses the
same namespace for its base class and its `HardMacro.Stage` input keys.

The nodes show stage commands and their published results. The
[Route recipe](../examples/stub-flow/projects/cpu/backend/route-alt/conanfile.py)
specifies both the synthesis netlist version and the scan Tcl version.
DFT simulation uses the routed netlist and the ATPG simulation data from the
backend result. The dotted path skips DFT insertion. Each synthesis
recipe selects exactly one path.

```mermaid
---
config:
  layout: elk
  flowchart:
    curve: linear
  elk:
    lineHops: arc
---
flowchart TD
    rtl["RTL · publish<br/>Package with a Git commit"]
    dft_rtl["DFT · dft-rtl<br/>dft.sv"]
    synth["BE · synth<br/>netlist.v"]
    scan["DFT · scan-tcl<br/>scan.tcl"]
    route["BE · route<br/>GDS, Liberty, LEF<br/>routed.v and ATPG data"]
    sim["DFT · dft-sim<br/>vectors.json"]

    rtl --> dft_rtl --> synth --> scan --> route --> sim
    rtl -.-> synth
    synth --> route

    classDef rtlStage fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef dftStage fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef beStage fill:#dcfce7,stroke:#15803d,color:#052e16
    class rtl rtlStage
    class dft_rtl,scan,sim dftStage
    class synth,route beStage
```

## SoC dependencies

The SoC RTL recipe declares a CPU, the `stdlib` and `irq-router` soft IP
packages, a technology library, and two SRAM configurations. Each SRAM has a
primary package with its RTL model, Liberty, LEF, and GDS. A memory release
pins the exact technology library revision used to compile it. The `soc_tb`
testbench instantiates `demo_inverter`. The technology package supplies its
RTL model as part of the compilation inputs.

```mermaid
---
config:
  layout: elk
  flowchart:
    curve: linear
  elk:
    lineHops: arc
  # Keep physical-view links dotted when they carry an ELK line hop.
  themeCSS: |
    .edge-pattern-dotted { stroke-dasharray: 2 2 !important; }
---
flowchart LR
    stdlib["stdlib<br/>Soft IP"]
    irq["irq-router<br/>Soft IP"]
    cpu_rtl["CPU<br/>Primary RTL package"]
    cpu_be["CPU<br/>Backend result"]
    tech["Technology library<br/>RTL, Liberty, LEF, GDS"]
    memory["SRAM 256×32 and 512×64<br/>Two primary packages"]
    soc_rtl["SoC<br/>Primary RTL package"]
    soc_be["SoC<br/>synth / route"]
    lint["SoC RTL<br/>lint --physical"]
    scripts["Shared Tcl scripts"]

    stdlib --> cpu_rtl
    stdlib --> soc_rtl
    irq --> soc_rtl
    cpu_rtl --> soc_rtl
    cpu_rtl -->|CPU stages| cpu_be
    tech -->|Exact revision| memory
    tech -->|Shared dependency| soc_rtl
    memory -->|RTL models| soc_rtl
    soc_rtl -->|Through upstream| soc_be
    soc_rtl --> lint
    scripts -->|Stage dependency| soc_be
    cpu_be -.->|Liberty and LEF| lint
    memory -.->|Liberty and LEF| lint
    cpu_be -.->|Physical views| soc_be
    memory -.->|Physical views| soc_be
```

The RTL CLI passes an `RtlContext` to [RtlChecks](../examples/stub-flow/src/vectra_stub_flow/rtl/checks.py)
for lint and simulation. BE and DFT keep explicit Typer commands and use
[StageCommand](../examples/stub-flow/src/vectra_stub_flow/common/cli.py) to
inspect inputs or run a stage. Each tool extends
[StubStage](../examples/stub-flow/src/vectra_stub_flow/common/stage.py), which
adds Tcl scripts, physical inputs and JSON receipts to Vectra's
[`StageContext`](flow-design.md#implementing-a-stage).

[Synthesis and routing](../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
each resolve [PhysicalInputs](../examples/stub-flow/src/vectra_stub_flow/components/physical.py)
once using the exact RTL revision selected by `upstream`. Both pass Liberty
and LEF files from macros and technology libraries to their tools. Only Route
passes GDS files. Each recipe declares the shared Tcl package as a private
dependency. The DFT stages use their upstream results without resolving
physical views.

Dashed arrows show physical views retrieved by the backend using exact component releases. The CPU
backend result must match the revision and configuration of the CPU RTL.
SRAM supplies its physical views directly. The RTL CLI runs
physical lint. The end-to-end test puts the files in Conan packages, and flows
can access files on shared storage through the same `Record.files` interface.
[Publishing artifacts on shared storage](flow-design.md#publishing-and-local-development)

## CPU implementations

The example has three branches from the same CPU RTL. Publish the recipes in
each row from left to right, creating and committing the `conan.lock` beside
each recipe first. Use the same CLI stage names for the `-alt` and `-rtl` directories.

| Branch | DFT insertion | Synthesis | Scan Tcl | Route |
| --- | --- | --- | --- | --- |
| Original | `dft/dft-rtl` 1.0 | `backend/synth` 1.0 | `dft/scan-tcl` 1.0 | `backend/route` 1.0 |
| Alternative | `dft/dft-rtl-alt` 1.1 | `backend/synth-alt` 2.1 | `dft/scan-tcl-alt` 1.2 | `backend/route-alt` 3.2 |
| Direct RTL | — | `backend/synth-rtl` 4.0 | `dft/scan-tcl-rtl` 4.0 | `backend/route-rtl` 4.0 |

```mermaid
flowchart LR
    cpu["CPU RTL 1.0"] --> a["DFT 1.0"] --> b["Synth 1.0"]
    b --> c["Scan 1.0"] --> d["Route 1.0"]
    b --> d
    cpu --> e["DFT 1.1"] --> f["Synth 2.1"]
    f --> g["Scan 1.2"] --> h["Route 3.2"]
    f --> h
    cpu --> i["Synth 4.0"] --> j["Scan 4.0"] --> k["Route 4.0"]
    i --> k
```

From the SoC RTL checkout, run `vectra-stub-rtl stages demo-cpu` to see the
branches. With all three published and no lock or constraints, the flow
selects Route 4.0. Its [synthesis recipe](../examples/stub-flow/projects/cpu/backend/synth-rtl/conanfile.py)
takes the primary RTL directly and collects its synthesis sources. To use the first
branch, add this attribute to the SoC RTL recipe.

```python
    stage_constraints = {"demo-cpu": {HardMacro.Stage.DFT_RTL: "1.0"}}
```

```sh
vectra-stub-rtl stage-lock
vectra-stub-rtl lint soc --physical
```

Commit `vectra.lock` alongside the primary recipe and publish it. The backend
reads the snapshot from that primary revision through its own upstream graph.
Ordinary RTL simulation and lint skip branch selection.

The flow derives the CPU branch from the inputs of Route. DFT simulation
runs after Route and is outside this selection. If Route has not been
published, the snapshot contains `route: null`. Use `stage-lock --update`
when it becomes available. To switch branches, adjust the primary constraints
and run `stage-lock --refresh --component demo-cpu`. Republish the SoC primary
and update the upstream Conan locks before publishing new SoC stage results.

## Technology and SRAM recipes

`vectra_stub_flow.component_recipes` provides `TechnologyLibraryRecipe` and
`CompiledMemoryRecipe`. List the model files relative to `rtl/` in
`rtl_models`. In `rtl/sources.yaml`, each SRAM example declares its logical
top in `targets.synth.tops` and supplies one RTL model.

When the models live on NFS, list their absolute paths in `rtl/sources.yaml`.
List only the model files you want to embed in `rtl_models`. Leave it empty
if all models come from NFS. [Paths and include directories](sources-yaml.md#paths-and-include-directories)

```python
from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "sram-256x32"
    version = "1.0"
    rtl_models = ("sram_256x32.sv",)
    requires_packages = ("techlib/1.0",)
```

By default, the physical files are named `<component>.lib`, `<component>.lef`,
and `<component>.gds` and live next to `conanfile.py`. Use
`views = PhysicalViews(...)` to set `liberty`, `lef`, and `gds` to other paths
relative to the recipe. For a view on NFS, supply its absolute path and mark it
in `external`, for example `external=frozenset({PhysicalView.GDS})`.
`rtl publish` stores a reference to that file. Consumers use the same
properties for packaged and external views. [Technology recipe](../examples/stub-flow/projects/techlib/conanfile.py) · [SRAM recipe](../examples/stub-flow/projects/sram-256x32/conanfile.py)

## Using technology and SRAM packages in a stage

Both RTL checks and downstream tools use the same context API. Inside
a stage, `context` is the stage instance. Vectra finds the exact primary
through its upstream inputs.

```python
from vectra_stub_flow.packages import CompiledMemoryPackage, TechnologyLibrary

libraries = context.dependencies(TechnologyLibrary)
memories = context.dependencies(CompiledMemoryPackage)

for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = library.sources(context.catalog, "demo_inverter", target="verif")
```

Memory packages provide the same properties.
`memory.sources(context.catalog, target="verif")` returns the verification inputs for
the logical top recorded at publication.

## Running the example

Run the end-to-end test from the Vectra repository root. It creates separate
Git repositories from the example projects, starts a local Conan server, and
checks publication, package retrieval, linting, and simulation source lists.

```sh
uv sync --frozen
uv run --frozen pytest tests/test_stub_flow.py
```

To run the stages manually, install the CLI in the Conan Python environment.

```sh
uv pip install --no-deps -e examples/stub-flow
source .venv/bin/activate
```

Configure a Conan home and a remote for the example. See the
[CLI reference](cli.md) for workspace, dependency inspection, and logging
options. Create and commit each recipe's lockfile before running the stages.

```sh
vectra-stub-rtl lock
vectra-stub-be lock examples/stub-flow/projects/soc/backend/synth/conanfile.py
```

RTL `lint` and `simulate` require compilation files or Verilog libraries.
Run the required builds and checks as separate CI steps for the targets
and tools chosen by the flow. Gate `vectra-stub-rtl publish` on their success.
Publication exports and uploads the prepared package without resolving RTL
File Sets, invoking source hooks or running PySlang. A hard macro or compiled
memory still records its logical top from `sources.yaml`. Conan dependencies
must have exact recipe revisions in the lockfile.

Publish the technology library first, then prepare the SRAM lockfiles so they
pin its published revision. The technology example uses `track_sources = True`.
Commit its `sources.yaml`, RTL models, and lockfile to a Git checkout with a
reachable upstream. Run these commands from the Vectra repository root.

```sh
projects=examples/stub-flow/projects
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/techlib/conanfile.py"
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/sram-256x32/conanfile.py"
vectra-stub-rtl --conan-home path/to/conan-home publish "$projects/sram-512x64/conanfile.py"
```

The CLI calls `PackageRecipe.publish()` to package Liberty, LEF, and GDS. The
technology library points to its RTL models in Git. The SRAM packages ship
their prepared RTL models with the physical views.

Use a Git checkout with a reachable upstream to publish `stdlib`,
`irq-router`, and the CPU and SoC RTL packages. Publish the soft IP packages
with the same CLI, run the CPU route, then run the SoC route. Before the
backend stages of SoC, publish the shared Tcl package with
`catalog.read_recipe(path).publish(catalog)`. The CPU and SoC recipes live in
`rtl/`, `dft/<stage>/`, and `backend/<stage>/`.

| CLI | Commands |
|---|---|
| `vectra-stub-rtl` | `lock`, `tree`, `stages`, `stage-lock`, `publish`, `lint`, `simulate`, `slang` |
| `vectra-stub-dft` | `lock`, `tree`, `dft-rtl`, `scan-tcl`, `dft-sim`, `lint` |
| `vectra-stub-be` | `lock`, `tree`, `synth`, `route`, `lint` |
| `vectra-stub-workspace` | `open`, `add`, `list`, `remove`, `init` |

DFT and backend stage commands run locally by default. Each run gets a
directory under `.build/` next to the recipe and prints the output paths by
role. For example, run synthesis from the Vectra repository root.

```sh
vectra-stub-be --conan-home path/to/conan-home synth \
    examples/stub-flow/projects/soc/backend/synth/conanfile.py
```

Add `--publish` to publish a stage result for downstream consumers. Use this
flag for each DFT and backend stage when publishing the CPU and SoC routes.
Both modes resolve inputs through the stage's `conan.lock` and check that
the tool returned all required output roles. Packaged outputs must exist as
regular files. For shared-storage outputs, the CLI checks the absolute path
without opening the file, so a worker can run this check without the mount.

With the Conan home configured,
`vectra-stub-workspace open demo-soc-synth/1.0` opens the backend
checkout and registers `synth/`. DFT and backend publication record the exact
Git commit and recipe directory. Publish from a committed revision that
consumers can retrieve from Git.

After publishing the CPU backend result, run physical lint for the SoC from
the Vectra repository root. The command reads the SoC RTL recipe, selects
the `lint` target, and uses the design top declared for that target.

```sh
vectra-stub-rtl --conan-home path/to/conan-home lint \
    --recipe examples/stub-flow/projects/soc/rtl/conanfile.py soc --physical
```

For RTL simulation, `simulate` uses the SoC's `sim` files and defines and
discovers both testbench tops from their filenames. The SoC requests
`verif` from its dependencies, with `default` as the fallback. Run
`simulate soc_tb` to select one testbench, or
`simulate -t sim-trace` to select the explicit trace configuration and request `trace-model` from the IRQ router. For a recipe
outside the current directory, use `simulate --recipe path/to/conanfile.py soc_tb`.

The DFT and backend `lint` commands inspect the inputs of the selected
stage. Each tool stub receives inputs from its stage context and returns
paths keyed by output role. With `--publish`, the shared runtime packages the
files with exact references to their resolved inputs.
[Flow implementation](../examples/stub-flow/src/vectra_stub_flow) · [Project recipes](../examples/stub-flow/projects)
