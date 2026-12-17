# Project plan and architecture

[Documentation](README.md) · [Core concepts](flow-design.md)

> **Status** The Conan-backed library and the experimental multi-repository
> flow are implemented. The stub flow exercises package handoffs end to end.
> The next step is a pilot with real EDA tools and the shared CI registry.

## Architecture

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

The [class diagrams](advanced/object-model.md) show how the flow extends
the Vectra API and how its objects work together.

## Decisions

| # | Decision | Rationale |
| --- | --- | --- |
| D1 | Use Conan's graph, lockfiles, and revisions. | Conan selects exact recipe revisions from `conan.lock` and identifies binaries by their native references. The exported `conandata.yml` records component metadata and the pinned direct requirements. |
| D2 | Allow multiple recipe revisions for primary packages and one recipe revision per name and version for downstream stages. | Stage metadata names the exact primary revision. Each package ID within a recipe revision keeps one binary revision. Conan options can distinguish binary configurations, and retrying an identical publication succeeds. |
| D3 | Check in one authored Conan recipe per published package. | Each recipe declares its upstream handoff and private dependencies next to the code that uses them. Multiple stage recipes can share a repository. The Python flow defines which stages to run and how to invoke the tools. |
| D4 | Describe RTL inputs in `sources.yaml` and let the EDA tool elaborate the design. | Common inputs and a small set of targets cover the usual changes in files, defines, or tops. By default Vectra uses PySlang to order active SystemVerilog packages within each File Set. Flows can register [`slang`](rtl/slang.md) for strict validation. |
| D5 | Expose artifacts as paths whether they are packaged or stored on NFS. | Small files can travel in a Conan archive. Large or centrally managed files can stay at release-specific paths on shared storage. Stage code uses the same artifact interface in both cases. |

## Verification

The example uses separate Git repositories for the RTL, DFT, and backend
teams. Integration tests publish outputs to a disposable Conan registry and
retrieve them with a separate cache. They cover stage lineage, selective
downloads, workspace overrides, and both packaged and shared-storage files.
[Development and verification](development.md) · [Flow development](advanced/README.md)
