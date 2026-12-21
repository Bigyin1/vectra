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
`Input(ref, result, scope)` from `vectra.api.recipes`. Expand domain objects
such as a macro with two views into individual requirements. Each package
name can occur once. Keep the declarations ordered for predictable direct
queries. Conan determines topological order.

```python
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
from vectra_rtl import RtlPackage
from vectra_stub_flow.be.packages import BackendResultPackage


class Design(PackageRecipe):
    name = "demo-top"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        yield Input("demo-cpu/1.0", RtlPackage, "runtime")
        yield Input("scripts/1.0", Package, "build")
        yield Input("demo-cpu-pnr/1.0", BackendResultPackage, "dev")
```

| Scope | Working context | Published result |
| --- | --- | --- |
| `runtime` | `ctx.dependencies` | Pinned Conan requirement |
| `build` | `ctx.build_inputs` | Build history in `conandata.yml` |
| `dev` | `ctx.dev_inputs` with `dev=True` | Omitted |

All three use the same host graph and profile. A `build` input supplies data
to the working recipe. Executable toolchains in Conan's build context
(`tool_requires`) remain unsupported. `lock` includes runtime and build
inputs. `lock --dev` adds the development inputs of the working root.
Preparing a typed recipe checks the exact result class and schema of each
active input before invoking the flow's validation hook. See the
[Stub Flow declarations](../../examples/stub-flow/src/vectra_stub_flow/inputs.py).

## String requirements

Use either typed inputs or string declarations on one recipe.
Use `upstream` for direct results
from earlier stages and `requires` for other packages. Each accepts one
reference or a tuple. A package named in `upstream` cannot also occur in
`requires` or `dev_requires`. Declare optional `dev_requires` as a tuple.
Use exact `name/version` references, optionally with `#revision`.
Vectra reads host packages published with Vectra metadata.
Conan locks both groups together. Publication preserves their roles and
pins each direct revision. Development inputs stay local.

```python
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Package


class VectorFiles(Package):
    schema_version = "1.0"
    smoke = Artifact("smoke.hex")


class Vectors(PackageRecipe):
    name = "controller-vectors"
    version = "1.0"
    result = VectorFiles
    artifacts = {"smoke.hex": "vectors/smoke.hex"}
    upstream = "controller/1.0"
    requires = ("vector-templates/1.0",)
    dev_requires = ("controller-pnr/1.0",)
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
