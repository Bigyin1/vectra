# Organizing a hardware flow with Vectra

[Project plan](plan.md) · [Experimental stub flow](stub-flow.md)

## Where to start

| Module | Responsibility |
| --- | --- |
| `vectra.api.recipes` | Declare primary packages, direct inputs and alternative stages with `one_of`. |
| `vectra.api.runtime` | Access typed dependencies, run tools and validate outputs. |
| `vectra.api.stages` | Select a compatible implementation and freeze its history. |
| `vectra.api.rtl` and `vectra.api.slang` | Prepare RTL inputs and run explicit compilation checks. |
| `vectra.tools.cli` | Register [reusable Typer commands](cli.md#register-the-commands-in-a-flow). |

## One component across repositories

The full Conan name of a primary package identifies its component. Names such
as `fifo`, `demo-cpu` and `acme.ip.cpu` are valid. Vectra treats punctuation
as part of the name. The flow defines its own stage keys and package names.

| Recipe base | Use |
| --- | --- |
| `PackageRecipe` | Standalone resources such as shared Tcl scripts |
| `ComponentRecipe` | A primary package that owns dependency constraints and an optional `vectra.lock` |
| `RtlRecipe` | A primary with `sources.yaml` and RTL inputs, soft IP by default |
| `StageRecipe` | A result of a specific stage of one component |

The stub flow groups its [hard macro recipes](../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
and stage identifiers under `HardMacro`. Its primary recipe extends
`RtlRecipe` and sets `component_kind = ComponentKind.HARD_MACRO`.
Hard macros and compiled memories declare one logical top across synthesis,
FPGA and verification targets in `sources.yaml`.

The flow sets `stage` on each stage recipe and `primary_stage` on their shared
base. The default primary key is `"primary"`. The stub uses `HardMacro.Stage.RTL`.
In `conanfile.py`, declare the version of every input that the stage consumes.
Route needs both versions even though Scan Tcl already depends on Synth.

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.RouteRecipe):
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        HardMacro.Stage.SYNTH: "2.1",
        HardMacro.Stage.SCAN_TCL: "1.2",
    }
    requires_packages = ("backend-scripts/1.0",)
```

The recipe above publishes `demo-cpu-route/3.2`. Override the static method
`package_name(component, stage)` on the flow's common stage base to change
the default `<component>-<stage>` convention. Vectra applies this rule to both upstream references and stage selection. Primary inputs use the component
name directly. All stage names must resolve to distinct packages.

When all upstream versions match, a stage may omit `version` to inherit that
version. Different input versions require an explicit result version. An input
can also pin its recipe revision as `"2.1#abc123"`. The resolved input references
are available in `recipe.upstream_refs`.

Other components enter through their primary packages in `requires_packages`.
During graph resolution, Vectra checks ownership and stage identities before
downloading artifacts. For Route, the direct Synth and the Synth used by Scan
Tcl must agree. Published results record the exact primary revision, its
Conan package ID and the binary references of earlier stages. In a workspace,
Vectra checks the declared input relationships. It cannot verify the freshness
of files produced by local tools.

## Implementing a stage

Declare input types on the recipe. Use `vectra.api.runtime` to define output
roles and implement the tool.
For example, this stage writes a list of the RTL files used for synthesis.

```python
from pathlib import Path

from vectra.api.recipes import RtlRecipe, StageRecipe
from vectra.api.runtime import OutputKind, StageContext, StagePackage


class Files(OutputKind):
    SOURCES = "sources"


class Manifest(StagePackage):
    stage = "manifest"
    required_outputs = frozenset({Files.SOURCES})


class PrimaryRecipe(RtlRecipe):
    final_stage = "manifest"

    @classmethod
    def stage_recipes(cls):
        return (ManifestRecipe,)


class ManifestRecipe(StageRecipe):
    stage = "manifest"
    inputs = (PrimaryRecipe,)
    result = Manifest


class ManifestStage(StageContext):
    recipe = ManifestRecipe

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        sources = self.primary_sources(target="synth")
        path = directory / "sources.txt"
        path.write_text("\n".join(map(str, sources.files)), encoding="utf-8")
        return {Files.SOURCES: path}
