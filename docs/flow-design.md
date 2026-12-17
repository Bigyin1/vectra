# Organizing a hardware flow with Vectra

[Project plan](plan.md) · [Experimental stub flow](stub-flow.md)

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

The stub flow groups its [hard macro recipes](../examples/stub-flow/src/vectra_stub_flow/hard_macro.py)
and stage identifiers under `HardMacro`. Its primary recipe extends
`RtlRecipe` and sets `component_kind = ComponentKind.HARD_MACRO`.
Hard macros and compiled memories declare one logical top across synthesis,
FPGA and verification targets in `sources.yaml`.

The flow sets `stage` on each stage class and `primary_stage` on their shared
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
the default `<component>-<stage>` convention. Use that same function to
build the package mapping for selection. Primary inputs use the component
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

Use `vectra.api.runtime` to define a tool's input types and output roles.
For example, this stage writes a list of the RTL files used for synthesis.

```python
from pathlib import Path

from vectra.api.rtl import RtlPackage
from vectra.api.runtime import OutputKind, StageContext, StagePackage, run_stage


class Files(OutputKind):
    SOURCES = "sources"


class Manifest(StagePackage):
    stage = "manifest"
    required_outputs = frozenset({Files.SOURCES})


class ManifestStage(StageContext):
    parents = (RtlPackage,)
    result = Manifest

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        rtl = self.upstream_package(RtlPackage)
        sources = rtl.sources(self.catalog, target="synth", lockfile=self.lockfile)
        path = directory / "sources.txt"
        path.write_text("\n".join(map(str, sources.files)), encoding="utf-8")
        return {Files.SOURCES: path}
```

The stage recipe declares `stage = "manifest"` and pins its primary input in
`upstream`. Use `Record` as the parent type for a generic primary, or another
`StagePackage` subclass to consume an earlier result. Access private
requirements through `self.stage_dependencies`.

- `ManifestStage.from_recipe(catalog, recipe)` resolves inputs without running
  the tool. Call `context.execute(directory)` to run and validate in a chosen directory.
- `run_stage(catalog, recipe, ManifestStage)` returns paths by role under `.build`.
- `run_stage(catalog, recipe, ManifestStage, publish=True)` runs the stage in a
  temporary directory, validates outputs and returns the published `Record`.
  A consumer reads `Manifest(record).file(Files.SOURCES)`. Roles in
  `external_outputs` must point to absolute paths outside the temporary directory.

## Selecting stage results

A flow defines a `MultiStageComponent` for each dependency whose results it
needs. Its graph maps stage keys to their immediate inputs. Stages without
other inputs consume the primary package directly.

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

The flow supplies the stage definitions. The same names must appear in
`upstream` and the producers' `stage` fields. The [stub flow](../examples/stub-flow/src/vectra_stub_flow/selection.py)
derives the graph from its stage classes.

```python
from vectra.api.runtime import stage_graph
from vectra.api.stages import MultiStageComponent, StagePlan
from vectra_stub_flow import HardMacro
from vectra_stub_flow.be.stages import RouteStage, SynthesisStage
from vectra_stub_flow.dft.stages import DftInsertionStage, ScanTclStage

inputs = soc_recipe.stage_inputs(catalog)
cpu = next(ref for ref in inputs if ref.package_name == "demo-cpu")
graph = stage_graph(DftInsertionStage, SynthesisStage, ScanTclStage, RouteStage)
component = MultiStageComponent(
    primary=cpu,
    package_id=inputs[cpu],
    final_stage=HardMacro.Stage.ROUTE.value,
    packages={key: HardMacro.RouteRecipe.package_name(cpu.package_name, key) for key in graph},
    graph=graph,
    constraints=soc_recipe.stage_constraints.get(cpu.package_name, {}),
)
plan = StagePlan({cpu.package_name: component}, soc_recipe.stage_lockfile)
selected = plan.resolve(catalog)
layout = selected[cpu.package_name].result(catalog, "route")
```

Without a lock Vectra selects the newest compatible **final result** in
Conan version order. A newer unfinished branch cannot displace a ready
result. An explicit stage also selects its predecessors. All inputs must agree
on shared predecessors, the primary revision and its Conan package ID.
Use consistent version numbering because some registries collapse equivalent
spellings such as `1.0` and `1.0.0` in searches.

### Partial snapshots

`plan.freeze(catalog).save(soc_recipe.stage_lockfile)` records the final stage,
explicit selections and their ancestors. For a partially published CPU the
`stages` mapping in `vectra.lock` might look like this, with abbreviated refs.

```yaml
stages:
  dft-rtl: demo-cpu-dft-rtl/1.1#abc:123#def
  synth: demo-cpu-synth/2.1#abc:123#def
  scan-tcl: null
  route: null
```

A null entry records that no compatible result was available. Unrelated
branches are omitted. For example, a verification stage that consumes Route
can appear in `stages` without being required by Route. A flow can explicitly
request that stage when it needs the verification result. Only operations requiring the missing result must wait.
Use `component.result(catalog, "synth", lock=snapshot.components["demo-cpu"])`
to fetch an available intermediate result from a loaded `StageLock`.

### Across repositories

Publishing the primary embeds its constraints and optional snapshot in recipe
metadata. Downstream reads `catalog.info(primary_ref)` for the exact primary
revision. Build the components with that record's `stage_constraints` and use
`StagePlan(components, snapshot=record.stage_lock, inherited=inherited)`.
`StageContext.inherited_stages` merges the selections of all direct upstream
packages. Use these pins when resolving the plan. Override `selected_stages`
to return the choices consumed by the tool. `run_stage` passes them to publication.
This preserves the choices even if the primary had no snapshot.

Changing a local lock has no effect on a published primary. Publish a new
primary revision and update the consuming Conan locks to propagate changes.
See
[CLI commands](cli.md#stage-selection) for updating a snapshot.

[Try the two CPU implementations](stub-flow.md#two-cpu-implementations).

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
retrieve the same macros' GDS views. Use `RtlPackage.physical_dependencies()`
to identify macro releases from Conan metadata and fetch the direct technology
libraries together. Its first return value maps each primary reference to
a `MacroInput` carrying the component kind and the resolved Conan package ID.
Physical lint can read the same mapping from `SourceList.macro_inputs` when
it requests `exclude_macros=True`.

Each published hard macro uses its recorded logical top
with the files selected for the requested mode. Lint uses the `default`
target and accepts a top as a positional argument.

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
