# Running the experimental SoC flow

[SoC diagrams](../stub-flow.md) · [CLI reference](../cli.md) · [Project recipes](../../examples/stub-flow/projects)

## Run the integration tests

Run the integration tests from the Vectra repository root. They use a local
Conan server to check publication, package retrieval, linting and simulation
source lists. The CPU synthesis tests run the same recipes in [three Git
layouts](../../README.md#choose-where-the-recipes-live) and verify that the
consumer selects the same stages and the workspace opens the correct recipe.

```sh
uv sync --frozen
uv run --frozen pytest tests/test_stub_flow.py
```

The tests use disposable repositories and a temporary registry. For a first
run, this is the only step you need.

## Run individual tools

| CLI | Commands |
|---|---|
| `vectra-stub-rtl` | `init`, `lock`, `tree`, `stages`, `stage-lock`, `publish`, `lint`, `simulate`, `slang` |
| `vectra-stub-dft` | `lock`, `tree`, `dft-rtl`, `scan-tcl`, `dft-sim`, `lint` |
| `vectra-stub-be` | `lock`, `tree`, `synth`, `pnr`, `lint` |
| `vectra-stub-workspace` | `open`, `add`, `list`, `remove`, `init` |

Use `pnr` for both synthesis paths. The recipe selects the inputs.

For a manual run, follow [environment setup](../rtl/README.md#prepare-the-environment)
and configure a Conan remote for the example. Work in a checkout with a
reachable Git upstream. The paths below start at the Vectra repository root.

## Publish the dependencies

Create and commit a `conan.lock` next to each recipe once its dependencies
are published. For example, start with the technology library.

```sh
projects=examples/stub-flow/projects
vectra-stub-rtl lock "$projects/techlib/conanfile.py"
```

RTL `lint` and `simulate` require compilation files or Verilog libraries.
Run the required builds and checks as separate CI steps for the targets
and tools chosen by the flow. Gate `vectra-stub-rtl publish` on their success.
Publication exports and uploads the prepared package without resolving RTL
File Sets, invoking source hooks or running PySlang. A hard macro or compiled
memory still records its logical top from `sources.yaml`. Conan dependencies
must have exact recipe revisions in the lockfile.

Publish in dependency order, creating each lock as you go.

1. Publish `techlib` with `vectra-stub-rtl publish "$projects/techlib/conanfile.py"`.
   The recipe tracks RTL models in Git and ships Liberty, LEF and GDS.
2. Lock and publish both SRAM packages against that technology revision.
   Each ships its RTL model and physical views. Publish the `stdlib` and
   `irq-router` RTL recipes with the same command.
3. Publish `backend-scripts` with `catalog.read_recipe(path).publish(catalog)`.
4. Publish the CPU primary and the stages of [one CPU branch](../stub-flow.md#cpu-branches).
   Then publish the SoC primary and its stages. The recipes live under
   `rtl/`, `dft/<stage>/` and `backend/<stage>/`.

## Run and publish a stage

DFT and backend stage commands run locally by default. Each run gets a
directory under `.build/` next to the recipe and prints the output paths by
role. For example, run synthesis from the Vectra repository root.

```sh
vectra-stub-be --conan-home path/to/conan-home synth \
    examples/stub-flow/projects/soc/backend/synth/conanfile.py
```

Add `--publish` to publish a stage result for downstream consumers. Use this
flag for each DFT and backend result you want to publish for the CPU or SoC.
Both modes resolve inputs through the stage's `conan.lock` and check that
the tool returned all required output roles. Packaged outputs must exist as
regular files. For shared-storage outputs, the CLI checks the absolute path
without opening the file, so a worker can run this check without the mount.

With the Conan home configured,
`vectra-stub-workspace open demo-soc-synth/1.0` opens the backend
checkout and registers the synthesis recipe directory. DFT and backend publication record the exact
Git commit and recipe directory. Publish from a committed revision that
consumers can retrieve from Git.

## Use local DFT output in synthesis

Start in `examples/stub-flow/projects/cpu/backend/synth` with the usual
release locks. The synthesis recipe already selects DFT insertion as its
upstream. Run both commands from the same workspace.

```sh
vectra-stub-workspace add ../../dft/dft-rtl
vectra-stub-dft dft-rtl ../../dft/dft-rtl/conanfile.py
vectra-stub-be synth conanfile.py
```

Synthesis uses the `dft.sv` recorded in
`../../dft/dft-rtl/.build/<package_id>/result.json`. To try an RTL edit too, register
`../../rtl` with `vectra-stub-workspace add ../../rtl`, edit `cpu.sv` and
rerun DFT insertion followed by synthesis. The stub writes receipts for the
tool inputs. A real flow receives the same paths through the stage context.

Use `vectra-stub-workspace remove ../../dft/dft-rtl` and remove any other
editable registrations to return to the published graph. The original
`conan.lock` stays in place. See [local result rules](../api/runtime.md#local-results-in-a-workspace).

## Check SoC inputs

After publishing the CPU backend result, run physical lint for the SoC from
the Vectra repository root. The command reads the SoC RTL recipe, selects
the `lint` target, and uses the design top declared for that target.

```sh
vectra-stub-rtl --conan-home path/to/conan-home lint \
    --recipe examples/stub-flow/projects/soc/rtl/conanfile.py soc --physical
```

For RTL simulation, `simulate` uses the SoC's `sim` files and defines and
discovers both testbench tops from their filenames. The SoC requests
`verif` from its dependencies, with `default` as the fallback. Run
`simulate soc_tb` to select one testbench, or
`simulate -t sim-trace` to request `trace-model` from the IRQ router.
For a recipe outside the current directory, use `simulate --recipe path/to/conanfile.py soc_tb`.

The DFT and backend `lint` commands inspect the inputs of the selected
stage. Each tool stub receives inputs from its stage context and returns
paths keyed by output role. With `--publish`, the shared runtime packages the
files with exact references to their resolved inputs.
