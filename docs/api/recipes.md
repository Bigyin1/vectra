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

Set `name` and `version` explicitly. Flow extensions can read the working
recipe's `package_ref` and call `declared_files()` for a mapping of artifact
names to paths resolved against the recipe directory.

Set `tags = ("compiled-memory",)` to classify a package independently of its
published interfaces. The extension that owns the classification defines its
meaning. See [package tags](runtime.md#package-tags).

### Extension hooks

A reusable recipe can override these methods. Call `super()` when
extending an existing policy. Keep hooks safe to run during recipe loading.

| Method | When it runs |
|---|---|
| `resolve_inputs(cls)` | Class method that expands [input declarations](#typed-inputs) when the class is defined. The default reads the recipe's `inputs` tuple or list. |
| `validate_result_type(cls)` | Class method called after core validation. Check the IDs in `cls.result_interfaces()` for single and composite results. |
| `artifact_paths(self)` | Supplies declared names and paths for a working recipe. Relative paths resolve from the recipe directory. |
| `interface_metadata(self, interface_id, metadata)` | Returns metadata for one interface in editable and published recipes. Use the ID to distinguish formats. |
| `prepare_publication_files(self, files, external_names)` | Checks or supplements the final filename-to-path dictionary in place before export. |
| `context_options(self)` | Supplies default arguments to the tool context. Explicit preparation options take precedence. |

For example, an extension can attach a convention to one interface
even when the flow combines it with others.

```python
class TimingRecipe(PackageRecipe):
    def interface_metadata(self, interface_id, metadata):
        data = super().interface_metadata(interface_id, metadata)
        if interface_id == "example.timing":
            return {**data, "units": "ns"}
        return data
```

## Working and published recipes

Use the checked-in `conanfile.py` in the project's Python environment with
Vectra and its flow installed. Native Conan commands can inspect the working
graph and prepare dependencies. For example, from the project directory run

```sh
conan inspect .
conan graph info .
conan lock create . --lockfile-out=conan.lock
conan install . --lockfile=conan.lock
```

`lock create` writes a lockfile and `install` can write environment scripts.
Neither rewrites the recipe. Workspaces use the checked-in recipe as well.

Use `Execution.publish()` to publish prepared artifacts. Vectra stages a
temporary `conanfile.py` for `conan export-pkg`, reuses the project lock and
keeps Git coordinates relative to the original checkout. The generated recipe
preserves the name, version, declarative `options`, `default_options` and
`package_type`. The generated `conandata.yml` contains exact runtime and private build
references, declared input options, tags and interface specifications. Conan
stores the result and its history with each binary.

With a registry configured, `conan install --requires=demo-cpu--pnr/1.0 --build=never`
can consume a graph of these releases using Conan alone. A consumer using the
Vectra API supplies its own [readers](runtime.md#consumer-defined-readers).
Opening a checkout for development still needs its flow.

Before `run_and_publish()` starts the transformation, Vectra checks the lock,
rejects editable dependencies and checks that Conan found the required
binaries for the selected profile and options. This uses the resolved graph
without downloading archives. `publish()` runs the same checks for prepared files.

The generated recipe describes prebuilt packages. Custom Conan behavior such
as `configure()`, `requirements()`, `package_id()` and `package()` cannot be
transferred to the standalone recipe. Publication rejects these overrides.
The transformation can live in the recipe, a shared extension or a flow.
Changes confined to working Python code may leave the exported recipe revision
unchanged. Use a new version for
changed artifacts if all exported metadata and binary options stay the same.

## Typed inputs

Set `inputs` to a tuple or list of `Input(ref, result, scope, *, group=None,
pin=False, inherit_pins=False, options=...)` declarations. For one input use `(item,)` or `[item]`.
An extension can provide a [function returning an Input](extensions.md#write-a-standalone-extension).
Declaration order determines the order of direct queries. Conan determines topological order.

```python
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
from vectra_physical import PhysicalLayout
from vectra_rtl import RtlSources


class Design(PackageRecipe):
    name = "demo-top--rtl"
    version = "1.0"

    inputs = (
        Input("demo-cpu--rtl/1.0", RtlSources, "runtime"),
        Input("scripts/1.0", Package, "build", group="scripts"),
        Input("demo-cpu--pnr/1.0", PhysicalLayout, "dev", pin=True),
    )
```

A custom `resolve_inputs()` can read any declaration format. For example,
a project can use a mapping from package references to interface readers.

```python
from collections.abc import Iterator
from vectra_physical import TimingModels


class Project(PackageRecipe):
    inputs = {"core/1.0": RtlSources, "library/1.0": TimingModels}

    @classmethod
    def resolve_inputs(cls) -> Iterator[Input]:
        for ref, reader in cls.inputs.items():
            yield Input(ref, reader, "build")
```

To extend the default list or tuple, start with
`yield from super().resolve_inputs()`. Return an ordered iterable of `Input`
objects. Vectra validates and indexes the expanded inputs when the recipe
class is defined. Later changes to the list or mapping do not update that
index. Each package name can occur once, and the recipe cannot depend on itself.

| Scope | Working context | Publication by default |
| --- | --- | --- |
| `runtime` | `ctx.dependencies` | Pinned Conan requirement |
| `build` | `ctx.build_inputs` | Private host requirement and binary build history |
| `dev` | `ctx.dev_inputs` with `dev=True` | No exported requirement. A pin can be recorded in history. |

`scope` controls visibility. An optional `group` records why this recipe
selected the input. The consumer above can call
`ctx.build_inputs.group("scripts").direct()`. Group names belong to the
flow. They have no effect on Conan resolution, pin inheritance or published
metadata. See [group queries](runtime.md#query-a-group-and-its-graph).

All three scopes use the same host graph and profile. A `build` input supplies data
to the working recipe. Executable toolchains in Conan's build context
(`tool_requires`) remain unsupported. `lock` includes runtime and build
inputs. `lock --dev` adds the development inputs of the working root.
Preparing a typed recipe checks the requested interface IDs and versions against
each active input's [reader](runtime.md#consumer-defined-readers) before
invoking the flow's validation hook. Pinned dev inputs also undergo this
check in ordinary runs. See the
[Stub Flow declarations](../../examples/stub-flow/src/vectra_stub_flow/inputs/).

### Options on direct inputs

```python
inputs = (Input("cells/1.0", Package, "build", options={"tracks": "9", "fast": False}),)
```

Use unscoped names with string, integer or boolean values. An extension
can offer [typed keyword arguments](../../examples/aegis-flow/README.md#four-binaries-from-one-recipe)
for a specific producer. Omitted values keep Conan defaults. A host profile or
CLI setting can override individual values. Read the selected values from
`ctx.build_inputs["cells"].options`. Avoid combining `Input.options` with
`default_options` targeting the same dependency. Vectra rejects that combination.

The selection applies to one edge. To configure every private use of a
library, share a profile across builds or make the choice in every direct
consumer. Changes to declared values affect the consuming recipe revision.
Profile changes select binaries of the same recipe.

## Shared constraints

Each recipe owns a Conan name, version and lock. Choose constraints on
each input independently.

- `pin=True` fixes the selected dependency itself for later consumers.
  A pinned dev input can constrain a release without exposing its files.
- `inherit_pins=True` forwards pins published by a direct build input.
  It is valid only for build inputs. Both switches default to false.

Stub Flow sets the second switch for earlier stages of the same component.
The core attaches no meaning to the separator in `component--stage`.

For example, DFT forwards the CPU layout pin without fetching the layout.
Synthesis requests the layout explicitly, so its choice must match.

```python
# demo-top--dft-rtl/1.0
dft_inputs = (Input("demo-top--rtl/1.0", RtlSources, "build", inherit_pins=True),)

# demo-top--synth/2.0
synthesis_inputs = (
    Input("demo-top--dft-rtl/1.0", DftRtl, "build", inherit_pins=True),
    Input("demo-cpu--pnr/1.0", PnRResult, "build"),
)
```

Vectra stores each pin with its recipe revision, package ID and
published interface IDs. A flow can check [required build inputs](runtime.md#validate-inputs)
without fetching inherited packages.
Incompatible inherited pins or a
different choice in the visible host graph, including transitive inputs,
fail during lock creation or preparation. Editable packages have no
published pins. Vectra checks known versions and warns when it cannot
verify a revision. Publication requires published inputs.

Conan resolves visible runtime requirements together. Every direct runtime
and build dependency contributes its version, recipe revision and package ID
through Conan's `full_mode`. A change propagates through derived packages.
The `pin` and `inherit_pins` switches control consistency checks independently.
A dev dependency contributes no package ID to the release. Use the same
host profile and options with the Conan lock to reproduce a particular binary.

### Binary build history

`metadata/vectra/history.json` stores the resolved options, `pins`,
`pin_sources` and `build_inputs` of one binary. Each build input includes
its exact recipe revision, package ID and a `direct` flag. Shared ancestors
appear once per binary identity. A pin records interface IDs and the
paths that led to it. The current recipe uses `.` until it has a revision.

`metadata/vectra/result.json` contains the payload, interface values,
artifact mappings and external paths. Reading either document requires
the selected binary to exist. Vectra can retrieve both without downloading
the artifact archive. Conan metadata can be replaced by an external
forced upload. Vectra rejects conflicting repeat publications.

**Migration.** Republish Vectra packages in dependency order and refresh
consumer locks. The new reader requires format 2 and both metadata documents.
Use Vectra's `lock` to validate inherited pins before replacing `conan.lock`.
Native Conan commands resolve the requirements and package IDs independently.

## Runtime-only recipes

For a project with only runtime dependencies, use Conan `requires` with
one reference or a tuple. Each entry must be an exact `name/version`,
optionally with `#revision`. Publication pins the resolved revisions.
To declare build or development inputs, move all references into
`inputs`.

```python
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Interface


class VectorFiles(Interface):
    id = "example.vectors"
    version = "1.0"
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
| `result` | `Package` | Use an `Interface` for one format, a tuple of interfaces for several formats or `Package` for untyped files |
| `context_type` | `Context` | Working context supplied to tools and the transformation |
| `transform` | `None` | Optional callable accepting the context and output directory and returning a `Result` |

Conan uses `recipe.context` for its host or build context. Set `context_type`
to customize the Vectra context. See [a complete transformation](../advanced/stages.md).

A transformation can be a function, a callable object or a class method.
Vectra looks it up on the recipe class and calls it with `(ctx, directory)`.
Use `@classmethod` to access settings on the concrete recipe subclass.

For per-run values on the base context, return a mapping such as
`{"parameters": {"mode": "fast"}}` from `context_options()`. See
[tool parameters](runtime.md#tool-parameters).

### Transformation

If the function requires a specific context, pair them with
`Transformation(ContextType, function)`. The recipe uses this context
automatically. A type checker can now check both arguments together.

```python
from dataclasses import dataclass
from pathlib import Path
from vectra.api.recipes import PackageRecipe, Transformation
from vectra.api.runtime import Context, Result


@dataclass(frozen=True, kw_only=True)
class LayoutContext(Context):
    output_name: str


def write_report(ctx: LayoutContext, directory: Path) -> Result:
    report = directory / "report.txt"
    report.write_text(ctx.output_name)
    return Result({"report": report})


class LayoutRecipe(PackageRecipe):
    transform = Transformation(LayoutContext, write_report)
    output_name = "layout"

    def context_options(self) -> dict[str, object]:
        return {"output_name": self.output_name}
```

The recipe may select a subclass of the required context through
`context_type`. An incompatible explicit choice fails when the recipe
class loads. The binding checks the actual context before calling the
tool. Static checking of the function signature requires type annotations.

A function accepting the base `Context` can still be assigned directly.
For a function with a narrower parameter, replace the separate
`context_type` and `staticmethod` declarations with the binding above.
Recipes without a transformation can still set `context_type` for their tools.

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
models alongside other artifacts. Include `RtlSources` in the recipe's
`result`, for example `result = (RtlSources, TimingModels)`. With `track_sources = False`, publish model files under
`rtl/` or supply `rtl/sources.yaml`. For models in Git set `track_sources = True`
and keep `sources.yaml` alongside the recipe. A technology library is
[one example](../stub-flow.md).

## RtlRecipe

Import `RtlRecipe` from `vectra_rtl.recipes`. It sets `result = RtlSources`
and `context_type = RtlContext`. Override either field independently.
Set `transform` when a generator produces the RTL files.

This recipe tracks Git sources by default. Set `fixed_top = True` to
publish the one logical top declared across synth, fpga and verif.
This setting is independent of dependency traversal. The consuming
flow can [select or cut branches](rtl.md#select-rtl-dependencies) per tool.
Use `cls.result_interfaces()` in `validate_result_type()` to inspect the
formats declared by either a single result or a tuple.

For a working recipe or editable package, override
`source_variables_hook(self, root)` to return variable names and string values
for that package's `sources.yaml`. The hook receives the manifest directory.
For a release, a consumer can define `source_variables_hook(root)` as a static
method on the RTL interface selected in the consumer’s `Input`.
Hook values take precedence over environment variables. Publication never
copies the producer's hook or calls it to expand manifest variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## Migrating a flow

Replace role-based recipe bases with `PackageRecipe`. Give each package
explicit coordinates and classify inputs by scope. Move compatibility rules into the flow context.
Republish changed recipes in dependency order and regenerate `conan.lock`
for each consumer. Old exported recipes that import removed classes
require their original environment.
