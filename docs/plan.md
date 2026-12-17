# Project plan

> **Status** The Conan-backed library and the experimental multi-repository
> flow are implemented. The stub flow exercises package handoffs end to end.
> The next step is a pilot with real EDA tools and the shared CI registry.

## 1. What Vectra is

Vectra is a Python library for delivering the inputs and results of a hardware
flow across repositories. RTL, DFT, and backend teams can release their work
at different times while keeping each published result tied to the same
component release.

### Objectives

1. **Make stage handoffs reproducible.** A downstream team can identify the
   RTL release, earlier stage results, and private dependencies it consumes.
2. **Fetch the representation a tool needs.** Simulation can use a behavioral
   model, physical lint can use Liberty and LEF, and routing can use GDS.
   Resolving the dependency graph and downloading its artifacts are separate
   operations.
3. **Support local development and CI with the same recipes.** Developers
   can use a Conan workspace to work against a checkout. CI publishes from
   locked, released inputs.

## 2. Architecture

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
    project["Project repo<br/>conanfile.py<br/>conan.lock<br/>sources.yaml"]
    flow["Python flow<br/>CLI and stages"]
    vectra["Vectra<br/>Stage inputs<br/>and publishing"]
    conan["Conan<br/>Cache and registry"]
    git["Git<br/>RTL sources"]
    eda["EDA tools<br/>Lint · simulation<br/>DFT · backend"]

    project --> flow
    flow --> vectra
    flow --> eda
    vectra --> conan
    conan -->|Source checkout| git
```

| Part | Responsibility |
| --- | --- |
| [Flow implementation](../examples/stub-flow/src/vectra_stub_flow/) | Owns the stage graph, CLI, EDA tool calls, output roles, and typed package wrappers. |
| [Vectra API](../src/vectra/api/) | Reads recipes, resolves stage inputs, assembles RTL source lists, publishes outputs, and finds results of a component release. |
| [Conan adapter](../src/vectra/_internal/conan/) | Uses Conan for graph resolution, lockfiles, recipes, binaries, editable workspaces, and registry operations. |
| [Test support](../src/vectra/testing/) | Starts a disposable Conan registry and creates independent clients. |

### Component releases

The primary package defines the version and optional component kind. For a Git-backed
IP block, it captures the RTL commit. A technology library or each compiled
memory configuration can have its own primary package with models and physical
views. A released hard macro fixes its logical RTL top.

Downstream recipes declare earlier results in `upstream` and can set independent
versions. For example, `acme.counter.be.netlist/2.1` records the exact
recipe revision of its primary package, `acme.counter/1.0`. Shared requirements
such as a technology library come from the primary package. A stage can also
declare requirements of its own, such as Tcl scripts used during synthesis.
[Example package chain](stub-flow.md#a-components-package-chain)

A consumer can [select and lock a compatible branch](flow-design.md#selecting-stage-results)
of any multi-stage dependency. The primary recipe owns the constraints and
optional snapshot. Stages pass the results they used to their consumers.

## 3. Decisions

| # | Decision | Rationale |
| --- | --- | --- |
| D1 | Use Conan's graph, lockfiles, and revisions. | Conan selects exact recipe revisions from `conan.lock` and identifies binaries by their native references. The exported `conandata.yml` records component metadata and the pinned direct requirements. |
| D2 | Allow multiple recipe revisions for primary packages and one recipe revision per name and version for downstream stages. | Stage metadata names the exact primary revision. Each package ID within a recipe revision keeps one binary revision. Conan options can distinguish binary configurations, and retrying an identical publication succeeds. |
| D3 | Check in one authored Conan recipe per published package. | Each recipe declares its upstream handoff and private dependencies next to the code that uses them. Multiple stage recipes can share a repository. The Python flow defines which stages to run and how to invoke the tools. |
| D4 | Describe RTL inputs in `sources.yaml` and let the EDA tool elaborate the design. | Common inputs and a small set of targets cover the usual changes in files, defines, or tops. By default Vectra uses PySlang to order active SystemVerilog packages within each File Set. Flows can register [`slang`](single-unit.md#validate-a-list) for strict validation. |
| D5 | Expose artifacts as paths whether they are packaged or stored on NFS. | Small files can travel in a Conan archive. Large or centrally managed files can stay at release-specific paths on shared storage. Stage code uses the same artifact interface in both cases. |

## 4. Verification

The example uses separate Git repositories for the RTL, DFT, and backend
teams. Integration tests publish outputs to a disposable Conan registry and
retrieve them with a separate cache. They cover stage lineage, selective
downloads, workspace overrides, and both packaged and shared-storage files.
[Development and verification](development.md) · [Flow integration guide](flow-design.md)