```

The project inherits `ManifestRecipe` and supplies `component` and
`upstream = {"primary": "1.0"}`. Each entry in `inputs` is required. Use
`one_of` to let a project choose exactly one input for a slot. The
[stub flow](../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py) uses
`inputs = (one_of(PrimaryRecipe, DftInsertionRecipe),)` for synthesis and
`inputs = (SynthesisRecipe, ScanTclRecipe)` for Route.

Use `self.upstream_package(NetlistPackage)` for a typed predecessor,
`self.upstream_package(Record)` for a generic primary, and
`self.stage_dependencies` for private packages. An implementation can be
replaced by another class with the same `recipe`. To add a stage, define
its recipe and result, include it in `stage_recipes()`, then connect the
implementation to the flow's CLI.

- `ManifestStage.from_recipe(catalog, recipe)` resolves inputs without running
  the tool. Call `context.execute(directory)` to run and validate in a chosen directory.
- `run_stage(catalog, recipe, ManifestStage)` returns paths by role under `.build`.
- `run_stage(catalog, recipe, ManifestStage, publish=True)` runs the stage in a
  temporary directory, validates outputs and returns the published `Record`.
  A consumer reads `Manifest(record).file(Files.SOURCES)`. Roles in
  `external_outputs` must point to absolute paths outside the temporary directory.

## Selecting stage results

Declare `final_stage` and return the available recipe types from the
dependency's primary recipe. Vectra uses those types from the Conan graph
to derive the stage names, input alternatives and package coordinates.
A verification stage that consumes the final result does not participate
in its selection.

For example, `context.stage_plan.components["demo-cpu"].graph` shows the
possible direct inputs of each CPU stage.
The selected history contains only the alternatives actually consumed.
A flow that builds a graph outside its recipes can supply direct edges to
`MultiStageComponent(graph=...)` and pass the resulting `StagePlan` to the CLI.

Only the consuming primary declares version constraints in its `conanfile.py`.
For example, the SoC can require a particular CPU DFT result while leaving
synthesis and routing open.

```python
from vectra_stub_flow import HardMacro


class SoC(HardMacro.PrimaryRecipe):
    name = "demo-soc"
    version = "1.0"
    requires_packages = ("demo-cpu/1.0", "sram-256x32/1.0", "techlib/1.0")
    stage_constraints = {"demo-cpu": {HardMacro.Stage.DFT_RTL: "1.1"}}
```

Tools ask for the packages they use. For example, an RTL CLI can run a
physical lint against the implementation of each visible macro.

```python
from vectra.api.runtime import RtlContext
from vectra_stub_flow.be.packages import BackendResultPackage
from vectra_stub_flow.packages import CompiledMemoryPackage

context = RtlContext(catalog, soc_recipe)
sources = context.sources("soc", target="lint", exclude_macros=True)
layouts = context.dependencies(BackendResultPackage, CompiledMemoryPackage)
liberty = [package.liberty for package in layouts]
lef = [package.lef for package in layouts]
```

`RecipeContext.dependencies()` is available in both `RtlContext` and
`StageContext`. It returns matching packages in component order and reuses
the graph and requested results for the current invocation. Calling
`context.dependencies(NetlistPackage)` fetches the synthesis result from
the same branch. A request for a stage bypassed by that branch fails.
Ordinary RTL simulation can call `context.testbench_sources()` without
looking up any downstream results.

Without a lock Vectra selects the newest compatible **final result** in
Conan version order. A newer unfinished branch cannot displace a ready
result. An explicit stage also selects its predecessors. All inputs must agree
on shared predecessors, the primary revision and its Conan package ID.
Use consistent version numbering because some registries collapse equivalent
spellings such as `1.0` and `1.0.0` in searches.

### Partial snapshots

`context.stage_plan.freeze(catalog).save(soc_recipe.stage_lockfile)` records the final stage,
explicit selections and their ancestors. For a partially published CPU the
`stages` mapping in `vectra.lock` might look like this, with abbreviated refs.

```yaml
stages:
  dft-rtl: demo-cpu-dft-rtl/1.1#abc:123#def
  synth: demo-cpu-synth/2.1#abc:123#def
  scan-tcl: null
  route: null
