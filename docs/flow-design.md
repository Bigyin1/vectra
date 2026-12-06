# Organizing a hardware flow with Vectra

RTL, DFT insertion, synthesis, and physical implementation contribute to one
hardware component. The teams can own separate repositories and publish their
results at different times. Vectra connects those releases through Conan
packages so each team can retrieve the inputs for its stage by reference.

## One component release across repositories

The primary RTL package sets the component version and points to a Git commit.
Declare the component's type in the primary recipe with `component_kind`. Its
`RtlMetadata` describes the RTL top and target.
Each downstream recipe declares the previous stage results it needs in
`upstream`. Publication inherits the version and records the exact primary
package revision, so a netlist or layout can be traced to the RTL release that
produced it.

For example, `acme.counter/1.0` is the primary package for a counter component.
Its synthesis result can be published as `acme.counter.be.netlist/1.0`. The
result records the primary package's exact Conan recipe revision. The flow
defines each stage's package name and the artifacts it contains. Consumers can
construct the stage reference from the component and release version.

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
    subgraph rtl_repo["RTL repository"]
        rtl["Primary RTL package"]
    end
    subgraph dft_repo["DFT repository"]
        dft["DFT-ready RTL"]
        scan["Scan Tcl"]
    end
    subgraph be_repo["Backend repository"]
        synth["Synthesis netlist"]
        route["Backend result"]
    end
    rtl --> dft --> synth --> scan --> route
    synth --> route
```

Arrows point from a published package to its consumer. The RTL package can
already serve simulation and lint before the physical results are published.

## Shared dependencies and stage inputs

Declare dependencies that the component shares in the primary recipe's
`requires_packages`. These might be soft IP, hard macros, a technology library,
or compiled memory. Downstream stages get the same selections through
`upstream`. Each stage can declare its own requirements, such as a package of
Tcl scripts for synthesis.

Keep a `conan.lock` alongside each published recipe. CI uses it to resolve
inputs. Publication records exact revisions of the upstream packages, private
stage dependencies, and shared requirements of the primary package. A later
stage can therefore use the technology library selected by the RTL release
even if it runs from a separate repository.

`recipe.dependency_packages(catalog)` resolves the locked graph and returns the
artifacts of the recipe's direct `upstream` and `requires_packages` inputs. For
example, a stage that consumes a netlist can download that package while the
transitive synthesis inputs remain in the registry. Workspace inputs use their
local files.

Conan recipe references (`name/version#RREV`) select dependencies and appear
in lockfiles. Fetched artifacts expose the full Conan binary reference
(`name/version#RREV:package_id#PREV`) as `Record.binary_ref`. Pass that reference
to `Catalog.get()` to retrieve the exact binary. Vectra stores its metadata under
`vectra` in the exported `conandata.yml`.

Each package name and version allows one recipe revision and one binary.
Retrying with the same full Conan reference succeeds. A change to an already
published result requires a new component version. Later stages can publish
their first results under the existing version. Serialize publishing jobs for
the same release in CI because the registry checks and upload are separate
operations.

Use `Catalog.get_result(primary_ref, result_ref)` to read a stage result with
its lineage verified. Pass the exact primary recipe reference and the
coordinates of the stage package. Compiled memory can supply its physical
views from its own primary package. Use `conan list` to browse the registry.

## Tool inputs from the same component graph

The primary package declares available dependencies. `sources.yaml` describes
the common HDL files, package compilation order, and include directories.
Targets can change the files, add defines, and suggest tops. The flow passes
the assembled paths to the EDA tool, which elaborates the selected top.
[RTL source lists](sources-yaml.md)

Functional simulation can import a hard macro or compiled memory's behavioral
RTL model. For physical lint, the flow can exclude macro RTL branches and
retrieve the corresponding Liberty and LEF views. Shared RTL still contributes
files when reachable through another branch. Physical implementation can
retrieve the same macros' GDS views. Use `RtlPackage.physical_dependencies()`
to identify macro releases from Conan metadata and fetch the direct technology
libraries together. Each published hard macro uses its `synth` target, with the
common source list as its default when the target is absent. Configure the
release CI lint step with `--target synth` and the published top as
`--module <release-top>`. Local lint can select any top.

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

A technology library or each compiled memory configuration can have its own
primary package. Its RTL models are available as package artifacts.
A compiled memory's model and physical files describe the same configuration.

## Publishing and local development

The flow owns the tool calls and the stage graph. Its Python CLI reads the
recipe, resolves inputs through Vectra, and passes paths and options to the
tool. CI publishes the resulting files with the stage recipe. The next team
consumes the exact package through its own `upstream` declaration.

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

The example flow shows the package recipes, Python stage implementations, and
commands for RTL, DFT, and backend teams. [Experimental stub flow](stub-flow.md)
