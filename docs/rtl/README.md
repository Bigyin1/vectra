# RTL quickstart

[Documentation](../README.md) · [Flow concepts](../flow-design.md) · [RTL API](../api/rtl.md)

This example runs the RTL part of the [stub flow](../stub-flow.md) in
isolation. It needs no published dependencies, downstream stages or
`components.lock`. The same API prepares RTL inputs in a larger flow.

## Prepare the environment

From the Vectra checkout, use uv to install the library and the example
commands in the same Python environment as Conan.

```sh
uv sync --frozen --extra cli
uv pip install --no-deps -e examples/stub-flow
source .venv/bin/activate
```

For a fresh Conan home, run `conan profile detect` once. If you already
have [configured profiles](../cli.md#selecting-conan-profiles), use those.

The development environment includes `vectra-rtl[slang]` for the optional check.

## Create and check a project

Use a new working directory outside the Vectra checkout.

```sh
vectra-stub-rtl init demo-counter --project-dir counter
cd counter
cat > counter.sv <<'SV'
module counter(input logic clk, output logic [7:0] count);
    always_ff @(posedge clk) count <= count + 1'b1;
endmodule
SV
vectra-stub-rtl lock
vectra-stub-rtl slang counter
```

The generated [`sources.yaml`](sources-yaml.md) selects `.` for the
`default` target, so it picks up `counter.sv`. The positional `counter`
selects the top module. A successful check writes
[`.vectra/reports/slang.yaml`](slang.md#slang-report) with `status: passed`.

`init [PACKAGE]` defaults to the current directory, `local-<directory>`
in lowercase and version `0.1.0`. Pass a Conan package name or set
`--version` to choose different coordinates. The command creates a soft IP
recipe in `conanfile.py` and a [source manifest](sources-yaml.md) in `sources.yaml`.

Run `init` again to fill in missing files. It keeps existing project files and
appends missing ignore rules for local Conan workspaces, environments, build
outputs, reports and logs. It requires no Conan profile. Run `lock` separately
after configuring Conan and declaring dependencies. Commit `conan.lock` with
the project.

## Use the Python API

Run this in the same project directory.

```python
from vectra.api.catalog import Catalog
from vectra_rtl import source_list

catalog = Catalog()
recipe = catalog.read_recipe()
inputs = source_list(catalog, recipe, "counter")
print(inputs.files)
```

Pass `inputs.files`, `incdirs`, `vlibs`, `defines` and `tops` to your tool.
Use `inputs.single_unit` to select its compilation mode. By default Vectra
sorts SystemVerilog packages within each File Set. Full elaboration is a
[separate Slang check](slang.md).

For [simulation](../api/rtl.md#simulation), declare a [sim target](sources-yaml.md#testbench-discovery)
and call `source_list(catalog, recipe, target="sim")` once. Iterate over
`inputs.tops` to launch each local bench with the same compilation inputs.

## Reference

- [Files, targets and tops](sources-yaml.md)
- [Conan options, context selectors and model libraries](variants.md)
- [Package ordering and include search](compilation.md)
- [Slang checks and diagnostics](slang.md)
- [Simulation, lint and custom tools with Edalize](edalize.md)
