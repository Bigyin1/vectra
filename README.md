# Vectra

Vectra uses Conan to prepare hardware projects for EDA tools. Each project
declares its dependencies in `conanfile.py` and pins revisions in `conan.lock`.

| Project | Recipe | What `vectra install` does |
| --- | --- | --- |
| RTL or simulation models | [RtlRecipe](examples/projects/soc/rtl/conanfile.py) | Downloads dependencies. Run `vectra sources` when you need a file list. |
| DFT, synthesis, layout or other artifacts | [PackageRecipe](examples/projects/soc/backend/synth/conanfile.py) | Writes paths to direct inputs in `.vectra/inputs.yaml` for your scripts. |

**Your tools produce the results.** `vectra publish` records the RTL checkout
or packages the files you declare in [`outputs`](docs/recipes.md#outputs).

## Try RTL locally

From a virtual environment in this checkout, run the following commands.
Skip `conan profile detect` if you already have a default profile.

```sh
python -m pip install .
conan profile detect
mkdir example && cd example
vectra init demo.counter.rtl
echo 'module counter; endmodule' > counter.sv
vectra lock
vectra sources
```

The last command prints the path to `counter.sv`. Edit `sources.yaml` to
select files and tops. After changing dependencies, run `vectra lock`
again and commit the updated lockfile.

## Guides

- [Recipes, dependency scopes and publication](docs/recipes.md)
- [RTL targets and files](docs/sources-yaml.md) · [Compilation order](docs/single-unit.md)
- [CLI, workspace, simulation and Slang](docs/cli.md)
- [Development and testing](docs/development.md)
