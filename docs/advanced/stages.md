# Implementing stages

[Flow development](README.md) · [Selecting results](selection.md)

The flow defines allowed input types and the output contract in Python.
Each project's `conanfile.py` selects actual package versions. You can change
the tool code independently of the project's recipe.

## Define the recipe and tool

Keep stage declarations with the teams that own them. A downstream recipe
can live in a separate Python package from the primary. Here a transformation
records the synthesis inputs of a design.

```python
from pathlib import Path

from vectra.api.recipes import Component, StageRecipe
from vectra.api.runtime.execution import run_stage
from vectra_rtl.recipes import RTL, RtlRecipe
from vectra_rtl.context import primary_sources
from vectra.api.runtime import Artifact, Package, Stage, StageContext, StageResult


class Manifest(Package):
    schema_version = "1.0"
    sources = Artifact()


def write_manifest(ctx: StageContext, directory: Path) -> StageResult:
    sources = primary_sources(ctx, target="synth")
    path = directory / "sources.txt"
    path.write_text("\n".join(map(str, sources.files)), encoding="utf-8")
    return Manifest.create(sources=path)


ManifestStage = Stage(
    name="manifest",
    context=StageContext,
    run=write_manifest,
    result=Manifest,
)


design = Component(primary=RTL, final=ManifestStage)


class DesignRecipe(RtlRecipe):
    component_type = design


class ManifestRecipe(StageRecipe):
    component_type = design
    stage = ManifestStage
```

The project's recipe inherits `ManifestRecipe` and supplies `component` and
`upstream = {RTL: "1.0"}`. Vectra rejects duplicate names and self-references. The flow checks
the actual inputs in `StageContext.validate_inputs()`. For example,
the stub synthesizer requires either RTL or DFT insertion. It reads
the selected stage through `ctx.upstream[stage]`.

- `catalog.context(recipe)` prepares inputs for a
  developer tool. The CLI controls which tool runs.
- `run_stage(catalog, recipe)` returns a local `StageResult` under `.build`.
- `run_stage(catalog, recipe, publish=True)` runs the transformation and
  publishes validated files. A tool with an existing `StageContext` can
  also call `ctx.publish(result)` for files it has already produced.

## Generated RTL

A primary uses the same `Stage`, `StageContext` and result types as its successors.
The flow sets `Component(primary=...)`. It owns the component dependencies
and has no predecessors inside that component. A Git-backed primary can expose
its sources directly. A primary stage
can also transform inputs. The [register example](../../examples/stub-flow/src/vectra_stub_flow/rtl/generated.py)
reads a width and generates SystemVerilog. The project sets
`component_type = Component(primary=GeneratedRTL)` and `track_sources = False`, supplies
`width.txt` and declares the register in `rtl/sources.yaml`.

```python
ctx = catalog.context(recipe, expected=StageContext)
generated = ctx.run()
release = ctx.publish(generated)
```

Include any handwritten HDL and headers in the supplied files under
`rtl/`. Vectra includes the project manifest. Reading a recipe, locking
dependencies and publishing prepared files never invoke the generator.

## Version a result

Every stage result (`Package`) declares its own `schema_version` as a quoted `"major.minor"`
string. Conan versions identify releases. Several releases can share a format.

- Increment the minor version when adding an optional field or artifact.
  A reader for `1.0` can read `1.3` and vice versa. A tool that needs a new role
  can call `has_output(kind)` before requesting it with `file(kind)`.
- Increment the major version when removing or renaming a role or changing
  its meaning incompatibly. Moving a file to shared storage preserves its role.

Publication stores `vectra.schema_version` in the exported `conandata.yml`.
Publish a new release for any stage result that lacks this field.
This includes primary stages that publish files directly. Standalone resources
can omit the version. A format mismatch stops the selected read, including a
locked read. Vectra never substitutes an older result. A new stage graph
does not invalidate existing data by itself.

Stage lookups check the concrete package type. Each reader checks its
own schema version, even if another result exposes similar files.
See [RTL migration](../../addons/rtl/README.md#upgrading-a-flow).

## Connect stages in a project

The stub flow groups its [hard macro recipes](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
and stage identifiers under `HardMacro`. Its primary recipe extends
`RtlRecipe` and sets `component_kind = "hard-macro"`.
Hard macros and compiled memories declare one logical top across synthesis,
FPGA and verification targets in `sources.yaml`.

In the project recipe, choose the exact producer for each input.
In this recipe PnR takes both the synthesis result and the scan script from
that same synthesis release. Plain PnR takes only the netlist.

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        HardMacro.Synthesis: "2.1",
        HardMacro.ScanTcl: "1.2",
    }
```

The recipe above publishes `demo-cpu-pnr/3.2`. Pass a naming function
as `Component(primary=RTL, final=PnR, package_name=your_function)` to change
the default `<component>-<stage>` convention. Vectra applies this rule to both upstream references and stage selection. Primary inputs use the component
name directly. All stage names must resolve to distinct packages.

When all upstream versions match, a stage may omit `version` to inherit that
version. Different input versions require an explicit result version. An input
can also pin its recipe revision as `"2.1#abc123"`. The resolved input references
are available in `recipe.upstream_refs`.

Other components enter through their primary packages in `requires_packages`.
During graph resolution, Vectra checks ownership and stage identities before
downloading artifacts. For PnR, the direct Synth and the Synth used by Scan
Tcl must agree. Published results record the exact primary revision, its
Conan package ID and the binary references of earlier stages. In a workspace,
Vectra checks the declared input relationships. It cannot verify the freshness
of files produced by local tools.

## Retrieve inputs

`recipe.dependency_packages(catalog)` resolves the locked graph and returns the
artifacts of the recipe's direct `upstream` and `requires_packages` inputs. For
example, a stage that consumes a netlist can download that package while the
transitive synthesis inputs remain in the registry. Workspace inputs use their
local files.

Conan recipe references (`name/version#RREV`) select dependencies and appear
in lockfiles. Fetched artifacts expose the full Conan binary reference
(`name/version#RREV:package_id#PREV`) as `Record.binary_ref`. Pass that reference
to `Catalog.get()` to retrieve the exact binary.

Use `Catalog.get_result(primary_ref, result_ref)` to read a stage result
belonging to a specific primary revision. Pass the exact primary recipe reference and the
coordinates of the stage package. An RTL revision published later under the
same version cannot use an earlier revision's DFT or backend results.
Release a new stage version to replace a published result.

## Publishing and local development

Use `run_stage(..., publish=True)` to run the stage and publish its validated
outputs. If the flow runs the tool itself, create the context before running
it and publish the prepared result through that same context.

```python
ctx = catalog.context(recipe, expected=StageContext)
result = ctx.run(directory)
release = ctx.publish(result)
```

Both paths check the output contract and record the selected inputs.
Serialize publication jobs for the same release because the registry check
and upload are separate operations.

To retain a shared path such as an NFS file, declare the field with
`Artifact(external=True)` and supply an absolute path.
Use release-specific paths so an older reference continues to identify the
same artifact. Both storage modes expose a path through `Record.files`.

Use a [workspace](../cli.md#workspace-commands) to test local inputs.
The [stub flow](stub-run.md) shows the publication sequence.
