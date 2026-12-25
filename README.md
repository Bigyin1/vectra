# Vectra

Vectra uses Conan to manage dependencies and share results between hardware
design teams. Use it to assemble an RTL file list, run a simulation, or give
a synthesis script the RTL, memory models and libraries it needs.

Each project has a `conanfile.py` that declares its inputs and a `conan.lock`
that pins their revisions. Vectra resolves paths to Git checkouts, files in the
Conan cache and shared storage such as NFS. Your team chooses the tools and
scripts that produce each result.

![Example SoC data flow from RTL through DFT insertion and synthesis to place and route, with a simulation branch and shared backend inputs](docs/images/soc.svg)

In the [example SoC](examples/projects/soc), the CPU supplies RTL for
[simulation](examples/projects/soc/rtl/sources.yaml) and a separate layout
for [synthesis](examples/projects/soc/backend/synth/conanfile.py).
[Place and route](examples/projects/soc/backend/route/conanfile.py) consumes
both the synthesized netlist and a [scan script](examples/projects/soc/dft/scan-tcl/conanfile.py)
derived from it. Each of these packages can have its own version and live in
the same repository as its consumers or in a separate one.

## Try RTL locally

Start in a checkout of this repository with a Python 3.10+ virtual environment.
Skip `conan profile detect` if you already have a default profile.

```sh
python -m pip install .
conan profile detect
mkdir example && cd example
vectra rtl init counter
echo 'module counter; endmodule' > counter.sv
vectra lock
vectra rtl sources
```

The last command prints the path to `counter.sv`. Edit [`sources.yaml`](docs/sources-yaml.md)
to group files, name top modules and define targets for simulation or synthesis.
With multiple targets, select one explicitly, for example
`vectra rtl sources -t synth -o sources.f`.

## Pass a result from DFT to synthesis

The [DFT recipe](examples/projects/soc/dft/dft-rtl/conanfile.py) uses
`self.build_input("demo.soc/1.0")` to make the SoC RTL a private build input.
Once that package is available, run these commands from the DFT project directory.

```sh
vectra lock
vectra install
vectra rtl sources --input demo.soc -t synth -o soc.f
```

1. **Prepare the inputs.** Commit `conan.lock` with the recipe.
   `vectra install` writes local paths to `.vectra/inputs.yaml`,
   grouped by `pkg_types` with dependencies before consumers. The last command
   generates `soc.f` for the selected RTL package and its RTL dependencies.
2. **Run DFT.** Your script reads `soc.f` and writes the transformed RTL and a
   relative `sources.f` into `rtl/`. The project declares this directory as
   one artifact in [`outputs.yaml`](examples/projects/soc/dft/dft-rtl/outputs.yaml).
3. **Publish and reuse.** `vectra --remote NAME publish` packages the prepared
   directory. In the synthesis project, `vectra install` lists the directory
   under [`inputs.dft-rtl`](docs/recipes.md#dependency-installation). The synthesis
   script can run there with `-f sources.f` without checking out the original RTL.

## Guides

- [Recipes and artifacts](docs/recipes.md) — choose dependency scopes, combine
  Git sources with generated files and publish results.
- [RTL source lists](docs/sources-yaml.md) — configure targets, file sets,
  include directories and [SystemVerilog package order](docs/single-unit.md).
- [Simulation](docs/cli.md#simulation) — install `vectra[edalize]` for Xcelium,
  VCS or Verilator. Use `--generate-only` to inspect the generated project.
- [Slang](docs/cli.md#slang) — install `vectra[slang]` for optional RTL checks.
- [CLI and workspaces](docs/cli.md) — inspect the dependency tree and try
  changes in a local checkout before publishing.
- [VS Code extension](editors/vscode/README.md) — select recipes, browse package
  versions and run commands from the editor.
- [Development and testing](docs/development.md)
