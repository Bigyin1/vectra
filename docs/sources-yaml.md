# RTL sources with Astli

Vectra resolves component releases from `conanfile.py` and `conan.lock`. Astli
finds the Verilog and SystemVerilog files needed for a selected top and orders
them with dependencies first. The flow receives the paths as
`SourceList.files`, with `incdirs` and `defines` for the same configuration.

```python
from vectra.api.rtl import source_list

sources = source_list(catalog, recipe, "soc_tb", variant="sim")
hdl_arguments = [str(path) for path in sources.files]
```

Pass the paths and compiler options to the EDA tool. The flow can write a
filelist in the tool's format when the tool expects one.

## Default discovery

For a Git-backed component, Vectra finds `.v` and `.sv` files recursively
under `rtl/` when it exists, or under the recipe directory otherwise. Existing
`include/` and `rtl/include/` directories are added to the include search path.
For compiled memory and technology packages, Vectra uses the model artifacts
named under `rtl/`. Those can be packaged files or absolute paths on shared
storage. A conventional single-file model needs only its artifact declaration.

Install the `rtl` extra to get Astli 0.7.0 from PyPI, or make the `astli`
executable available on `PATH`. The manylinux wheel requires glibc 2.28.
On CentOS 7, use the static musl executable from the
[Astli release](https://github.com/fischeti/astli/releases/tag/v0.7.0) with a
Vectra installation without the `rtl` extra.

## Optional sources.yaml

Add `sources.yaml` next to the RTL recipe to select candidate files, choose
mutually exclusive implementations, set preprocessor options, or list the
testbench tops offered by the flow. For model artifacts, place it at
`rtl/sources.yaml` so the RTL recipe includes it when publishing.

```yaml
sources: [rtl/common]
exclude: [rtl/common/experimental]
incdirs: [include]
testbenches: [soc_tb]
default_variant: synth
variants:
  synth:
    sources: [rtl/fpga/*.sv]
    defines: [USE_BRAM]
    dependency_variants:
      acme.bus: synth
  sim:
    sources: [rtl/model/*.sv, tb]
    defines: [SIMULATION]
    dependency_variants:
      acme.bus: model
```

- `sources` accepts files, directories, and glob patterns. A manifest lists
  its candidate paths explicitly. Relative paths start at the manifest's
  directory. Absolute paths can point to shared models or include directories.
- `variants` adds paths, include directories, and defines to the shared
  settings. A flow chooses a variant explicitly or uses `default_variant`.
- `dependency_variants` selects a variant of a direct Conan dependency by
  `namespace.component`. Each dependency can choose variants for its own
  dependencies. If more than one consumer selects a variant of a shared
  component, the selections must agree.
- `defines` applies to the whole compilation. A macro name must have a
  consistent value across the selected components.

Use the [JSON Schema](../schemas/sources.schema.json) in an editor that
supports YAML schemas.

## Physical lint

Use `exclude_macros=True` to resolve sources for physical lint. Vectra
gives Astli the fixed top names of the macro dependencies and prunes their
RTL branches. Soft IP used through another branch remains available.
`SourceList.macros` contains the exact references actually reached from the
top. Use them with `macro_artifacts()` to retrieve the physical views your
tool needs. Functional simulation uses the published macro's fixed RTL
configuration.
