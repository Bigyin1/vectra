# Experimental stub flow

`vectra-stub-flow` is a Python package with separate RTL, DFT, and backend
CLIs. The CPU and SoC examples each have one repository per team. The stages
publish packages tied to the same primary RTL release. The tool stubs write
reports with the file names passed to each stage. The Conan recipe records the
exact upstream references.
[Flow design](flow-design.md)

## A component's package chain

The nodes show stage commands and their published results. Physical
implementation consumes both the synthesis netlist and the scan Tcl script.
DFT simulation uses the routed netlist and the ATPG simulation data from the
backend result.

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

Synthesis and routing find the technology library through the exact RTL
revision selected by `upstream`. Both use Liberty and LEF. Routing also uses
GDS. Each backend recipe declares the shared Tcl package as its own input.

Dashed arrows show physical views retrieved by the backend using exact component releases. The CPU
backend result is selected by the exact revision of the CPU primary package.
For SRAM, `result` selects the memory package itself. The RTL CLI runs
physical lint. The end-to-end test puts the files in Conan packages, and flows
can access files on shared storage through the same `Record.files` interface.
[Publishing artifacts on shared storage](flow-design.md#publishing-and-local-development)

## Technology and SRAM recipes

`vectra_stub_flow.component_recipes` provides `TechnologyLibraryRecipe` and
`CompiledMemoryRecipe`. List the model files relative to `rtl/` in
`rtl_models`. In `rtl/sources.yaml`, each SRAM example declares its logical
top in `targets.synth.tops` and supplies one RTL model.

When the models live on NFS, list their absolute paths in `rtl/sources.yaml`.
List only the model files you want to embed in `rtl_models`. Leave it empty
if all models come from NFS. [Models on shared storage](sources-yaml.md#models-on-shared-storage)

```python
from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "demo.sram-256x32.mem.result"
    version = "1.0"
    rtl_models = ("sram_256x32.sv",)
    requires_packages = ("demo.techlib.tech.library/1.0",)
```

By default, the physical files are named `<component>.lib`, `<component>.lef`,
and `<component>.gds` and live next to `conanfile.py`. Use
`views = PhysicalViews(...)` to set `liberty`, `lef`, and `gds` to other paths
relative to the recipe. For a view on NFS, supply its absolute path and mark it
in `external`, for example `external=frozenset({PhysicalView.GDS})`.
`rtl publish` stores a reference to that file. Consumers use the same
properties for packaged and external views. [Technology recipe](../examples/stub-flow/projects/techlib/conanfile.py) · [SRAM recipe](../examples/stub-flow/projects/sram-256x32/conanfile.py)

## Using technology and SRAM packages in a stage

The stub-flow wrappers provide access to RTL models and physical views. Here,
`rtl` is the `RtlPackage` for the exact release selected through the stage's
`upstream` inputs.

```python
from vectra_stub_flow.packages import CompiledMemoryPackage, TechnologyLibrary

libraries = TechnologyLibrary.for_rtl(catalog, rtl, lockfile=recipe.lockfile)
memories = CompiledMemoryPackage.for_rtl(catalog, rtl, lockfile=recipe.lockfile)

for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = library.sources(catalog, "demo_inverter", target="verif")
```

Memory packages provide the same properties.
`memory.sources(catalog, target="verif")` returns the verification inputs for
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

Use a Conan home with a configured remote. When several remotes are enabled,
pass `--remote <name>` before the command. Run `lock` once the recipe's inputs
are available and commit the resulting `conan.lock` alongside the recipe.
From a recipe directory, omit the path to use `./conanfile.py`.

```sh
vectra-stub-rtl lock
vectra-stub-be lock examples/stub-flow/projects/soc/backend/synth/conanfile.py
```

`lock` runs Conan's `lock create` with the Flow's Conan home, default profiles,
and selected remote. It resolves the recipe afresh and writes `conan.lock`
next to it. Conan uses cached revisions when available. Run
`vectra-stub-rtl lock --update` to check the selected remote for newer
revisions. Create the lockfile before adding editable dependencies. `lock`
rejects an active editable configuration before it writes the file. RTL
developer commands can use the existing lock with editable sources.
A Flow can register the same command with `vectra.tools.cli.add_lock_command(app)`.

Use `tree` to see the dependencies selected for a recipe by Conan.

```sh
vectra-stub-rtl tree
vectra-stub-be tree --recipe examples/stub-flow/projects/soc/backend/synth/conanfile.py
```

The tree uses the recipe's `conan.lock`, configured profiles, remote, and
active editables. `(*)` marks a subtree shown earlier. `(editable)` marks a
workspace dependency. The command resolves recipe metadata without downloading
package binaries or checking out their source code. Register it in your flow
with `vectra.tools.cli.add_tree_command(app)`.

Conan selects the host and build profiles from `global.conf` or from
`CONAN_DEFAULT_PROFILE` and `CONAN_DEFAULT_BUILD_PROFILE`. If a fresh cache
needs a default profile, run `conan profile detect` with the same Conan home.
Commands such as `workspace init` and `workspace list` can run before a
profile is configured. Failed dependency resolution reports the cause from
Conan and leaves the existing lockfile in place.

RTL `lint` and `simulate` require compilation files or Verilog libraries.
Before publishing a Git-backed soft IP, the RTL CLI resolves its `default`
target with the selected Conan options and EDA vendor. Publication requires
exact recipe revisions for dependencies recorded in the lockfile.

Use the global `--log-level` option before the subcommand. `warning` is the
default. `quiet` keeps Conan errors visible, including the reasons for failed
uploads. `status` shows the selected Conan profiles, RTL targets and source
counts, stage execution, and package publication. `debug` adds details such
as the file sets selected for each component and artifact counts for
publication. `CONAN_LOG_LEVEL` overrides Conan's verbosity. Diagnostics go to
stderr, so commands such as `compile-inputs` can still be piped into other tools.

Use `--log-file` to append text diagnostics to a file at the selected log level.
They still appear on stderr, and stdout keeps the command's result. The option
is available on the team and workspace CLIs. A flow can expose the same
options with `vectra.tools.cli.LogLevelOption` and `LogFileOption` in its Typer
callback. Use `vectra.get_logger` for a named logger that follows those CLI
settings. An `info` message appears at `status` and `debug`.

```python
from vectra import get_logger

log = get_logger(__name__)
log.info("Running synthesis")
```

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log lock
```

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
| `vectra-stub-rtl` | `lock`, `tree`, `publish`, `lint`, `simulate`, `compile-inputs` |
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
`vectra-stub-workspace open demo.soc.be.netlist/1.0` opens the backend
checkout and registers `synth/`. DFT and backend publication record the exact
Git commit and recipe directory. Publish from a committed revision that
consumers can retrieve from Git.

After publishing the CPU backend result, run physical lint for the SoC from
the Vectra repository root. The command reads the SoC RTL recipe, selects
the `lint` target, and inherits the SoC design top from `default`.

```sh
vectra-stub-rtl --conan-home path/to/conan-home lint \
    --recipe examples/stub-flow/projects/soc/rtl/conanfile.py soc --physical
```

For RTL simulation, `simulate` uses the SoC's `sim` files and defines and
discovers both testbench tops from their filenames. The SoC requests
`verif` from its dependencies, with `default` as the fallback. Run
`simulate soc_tb` to select one testbench, or
`simulate -t sim-trace` to reuse the SoC's `sim` settings, select the
trace bench, and request `trace-model` from the IRQ router. For a recipe
outside the current directory, use `simulate --recipe path/to/conanfile.py soc_tb`.

The DFT and backend `lint` commands inspect the inputs of the selected
stage. Each tool stub receives inputs from its stage context and returns
paths keyed by output role. With `--publish`, the shared runtime packages the
files with exact references to their resolved inputs.
[Flow implementation](../examples/stub-flow/src/vectra_stub_flow) · [Project recipes](../examples/stub-flow/projects)
