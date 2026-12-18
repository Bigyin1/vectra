# Example flow for a system on chip

[Documentation](README.md) · [Run the example](advanced/stub-run.md) · [Flow source](../examples/stub-flow/src/vectra_stub_flow)

The experimental `vectra-stub-flow` package exposes separate RTL, DFT and
backend CLIs. Its Python stubs write the names of the files they receive.
The integration test publishes real Conan packages and retrieves them from
independent clients, so you can trace the handoffs without EDA tools.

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
    cpu_rtl["CPU<br/>RTL package"]
    cpu_be["CPU<br/>Implementation"]
    tech["Technology library<br/>RTL, Liberty, LEF, GDS"]
    memory["SRAM 256×32 and 512×64<br/>Two model packages"]
    soc_rtl["SoC<br/>RTL package"]
    soc_synth["SoC synthesis"]
    soc_route["SoC implementation"]
    scripts["Shared Tcl scripts"]

    stdlib --> cpu_rtl
    stdlib --> soc_rtl
    irq --> soc_rtl
    cpu_rtl --> soc_rtl
    cpu_rtl -->|CPU stages| cpu_be
    tech -->|Exact revision| memory
    tech -->|Shared dependency| soc_rtl
    memory -->|RTL models| soc_rtl
    soc_rtl -->|Through DFT| soc_synth
    soc_synth -->|Netlist| soc_route
    scripts --> soc_synth
    scripts --> soc_route
    cpu_be -.->|Liberty and LEF| soc_synth
    memory -.->|Liberty and LEF| soc_synth
    cpu_be -.->|Liberty, LEF, GDS| soc_route
    memory -.->|Liberty, LEF, GDS| soc_route
```

Solid arrows show shared dependencies and stage inputs. Dotted arrows show
the physical views requested by the SoC stages. The CPU supplies
those views through its implementation stage. SRAM supplies them directly. Each memory pins
the technology revision used to compile it.

## A component's package chain

The CPU and SoC recipes import `HardMacro` from `vectra_stub_flow`.
Their [RTL recipes](../examples/stub-flow/projects/cpu/rtl/conanfile.py)
inherit from `HardMacro.PrimaryRecipe`. Each downstream recipe uses the
same namespace for its base class and its `HardMacro.Stage` input keys.

The nodes show stages and their published results. The implementation stage
uses the CLI command and package key `route` in this example. Its
[recipe](../examples/stub-flow/projects/cpu/backend/route-alt/conanfile.py)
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
    route["BE · PnR<br/>GDS, Liberty, LEF<br/>routed.v and ATPG data"]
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

The implementation is the final result used by consumers. DFT simulation can produce a
separate verification result without changing the implementation selected by the SoC.

## CPU implementations

The example has three branches from the same CPU RTL. Publish the recipes in
each row from left to right, creating and committing the `conan.lock` beside
each recipe first. Use the same CLI stage names for the `-alt` and `-rtl` directories.

| Branch | DFT insertion | Synthesis | Scan Tcl | Implementation |
| --- | --- | --- | --- | --- |
| Original | `dft/dft-rtl` 1.0 | `backend/synth` 1.0 | `dft/scan-tcl` 1.0 | `backend/route` 1.0 |
| Alternative | `dft/dft-rtl-alt` 1.1 | `backend/synth-alt` 2.1 | `dft/scan-tcl-alt` 1.2 | `backend/route-alt` 3.2 |
| Direct RTL | — | `backend/synth-rtl` 4.0 | `dft/scan-tcl-rtl` 4.0 | `backend/route-rtl` 4.0 |

```mermaid
---
config:
  layout: elk
  flowchart:
    curve: linear
  elk:
    lineHops: arc
---
flowchart LR
    cpu["CPU RTL 1.0"] --> a["DFT 1.0"] --> b["Synth 1.0"]
    b --> c["Scan 1.0"] --> d["PnR 1.0"]
    b --> d
    cpu --> e["DFT 1.1"] --> f["Synth 2.1"]
    f --> g["Scan 1.2"] --> h["PnR 3.2"]
    f --> h
    cpu --> i["Synth 4.0"] --> j["Scan 4.0"] --> k["PnR 4.0"]
    i --> k
```

From the SoC RTL checkout, run `vectra-stub-rtl stages demo-cpu` to see the
branches. With all three published and no lock or constraints, the flow
selects implementation 4.0. Its [synthesis recipe](../examples/stub-flow/projects/cpu/backend/synth-rtl/conanfile.py)
takes the primary RTL directly and collects its synthesis sources. To use the first
branch, add this attribute to the SoC RTL recipe.

```python
stage_constraints = {"demo-cpu": {HardMacro.Stage.DFT_RTL: "1.0"}}
```

```sh
vectra-stub-rtl stage-lock
vectra-stub-rtl stages demo-cpu --verbose
```

Commit `vectra.lock` alongside the primary recipe and publish it. The backend
reads the snapshot from that primary revision through its own upstream graph.
Ordinary RTL simulation and lint skip branch selection.

The flow derives the CPU branch from the inputs to PnR. DFT simulation
runs after PnR and is outside this selection. If the implementation is still
pending, the snapshot contains `route: null`. Use `stage-lock --update`
when it becomes available. To switch branches, adjust the primary constraints
and run `stage-lock --refresh --component demo-cpu`. Republish the SoC primary
and update the upstream Conan locks before publishing new SoC stage results.

See [how Vectra selects results](advanced/selection.md) for partial snapshots
and updates across repositories.

## Where to look in the code

The RTL CLI passes an `RtlContext` to [RtlChecks](../examples/stub-flow/src/vectra_stub_flow/rtl/checks.py)
for lint and simulation. BE and DFT keep explicit Typer commands and use
[StageCommand](../examples/stub-flow/src/vectra_stub_flow/common/cli.py) to
inspect inputs or run a stage. Each tool extends
[StubStage](../examples/stub-flow/src/vectra_stub_flow/common/stage.py), which
adds Tcl scripts, physical inputs and JSON receipts to Vectra's
[`StageContext`](advanced/stages.md).

[Synthesis and PnR](../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
each resolve [PhysicalInputs](../examples/stub-flow/src/vectra_stub_flow/components/physical.py)
once using the exact RTL revision selected by `upstream`. Both pass Liberty
and LEF files from macros and technology libraries to their tools. Only PnR
passes GDS files. The SoC backend recipes declare shared Tcl scripts as a private
dependency. The DFT stages use their upstream results without resolving
physical views.

See [technology and SRAM recipes](advanced/component-inputs.md#technology-and-sram-recipes)
for packaging and shared storage, or [run the example](advanced/stub-run.md).
