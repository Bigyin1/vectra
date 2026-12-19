# RTL and Slang

[API reference](README.md) · [RTL quickstart](../rtl/README.md) · [Source manifest](../rtl/sources-yaml.md)

## source_list

`vectra_rtl.source_list(catalog, project, top=None, *, target=None, context=BuildContext(), exclude_macros=False, config=None)`
prepares a `SourceList` for a tool. Pass a working RTL recipe with its
`conan.lock` or a published `Ref`. The top overrides the suggested tops.
An omitted target selects `default`. An undeclared standard target falls
back to the local default while retaining the requested mode for dependencies.

```python
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra_rtl import BuildContext, source_list
from vectra_rtl.slang import SlangReport, run_slang


def check_release(catalog: Catalog, ref: Ref, top: str) -> SlangReport:
    inputs = source_list(
        catalog,
        ref,
        top,
        target="verif",
        context=BuildContext(simulation_mode="rtl"),
    )
    return run_slang(inputs)
```

`BuildContext` is an immutable mapping of flow option names to strings.
It selects manifest cases without changing Conan package IDs.
`RtlTarget` supplies the standard names `default`, `lint`, `synth`, `fpga`,
`sim` and `verif`. A custom target is a string declared in the manifest.

## testbench_sources

`testbench_sources(catalog, project, module=None, *, target="sim", context=BuildContext(), config=None)`
takes a working `RtlRecipe` and returns a dictionary keyed by testbench top.
Each value selects one top in its `SourceList`. Omit `module` to use the
target's tops or [testbench discovery](../rtl/sources-yaml.md#testbench-discovery).
Passing `target=None` or selecting no tops raises `InvalidPackage`.

## SourceList

`SourceList(files, target, ...)` is the immutable input to an EDA tool.
Use the values in their supplied order.

| Fields | Use |
| --- | --- |
| `files`, `package_files` | Compile the ordered files once. The second tuple identifies files declaring SystemVerilog packages within the list. |
| `soft_ip_files` | Compilation paths from selected soft IP dependencies in tool order, including transitive dependencies. Excludes the current component and model packages. |
| `incdirs`, `defines`, `vlibs` | Include directories, preprocessor definitions and Verilog library files or directories |
| `target`, `tops`, `context` | The selected mode, elaboration roots and flow options |
| `single_unit`, `tool_cwd`, `slang` | Compilation mode, include search base and Slang settings |
| `macros`, `macro_inputs` | With `exclude_macros=True`, references to excluded macro branches and their `MacroInput(kind, package_id)` metadata |
| `excluded_files`, `blackboxes` | Explicit exclusions and module names or patterns used for validation |
| `encrypted_files`, `encrypted_vlibs`, `blackbox_files`, `blackbox_vlibs` | Inputs retained for the real tool and skipped during analysis |

For a working RTL component, use the existing `RtlContext` to collect
only soft IP files up to the macro boundaries.

```python
inputs = ctx.sources(target="synth", exclude_macros=True)
files = inputs.soft_ip_files
```

A downstream stage with a direct RTL input can call
`vectra_rtl.context.primary_sources(ctx, target="synth", exclude_macros=True)`
and use the same property. The tuple is a subset of `inputs.files`.
Include directories, defines and Verilog libraries belong to the full input list.

See [compilation rules](../rtl/compilation.md) and [model handling](../rtl/variants.md).

## RtlPackage

`RtlPackage(record)` wraps an RTL-capable package. `ref`, `component_kind`,
`files` and `source` describe the supplied record. Optional `metadata` is an
`RtlMetadata` object whose `top` identifies a fixed logical design top.

- `sources(catalog, module=None, *, target=None, context=BuildContext(), exclude_macros=False, lockfile=None, config=None)`
  prepares this release's source list. Use `lockfile` to apply a consumer's lock.
- `dependencies(catalog, *, kind, lockfile=None)` retrieves direct dependencies
  matching a [string RTL kind](recipes.md#rtlrecipe) and returns a tuple of records.

## Slang

Import the following functions and result types from `vectra_rtl.slang`.

- `sort_packages(sources)` returns a `SourceList` with active SystemVerilog
  package files first in each file set, sorted by package dependencies.
  Other files retain their relative order. A manually constructed list
  with no groups is one file set.
- `run_slang(sources, *, sort_packages=False)` returns a `SlangReport` in
  memory. The default checks the supplied order. Enable sorting for raw
  inputs. A missing or invalid top raises `InvalidPackage`. Design errors
  appear in the report. The [CLI](../rtl/slang.md) also writes YAML.

`SlangReport.failed` covers all errors, including those hidden by
`local_only`. Use `issues` for all findings, `visible_issues` for display
and `rollup` for counts. `order_errors`, `order_warnings`, `design_errors`
and `design_warnings` contain rendered text. `diagnostics` combines errors
with order errors first.

Each `RtlDiagnostic` provides `group`, `severity`, `code`, `message`, `file`,
`line`, `column`, `component`, `origin`, `occurrences` and an optional `hint`.
`origin` is `local`, `inherited` or `unknown`. Use `record()` for structured
output without terminal formatting and `rendered` for the human-readable excerpt.
