# Vectra

Vectra uses Conan to prepare hardware projects for EDA tools. Each project
declares its dependencies in `conanfile.py` and pins revisions in `conan.lock`.

`vectra install` groups direct inputs and their runtime dependencies by
[recipe type](docs/recipes.md#package-types) in
[`.vectra/inputs.yaml`](docs/recipes.md#dependency-installation) for both
[RtlRecipe](examples/projects/soc/rtl/conanfile.py) and
[PackageRecipe](examples/projects/soc/backend/synth/conanfile.py).
DFT and synthesis projects also receive a ready-to-use [synthesis file list](docs/recipes.md#synthesis-inputs)
for each direct RTL macro. RTL projects use `vectra rtl sources` on demand.

**Your tools produce the results.** `vectra publish` records the RTL checkout
or packages the files you declare in [`output.yaml`](docs/recipes.md#outputs).
See [how artifacts are published](docs/recipes.md#publishing-artifacts).

## Try RTL locally

From a virtual environment in this checkout, run the following commands.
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

The last command prints the path to `counter.sv`. Edit `sources.yaml` to
select files, tops and [RTL settings](docs/sources-yaml.md#rtl-settings).
Install `vectra[edalize]` for [Xcelium simulation](docs/cli.md#simulation).
After changing dependencies, run `vectra lock`
again and commit the updated lockfile.

## Guides

- [VS Code extension](editors/vscode/README.md) for selecting recipes, browsing
  dependency trees and package versions, and running tools.
- [Recipes, dependency scopes and publication](docs/recipes.md)
- [RTL targets and files](docs/sources-yaml.md) · [Compilation order](docs/single-unit.md)
- [CLI, workspace, simulation and Slang](docs/cli.md)
- [Development and testing](docs/development.md)
