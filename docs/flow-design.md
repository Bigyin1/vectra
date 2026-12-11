# Organizing a hardware flow with Vectra

[Project plan](plan.md) · [Experimental stub flow](stub-flow.md)

## One component release across repositories

Start with an `RtlRecipe` in the primary component's `conanfile.py`. Set
`component_kind` there. In `sources.yaml`, declare `tops` within the targets
that need them. Hard macros and compiled memories declare one logical top
across synthesis, FPGA, and verification. In each downstream recipe, put the
stage results the tool consumes in `upstream`.
[Primary RTL recipe](../examples/stub-flow/projects/soc/rtl/conanfile.py) ·
[Synthesis recipe](../examples/stub-flow/projects/soc/backend/synth/conanfile.py)

A version of a soft IP or hard macro can have several RTL recipe revisions.
Version-only catalog lookups of these RTL packages select Conan's latest
revision. Existing lockfiles retain their exact revisions. DFT and backend
publish one result per stage and component version, with the exact RTL
revision recorded as its primary package, including through intermediate stages.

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
Release a new component version to publish a replacement for an already released
downstream stage. Compiled memory can supply its physical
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
