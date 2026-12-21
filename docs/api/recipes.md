# Recipes

[API reference](README.md) · [Choosing a recipe](../flow-design.md#choose-a-recipe) · [Tool contexts](runtime.md)

Import the recipe base from `vectra.api.recipes`. Define the
flow's reusable types in Python. A project's `conanfile.py` subclasses a
type and supplies the package coordinates and concrete dependencies.

## PackageRecipe

All recipes inherit this base. Use it directly for standalone resources.
Map published names to source paths in `artifacts`. List names that refer
to shared storage in `external_names`. Set `payload` for JSON metadata and
`track_sources` to record Git coordinates for development on any stage.
The [typed result](runtime.md#package) controls what a tool receives.
`lockfile` points to `conan.lock`.

Set `name` and `version` explicitly.

## Typed inputs

Override `resolve_inputs()` on a flow recipe to return a sequence of
`Input(ref, result, scope, propagate=False)` from `vectra.api.recipes`. Expand domain objects
such as a macro with two views into individual requirements. Each package
name can occur once. Keep the declarations ordered for predictable direct
queries. Conan determines topological order.

```python
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
from vectra_rtl import RtlPackage
from vectra_stub_flow.rtl.packages import PhysicalModel


class Design(PackageRecipe):
    name = "demo-top"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        yield Input("demo-cpu/1.0", RtlPackage, "runtime")
        yield Input("scripts/1.0", Package, "build")
        yield Input("demo-cpu-pnr/1.0", PhysicalModel, "dev", propagate=True)
```

| Scope | Working context | Publication by default |
| --- | --- | --- |
| `runtime` | `ctx.dependencies` | Pinned Conan requirement |
| `build` | `ctx.build_inputs` | Build history in `conandata.yml` |
| `dev` | `ctx.dev_inputs` with `dev=True` | Omitted |

All three use the same host graph and profile. A `build` input supplies data
to the working recipe. Executable toolchains in Conan's build context
(`tool_requires`) remain unsupported. `lock` includes runtime and build
inputs. `lock --dev` adds the development inputs of the working root.
Preparing a typed recipe checks the published format ID and major against
each active input's [reader](runtime.md#consumer-defined-readers) before
invoking the flow's validation hook. Propagated dev inputs also undergo this
check in ordinary runs. See the
[Stub Flow declarations](../../examples/stub-flow/src/vectra_stub_flow/inputs.py).

## Shared constraints

Set `propagate=True` when later packages must agree on an input.
The scope controls file access. Propagation carries an exact Conan
requirement through subsequent publications, including private build steps.

For example, the RTL recipe above pins the CPU layout. Ordinary `lock`
already requires its recipe. Only `dev=True` gives the working RTL tool
access to the layout through `ctx.dev_inputs`. If DFT consumes the RTL and
synthesis consumes DFT, Conan still rejects a different CPU layout at
synthesis. A tool that needs the GDS must declare its own input.

A runtime input is always available to consumers. Mark it for propagation
when its version must also survive a later build step that hides the
runtime graph. Keep internal RTL utilities and local scripts private.

Conan includes each shared input's version, recipe revision and package ID
in the result's package ID (`full_mode`). A lock pins recipe revisions.
Use the same host profile and options to reproduce a particular binary.
A successful lock does not guarantee that the selected binary exists.

## Runtime-only recipes

For a project with only runtime dependencies, use Conan `requires` with
one reference or a tuple. Each entry must be an exact `name/version`,
optionally with `#revision`. Publication pins the resolved revisions.
To declare build or development inputs, move all references into
`resolve_inputs()`.

```python
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Package


class VectorFiles(Package):
    schema_id = "example.vectors"
    schema_version = "1.0"
    smoke = Artifact("smoke.hex")


class Vectors(PackageRecipe):
    name = "controller-vectors"
    version = "1.0"
    result = VectorFiles
    artifacts = {"smoke.hex": "vectors/smoke.hex"}
    requires = ("vector-templates/1.0",)
```

The flow can set three attributes on its base recipe. Projects inherit them
and supply their own Conan coordinates and requirements.

| Attribute | Default | Purpose |
| --- | --- | --- |
| `result` | `Package` | Class used to validate and read the published files and metadata |
| `context_type` | `Context` | Working context supplied to tools and the transformation |
| `transform` | `None` | Optional `staticmethod(function)` accepting the context and output directory and returning a `Result` |

Conan uses `recipe.context` for its host or build context. Set `context_type`
to customize the Vectra context. See [a complete transformation](../advanced/stages.md).

Override `context_options()` to pass project settings to a typed context.
A transformation can then read `ctx.output_name` directly.

```python
from dataclasses import dataclass
from vectra.api.runtime import Context


@dataclass(frozen=True, kw_only=True)
class LayoutContext(Context):
    output_name: str


class LayoutRecipe(PackageRecipe):
    context_type = LayoutContext
    output_name = "layout"

    def context_options(self) -> dict[str, object]:
        return {"output_name": self.output_name}
```

Explicit keyword arguments to `catalog.prepare()` override recipe defaults.
These fields are separate from the Conan options exposed by `ctx.options`.

Use [Execution.publish](runtime.md#execution) for both standalone
resources and stages. Publish the recipe's declared files with
`catalog.prepare(recipe).publish()`. To supply prepared files, pass a
`Result` to the same execution that resolved the inputs.

```python
from vectra.api.runtime import Result

execution = catalog.prepare(recipe)
release = execution.publish(Result({"smoke.hex": path}, {"seed": 42}))
```

A supplied result replaces the declared file list. Its `external_outputs`
names must refer to absolute paths on shared storage. Empty result metadata
uses the recipe's `payload`. For a transformation, pass `execution.run()` to
`execution.publish` or call `execution.run_and_publish()`.

## RtlModelsRecipe

Use `vectra_rtl.recipes.RtlModelsRecipe` for a package that contributes
models alongside other artifacts. Set `result` to the library's own
`Package` subclass. With `track_sources = False`, publish model files under
`rtl/` or supply `rtl/sources.yaml`. For models in Git set `track_sources = True`
and keep `sources.yaml` alongside the recipe. A technology library is
[one example](../stub-flow.md).

## RtlRecipe

Import `RtlRecipe` from `vectra_rtl.recipes`. It sets `result = RtlPackage`
and `context_type = RtlContext`. Override either field independently.
Set `transform` when a generator produces the RTL files.

This recipe tracks Git sources by default. Its RTL-specific `rtl_kind`
defaults to `"soft-ip"`. Use `"hard-macro"` or `"compiled-memory"` for a
macro with one fixed design top.
The RTL classification belongs to the add-on.

Override
`source_variables_hook(self, root)` to return a mapping of variable names
to strings for that package's `sources.yaml`. The hook receives the manifest
directory and its values take precedence over environment variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## Migrating a flow

Replace role-based recipe bases with `PackageRecipe`. Give each package
explicit coordinates and classify inputs by scope. Move compatibility rules into the flow context.
Republish changed recipes in dependency order and regenerate `conan.lock`
for each consumer. Old exported recipes that import removed classes
require their original environment.
