# Organizing a hardware flow with Vectra

[Project plan](plan.md) · [Experimental stub flow](stub-flow.md)

## One component across repositories

Start with an `RtlRecipe` in the primary component's `conanfile.py`. Set
`component_kind` there. In `sources.yaml`, declare `tops` within the targets
that need them. Hard macros and compiled memories declare one logical top
across synthesis, FPGA, and verification. In each downstream recipe, put the
stage results the tool consumes in `upstream`.
[Primary RTL recipe](../examples/stub-flow/projects/soc/rtl/conanfile.py) ·
[Synthesis recipe](../examples/stub-flow/projects/soc/backend/synth/conanfile.py)

A version of a soft IP or hard macro can have several RTL recipe revisions.
Version-only catalog lookups of these RTL packages select Conan's latest
revision. Existing lockfiles retain their exact revisions. A stage can set
its own `version` or inherit the first upstream version. A different result
requires a new version of that stage. Every stage records the primary RTL
revision, its Conan package ID and the exact binary references of all earlier
stages. Private dependencies stay in the Conan graph.

## Selecting a macro implementation

The consumer already depends on the RTL package. To select a physical result
for it, a flow supplies the desired stage and its own mapping from stage keys
to Conan package names. RTL is the starting point. The flow defines the teams,
the number of stages and which inputs each stage uses. Use consistent stage keys
in `upstream`, the producer's `stage` field and the mapping.

```python
from vectra.api.stages import StageRequest

# The SoC recipe and its conan.lock select the CPU revision and options.
inputs = soc_recipe.macro_inputs(catalog)
cpu = next(ref for ref in inputs if ref.package_name == "demo.cpu")
request = StageRequest(
    primary=cpu,
    package_id=inputs[cpu],
    requested="route",
    packages={
        "dft-rtl": "demo.cpu.dft.output",
        "synth": "demo.cpu.be.netlist",
        "scan-tcl": "demo.cpu.dft.scan",
        "route": "demo.cpu.be.result",
    },
    constraints={"dft-rtl": "1.1"},
)
pins = catalog.resolve_stages(request)
layout = pins.result(catalog, "route")
```

An explicit result also selects its predecessors. Multiple constraints must
agree on every shared predecessor. For example, a scan script and a netlist
must refer to the same synthesis result. To detect incompatible inputs early,
call `recipe.dependency_packages(catalog)` before launching the tool.

Without a lock, Vectra looks for the highest compatible version of the
**requested stage** using Conan version order. A newer unfinished branch
does not displace a ready result. An explicit constraint on the unfinished
branch makes the request fail. Registry searches read recipe metadata and
binary references. Fetching a result downloads just its own packaged files.
When the registry returns two equivalent version spellings, Vectra requires
an exact choice. Some registries collapse equivalent spellings in search.
Use consistent version numbering, for example `1.0.0` throughout a project.

`StagePlan` groups requests by component and reads `vectra.lock`. Pass the
resulting `StageLock.components` to `recipe.publish(..., macro_selections=...)`
when a stage consumes physical views. Later stages inherit the choices
from published inputs. An incompatible local selection fails before tool
execution. Existing downstream packages without lineage need to be published
under new stage versions for this resolver.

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
libraries together. Each published hard macro uses its recorded logical top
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
