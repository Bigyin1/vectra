# Distributed hardware flow with Nix

The Nix example uses one flake per stage. A flake can live at the root of a Git
repository or in a subdirectory. A repository can therefore contain a single
stage or several related stages. Each stage has its own `flake.lock`, which
pins the Git revisions of its inputs and the Nix toolchain.

```mermaid
flowchart LR
    deps["Soft IP, tech library, two SRAMs"] --> rtl["Primary RTL"]
    rtl --> dft["DFT insertion"]
    dft --> synth["Synthesis"]
    synth --> scan["Scan Tcl"]
    synth --> route["Physical implementation"]
    scan --> route
    route --> vectors["ATPG vector simulation"]
    route --> physical["GDS, Liberty, LEF"]
    tcl["Private Tcl scripts"] --> synth
    tcl --> route
```

In the example, synthesis and physical implementation share a Git repository.
The RTL, DFT insertion, scan Tcl, and vector simulation stages each have their
own repository. The arrows describe artifact dependencies. The repository
containing physical implementation has a later commit that references the scan
flake, which in turn pins the earlier commit containing synthesis.

## Define a stage

Use `mkPrimary` for a component's first package. It declares the component
version and its shared dependencies. Use `mkStage` for subsequent stages. It
inherits the version and shared dependencies from the primary package via its
upstream stages. At a join, Vectra verifies that its upstream results originate
from the same exact primary release. In the example, physical implementation
also checks that the scan Tcl was generated for the netlist it receives. Declare
stage-specific dependencies such as Tcl scripts in that stage's flake.

For example, a consumer can import the synthesis flake from a tagged Git
revision in the `synth` subdirectory.

```nix
inputs.synthesis.url = "git+ssh://git@git.example.com/hw/backend.git?ref=refs/tags/v1.0&dir=synth";
```

Run `nix flake lock` and commit the resulting lockfile. The [flake reference
syntax](https://nix.dev/manual/nix/2.28/command-ref/new-cli/nix3-flake) also
supports branches and exact revisions. For local work, use
`--override-input` to try an input from a checkout for one invocation.

Use `command = pkgs: "..."` in `mkStage` to declare the executable and its
fixed arguments. The runner appends the path of a JSON file with `inputs`
and `outputs` mappings from roles to paths. It prepares the output
directories, checks the declared files, and writes the release receipts.
The stage picks its interpreter and tool dependencies. The example Python
stage reads the mappings and passes `pathlib.Path` values to `run`.
[Physical implementation recipe](../examples/nix-flow/stages/route.nix) · [Python stage](../examples/nix-flow/tool.py)

For HDL stages, set `modules.root` on the primary package to the source root.
`modules.top` and `modules.targets` select the default RTL configuration.
Use `mkSourceList { rtl = release.primary.modules; }` to pass an ordered JSON
source list to a stage. The helper uses the flake inputs already resolved by
Nix. The DFT insertion example uses this input to include SoC RTL, soft IP,
and both SRAM models. [Module file format](modules-yml.md)

## Build and share outputs

Run `nix build .#gds` in a physical implementation flake to build locally.
CI can publish already-built outputs to a binary cache. For a local cache the
command looks like this.

```sh
nix copy --to file:///path/to/cache .#gds .#lef
```

The stage builds its declared outputs together. Each result gets its own Nix
store output, so a consumer with the cache configured can request `.#lef`
independently. The output also includes a `release.json` receipt with its
provenance. Downstream flakes select the specific output paths their tools use.

Run `bash tests/nix/distributed.sh` to exercise the example through independent
Git remotes and a signed binary cache. The test runs the graph with Python
stages that stand in for EDA tools and with prebuilt SRAM and technology
library fixtures. It uses a fresh Nix store with builds disabled to verify
selective retrieval. `nix flake check` runs the module source-list tests.
