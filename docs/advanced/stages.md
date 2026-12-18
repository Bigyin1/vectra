# Implementing stages

[Flow development](README.md) · [Selecting results](selection.md)

The flow defines allowed input types and the output contract in Python.
Each project's `conanfile.py` selects actual package versions. You can change
the tool code independently of the project's recipe.

## Define the recipe and tool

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
    schema_version = "1.0"
    required_outputs = frozenset({Files.SOURCES})


class DesignRecipe(RtlRecipe):
    final_stage = Manifest.stage

    @classmethod
    def stage_recipes(cls):
        return (ManifestRecipe,)


class ManifestRecipe(StageRecipe):
    primary_stage = "rtl"
    inputs = (DesignRecipe,)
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
`upstream = {"rtl": "1.0"}`. Each entry in `inputs` is required. Use
`one_of` to let a project choose exactly one input for a slot. The
[stub flow](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py) uses
`inputs = (one_of(PrimaryRecipe, DftInsertionRecipe),)` for synthesis and
`inputs = (SynthesisRecipe, ScanTclRecipe)` for PnR.

Use `self.upstream_package(NetlistPackage)` for a typed predecessor,
`self.upstream_package(Record)` for a generic primary, and
`self.stage_dependencies` for private packages. To switch tools, use another
stage class with the same `recipe`. To add a stage, define its recipe and
result, include the recipe in `stage_recipes()`, then connect the stage
class to the flow's CLI.

- `ManifestStage.from_recipe(catalog, recipe)` resolves inputs without running
  the tool. Call `context.execute(directory)` to run and validate in a chosen directory.
- `run_stage(catalog, recipe, ManifestStage)` returns paths by role under `.build`.
- `run_stage(catalog, recipe, ManifestStage, publish=True)` runs the stage in a
  temporary directory, validates outputs and returns the published `Record`.
  A consumer reads `Manifest(record).file(Files.SOURCES)`. Roles in
  `external_outputs` must point to absolute paths outside the temporary directory.

The local and publication paths each resolve the stage's Conan graph once.
If `conan.lock` changes while the tool runs, Vectra stops publication.
Run the stage again with the new lock.

## Version a result

Each `StagePackage` declares its own `schema_version` as a quoted `"major.minor"`
string. Conan versions identify releases. Several releases can share a format.

- Increment the minor version when adding an optional field or artifact.
  A reader for `1.0` can read `1.3` and vice versa. A tool that needs a new role
  can call `has_output(kind)` before requesting it with `file(kind)`.
- Increment the major version when removing or renaming a role or changing
  its meaning incompatibly. Moving a file to shared storage preserves its role.

Publication stores `vectra.schema_version` in the exported `conandata.yml`.
Publish a new release for any stage result that lacks this field.
Primary packages and standalone resources do not require it.

## Connect stages in a project

The stub flow groups its [hard macro recipes](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
and stage identifiers under `HardMacro`. Its primary recipe extends
`RtlRecipe` and sets `component_kind = ComponentKind.HARD_MACRO`.
Hard macros and compiled memories declare one logical top across synthesis,
FPGA and verification targets in `sources.yaml`.

Each typed recipe takes its stage key from `result.stage`. Declare it once on
the package wrapper. The primary role identifies the package that owns the
component release. Set `primary_stage` to the input key for that package on
the shared recipe base. The stub uses `HardMacro.Stage.RTL`.
In `conanfile.py`, declare the version of every input that the stage consumes.
PnR needs both versions even though Scan Tcl already depends on Synth.

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.RouteRecipe):
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        HardMacro.Stage.SYNTH: "2.1",
        HardMacro.Stage.SCAN_TCL: "1.2",
    }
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
outputs. For prepared files, call `PackageRecipe.publish()` directly. Serialize
publishing jobs for the same release because the registry check and upload
are separate operations.

Small outputs can be stored in the Conan package. To reference an output on
shared storage such as NFS, pass its absolute path in `PackageRecipe.publish()`
under `files` and mark its published name in `external_names`. Both storage modes expose a path
through `Record.files`. Publish external files under release-specific paths so
a previously published reference continues to identify the same artifact.

Use a [workspace](../cli.md#workspace-commands) to test local inputs.
The [stub flow](stub-run.md) shows the publication sequence.
