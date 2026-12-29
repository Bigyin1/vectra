# Vectra

Vectra helps hardware teams share RTL, libraries and tool outputs as versioned
Conan packages. You can use it for a single RTL project or connect several
projects across repositories. Each team chooses its own tools and scripts.

A package's recipe (`conanfile.py`) declares what it needs. Conan resolves
those dependencies, and `conan.lock` pins the selected revisions. Vectra
gives your tools local paths to the files, whether they live in a Git
checkout, the Conan cache or shared storage such as NFS.

![Simplified SoC data flow. RTL feeds simulation and synthesis. Place and route consumes the synthesized netlist. Both backend stages share physical inputs.](docs/images/soc.svg)

Different tools can use different packages for the same block. In the
[example SoC](examples/projects/soc), simulation uses the CPU's
[RTL](examples/projects/soc/rtl/conanfile.py), while
[place and route](examples/projects/soc/backend/route/conanfile.py)
uses its physical layout. The two packages can evolve independently.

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

The last command prints the path to `counter.sv`. The starter project declares
one [`export` target](docs/sources-yaml.md#dependency-targets) for consumers.
Edit [`sources.yaml`](docs/sources-yaml.md)
to group files, name top modules and define targets for simulation or synthesis.
With multiple targets, select one explicitly, for example
`vectra rtl sources -t synth -o sources.f`.

## Share results between projects

1. **Declare dependencies.** Add the packages you need to the recipe. Use
   [dependency scopes](docs/recipes.md#dependency-scopes) to distinguish inputs
   your consumers also need from private build inputs and development tools.
   Run `vectra lock` and commit `conan.lock` with the recipe.
2. **Prepare the inputs.** Run `vectra install` to write
   [`.vectra/inputs.yaml`](docs/recipes.md#dependency-installation).
   It groups paths by [package type](docs/recipes.md#package-types) and lists
   dependencies before their consumers. For a dependency with `sources.yaml`, you can also
   [generate a file list](docs/recipes.md#synthesis-inputs) for a specific target.
3. **Publish the result.** Run your tools and declare the files or directories
   to share in [`outputs.yaml`](docs/recipes.md#outputsyaml). Run
   `vectra --remote NAME publish` to package the prepared files. For RTL
   stored in Git, Vectra can [record the source revision](docs/recipes.md#rtl-checkout).

For example, the [synthesis project](examples/projects/soc/backend/synth/outputs.yaml)
publishes `synth.v` as its netlist. A project that depends on this package
can find the netlist in its own `inputs.yaml` and use it without rerunning synthesis.

## Guides

- [Recipes and artifacts](docs/recipes.md) — choose dependency scopes, combine
  Git sources with generated files and publish results.
- [RTL source lists](docs/sources-yaml.md) — configure targets, file sets,
  include directories and SystemVerilog package order.
- [Simulation](docs/cli.md#simulation) — install `vectra[edalize]` for Xcelium,
  VCS or Verilator. Use `--setup-only` to inspect the generated project.
- [Slang](docs/cli.md#slang) — install `vectra[slang]` for optional RTL checks.
- [CLI and workspaces](docs/cli.md) — inspect the dependency tree and try
  changes in a local checkout before publishing.
- [VS Code extension](editors/vscode/README.md) — select recipes, browse package
  versions and run commands from the editor.
- [Development and testing](docs/development.md)
