# Recipes and project files

Give each package its own directory, `conanfile.py` and `conan.lock`.
Related packages can share a repository and have independent versions.
The name prefix `demo.soc` alone creates no dependency.

## Dependency scopes

| Scope | Recipe declaration | Who needs it |
| --- | --- | --- |
| `runtime` | `requires = "demo.cpu/1.0"` | This package and its consumers |
| `build` | `self.build_input("demo.cpu/1.0")` in `requirements()` | Only the stage preparing the result |
| `dev` | `test_requires = "demo.vip/1.0"` | Local simulation and [`--dev` runs](cli.md#development-dependencies) |
| `tool` | `tool_requires = "generator/1.0"` | Conan's build environment, outside file lists and `inputs.yaml` |

**Choose the scope for each use.** The same CPU layout is optional for
[SoC RTL checks](../examples/projects/soc/rtl/conanfile.py) and required for
[synthesis](../examples/projects/soc/backend/synth/conanfile.py).

`PackageRecipe` and `RtlRecipe` provide `self.build_input(ref)` as shorthand
for the private host requirement `self.requires(ref, visible=False)`. Use the full call
for extra arguments such as `options`. Conan may still fetch private recipes
when installing a published result, but normally skips their archives and
Git checkouts.

## RTL checkout

```python
from vectra.api import ComponentKind, RtlRecipe


class Controller(RtlRecipe):
    name = "demo.controller.rtl"
    version = "1.1"
    component_kind = ComponentKind.HARD_MACRO
    requires = ("demo.stdlib/1.0", "demo.cpu/1.0")
```

- `RtlRecipe` defaults to `SOFT_IP` and tracks Git sources. Publish from a
  clean checkout with the commit available at the configured origin.
- `vectra sources --exclude-macros` skips `HARD_MACRO` and `COMPILED_MEMORY`
  branches after installation. Shared inputs reached elsewhere remain.
- Set `track_sources = False` to package models and `rtl/sources.yaml`
  alongside physical files. See [memory](../examples/projects/sram-256x32)
  and [technology library](../examples/projects/techlib) recipes.

For physical checks, run `vectra install --dev` in the
[SoC RTL project](../examples/projects/soc/rtl/conanfile.py). The manifest
lists RTL checkouts, the CPU layout and all artifacts of the SRAMs and
technology library, including their models. Run `vectra sources` separately
for the ordered HDL list.

## Prepared results

This [DFT stage](../examples/projects/soc/dft/dft-rtl) takes the SoC RTL as a
private input and publishes a directory of generated RTL.

```python
from vectra.api import PackageRecipe


class Dft(PackageRecipe):
    name = "demo.soc.dft.output"
    version = "1.3"
    outputs = {"dft_rtl": {"directory": "rtl", "entrypoint": "sources.f"}}

    def requirements(self):
        self.build_input("demo.soc/1.0")
```

## Dependency installation

1. Run `vectra lock` after changing requirements and commit `conan.lock`.
2. Run `vectra install`. For the DFT recipe above, your script can read
   `.vectra/inputs.yaml` or use `vectra sources --input demo.soc` to
   include the public RTL dependencies of `demo.soc`.
3. Have the DFT script write the generated files under `rtl/` and list them
   in `rtl/sources.f` in compilation order. Use paths relative to `rtl/`.
   For example, list `lib/scan_pkg.sv` on the first line and `dft.sv` on the next.
4. Run `vectra --remote NAME publish`. Vectra checks that `sources.f` exists
   and packages every regular file under `rtl/`, including files absent from
   the list. Keep logs and scratch files outside this directory. The DFT
   script is responsible for the paths and ordering in `sources.f`.

Publication requires a `conan.lock` with pinned recipe revisions and rejects
editable dependencies in the release graph. Conan exports `conanfile.py` and
`conandata.yml` with the direct host references, relative file names and
`dft_rtl` entrypoint. The binary contains the generated tree under
`artifacts/rtl/`. Consumers need neither the producer's `output.yaml` nor a
`sources.yaml` for the generated RTL.

A synthesis recipe that calls `self.build_input("demo.soc.dft.output/1.3")`
gets this entry in its own `inputs.yaml` (abbreviated).

```yaml
inputs:
  dft.output:
    - ref: "demo.soc.dft.output/1.3#abc123"
      namespace: demo
      component: soc
      version: "1.3"
      team: dft
      type: output
      revision: abc123
      scope: build
      artifacts:
        dft_rtl: [/cache/artifacts/rtl]
```

Run the consuming tool with the `dft_rtl` directory as its working directory
and pass `-f sources.f`. The list works across Conan caches and local workspaces.

**Only direct inputs appear.** The group is the suffix after `namespace.component`,
or `rtl` for unsuffixed RTL packages and `packages` for other unsuffixed packages.
Use the parsed fields directly in scripts. Vectra omits absent `team`, `type`
and `revision` fields. Entries may include `source` and `binary_ref`.

Paths are local to the installation. Each successful `vectra install`
rewrites the manifest, even when the selection is empty (`inputs: {}`).

## Outputs

Either recipe accepts an inline mapping or `outputs = "output.yaml"`.
In YAML, put the same names under `artifacts`.

```yaml
artifacts:
  dft_rtl: {directory: rtl, entrypoint: sources.f}
  netlist: {path: build/top.v, destination: generated/top.v}
  liberty: "*.lib"
  report: {path: reports/timing.txt, required: false}
  gds: {path: /nfs/cpu.gds, external: true}
```

- Paths start at the recipe directory. Required outputs must exist.
  A missing optional output gives an empty list.
- Globs return sorted matches. Only individual files support `destination`.
- `directory` packages all files in a dedicated subdirectory, including nested
  files. Give `entrypoint` as a filename directly inside it. Use literal paths
  without symlinks. The role exposes a single directory path in `inputs.yaml`.
- `external: true` keeps an absolute path on shared storage. Consumers need
  access to it at installation.
- Use `payload` for optional JSON metadata.

See the [example projects](../examples/projects) and their
[publication order](../tests/test_install.py).
