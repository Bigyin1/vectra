# Vectra

Vectra prepares hardware projects from Conan packages. Each project checks in a
`conanfile.py` and `conan.lock`. Conan resolves versions and options. Vectra
makes the selected files available to local scripts and tools.

## Choose a recipe base

Use `vectra.api` to write a `conanfile.py`. It exports the two recipe bases
and `ComponentKind` for classifying RTL projects. Use the CLI to resolve
dependencies, generate file lists, run tools and publish packages.

| Base | `vectra install` | `vectra publish` |
| --- | --- | --- |
| [RtlRecipe](examples/projects/soc/rtl/conanfile.py) | Populate the dependency cache. Generate source lists later, on demand. | Record the Git checkout or package prepared models. |
| [PackageRecipe](examples/projects/soc/backend/synth/conanfile.py) | Write direct inputs and paths to `.vectra/inputs.yaml`. | Check the project's output declaration and package existing results. |

`RtlRecipe` extends `PackageRecipe`. DFT, synthesis, place and route, libraries
and scripts can all use the same general recipe. Each recipe owns its version
and declares [dependencies](docs/recipes.md#dependency-scopes) with Conan.
Use `requires` for shared RTL and `test_requires` for local verification.
Keep inputs used only to prepare an output private with `visible=False`.

```python
from vectra.api import PackageRecipe


class Synthesis(PackageRecipe):
    name = "demo.soc.be.netlist"
    version = "2.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.soc.dft.output/1.3", visible=False)
        self.requires("demo.cpu.be.result/3.0", visible=False)
```

The prefix `demo.soc` helps people identify related packages. It implies no
dependency or version constraint. The example creates two input groups,
`dft.output` and `be.result`. A synthesis script reads their paths, invokes
its tools and writes the outputs declared in `output.yaml`. Small recipes
can list them directly, for example `outputs = {"netlist": "build/top.v"}`.
Both forms give consumers the same [named artifacts](docs/recipes.md#outputs).

## Try RTL locally

Install Vectra from this checkout in a virtual environment. Configure a
Conan profile first if the current Conan home lacks one.

```sh
python -m pip install .
conan profile detect
mkdir example && cd example
vectra init demo.counter.rtl
echo 'module counter; endmodule' > counter.sv
vectra lock
vectra install
vectra sources counter
```

Edit `sources.yaml` to select File Sets and name your tops. The `default`
target is used when you omit `-t`. Packages are sorted by explicit
SystemVerilog imports inside each File Set. Source generation runs without
a compiler. Install `vectra[slang]` for a separate check or `vectra[edalize]`
and Icarus Verilog for simulation.

## Guides

- [Recipe examples, installation and publication](docs/recipes.md)
- [RTL source selection](docs/sources-yaml.md) and [editor schema](schemas/sources.schema.json)
- [Package ordering and include search](docs/single-unit.md)
- [Command reference](docs/cli.md)
- [Development and verification](docs/development.md)