```

A null entry records a pending result. Until synthesis is published, the
lock leaves the choice of RTL or DFT-RTL open unless the primary explicitly
pins DFT. A synthesis result built directly from RTL adds no DFT entry.
`stage-lock --update` fills gaps while preserving previous selections.

### Across repositories

Publishing embeds the primary's constraints and snapshot. Downstream
contexts merge the exact choices inherited through all direct inputs.
`run_stage` records results requested during execution when publishing,
including selections made without a primary snapshot.

Changing a local lock has no effect on a published primary. Publish a new
primary revision and update the consuming Conan locks to propagate changes.
See
[CLI commands](cli.md#stage-selection) for updating a snapshot.

[Try the CPU implementations](stub-flow.md#cpu-implementations).

## Shared dependencies and stage inputs

Put shared inputs such as soft IP, macros, and the technology library in the
primary recipe's `requires_packages`. Put dependencies like synthesis-only
Tcl scripts in the stage recipe's own `requires_packages`. Keep a
`conan.lock` alongside each recipe used in CI.

`recipe.dependency_packages(catalog)` resolves the locked graph and returns the
artifacts of the recipe's direct `upstream` and `requires_packages` inputs. For
example, a stage that consumes a netlist can download that package while the
transitive synthesis inputs remain in the registry. Workspace inputs use their
local files.

Conan recipe references (`name/version#RREV`) select dependencies and appear
in lockfiles. Fetched artifacts expose the full Conan binary reference
(`name/version#RREV:package_id#PREV`) as `Record.binary_ref`. Pass that reference
to `Catalog.get()` to retrieve the exact binary.

Use `Catalog.get_result(primary_ref, result_ref)` to read a stage result with
its lineage verified. Pass the exact primary recipe reference and the
coordinates of the stage package. An RTL revision published later under the
same version cannot use an earlier revision's DFT or backend results.
Release a new stage version to replace a published result. Compiled memory can supply its physical
views from its own primary package. Use `conan list` to browse the registry.

## Tool inputs from the same component graph

Use `source_list(catalog, recipe, target="synth")` to assemble HDL paths,
include directories, and defines for the tool. A target can declare tops, or
the RTL CLI can take an explicit top for a local invocation.
[RTL source lists](sources-yaml.md)

Functional simulation can import a hard macro or compiled memory's behavioral
RTL model. For physical lint, the flow can exclude macro RTL branches and
retrieve the corresponding Liberty and LEF views. Shared RTL still contributes
files when reachable through another branch. Physical implementation can
retrieve the same macros' GDS views. Use `context.dependencies(TechnologyLibrary)`
for direct technology libraries. With `exclude_macros=True`,
`SourceList.macro_inputs` maps each visible macro reference to its component
kind and resolved Conan package ID.

Each published hard macro uses its recorded logical top
with the files selected for the requested mode. The stub lint command requests
`lint`, falls back to `default` when needed, and accepts a top as a positional
argument.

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
    rtl["Locked RTL release"]
    soft["Soft IP RTL"]
    model["Macro RTL model"]
    abstract["Macro Liberty and LEF"]
    sim["Functional simulation"]
    lint["Physical lint"]

    rtl --> sim
    rtl --> lint
    soft --> sim
    soft --> lint
    model --> sim
    abstract --> lint
```

## Publishing and local development

Run the tool locally to inspect its outputs. In release CI, call
`PackageRecipe.publish()` with the files produced by the stage. Serialize
publishing jobs for the same release because the registry check and upload
are separate operations.

Small outputs can be stored in the Conan package. To reference an output on
shared storage such as NFS, pass its absolute path in `PackageRecipe.publish()`
under `files` and mark its published name in `external_names`. Both storage modes expose a path
through `Record.files`. Publish external files under release-specific paths so
a previously published reference continues to identify the same artifact.

To work on a dependency in editable mode, use `open <package-ref>` in your
flow's workspace CLI. The command uses the published Git URL and commit to
check out the repository, then registers the recipe's directory. Packages
from the same repository and commit can share one checkout. CI publication
uses released inputs from the registry.
[Workspace CLI example](stub-flow.md#running-the-example)
