# Single-unit RTL validation and narrowing

Vectra uses PySlang to check the selected RTL as one compilation unit.
By default it moves SystemVerilog packages before their users. You control
the order of other inputs in [`sources.yaml`](sources-yaml.md#compilation-order-and-tops).
The flow chooses the compilation mode of the downstream tool.

## Configure an RTL flow

This optional [`vectra.yaml`](cli.md#vectra-configuration) configuration matches the defaults.

```yaml
single_unit:
  ordering: packages
  narrow: false
```

| `ordering` | `narrow: false` | `narrow: true` |
|---|---|---|
| `none` | Check the supplied order | Check, then narrow |
| `packages` | Sort packages and check | Sort packages, check, then narrow |

Set `single_unit: false` at the root to skip all three steps. With no
selected top, Slang can infer roots for validation, but Vectra leaves
`tops` empty and keeps all inputs. A component with only defines or
library paths can contribute them without a standalone compilation.

### Ordering across components

Dependency files stay before their consumers. Each component inherits
`ordering` directly from the root unless its own `vectra.yaml` overrides it.
For example, `single_unit: {ordering: none}` keeps a dependency's hand-written
order while the root sorts its packages. The reverse works too.

Commit the file next to the component's `conanfile.py`. Vectra reads the
workspace checkout, pinned revision or published package for components
with `track_sources = False`. In a dependency, `single_unit: false` keeps
that component's order. The root controls the shared check, narrowing,
logs and reports.

### Sort packages only

PySlang sees active imports and qualified names such as `words::word_t`
under the selected defines and includes. An inactive branch adds no dependency.
Vectra moves the file providing a package before its earliest consumer,
including any packages it needs. Even a literal path in `add` can move.

For example, if `top.sv` imports `words`, the list
`[defs.svh, top.sv, spare.sv, words.sv]` becomes
`[defs.svh, words.sv, top.sv, spare.sv]`. The other files retain their
relative order. If a textual include declares the package, its includer
moves as a whole. `vlibs` stay in search order.

An already ordered list needs one compilation. After a move, Vectra
checks the new order once and rejects changes to active syntax or
comparable compiler settings and package values. With `vlibs` it repeats
library lookup. A cycle or a required move across components stops sorting.

## When to set the order manually

- List macro providers, compilation-unit imports and shared declarations
  before their users. Two different macro orders can both compile while
  selecting different branches.
- Declare include directories in `incdirs`. To compile a `.svh` or `.vh`
  directly, list the file or a matching glob in `add`. A directory entry
  selects only `.sv` and `.v` files.
- An active state directive such as `timescale` or `default_nettype` pins
  the input containing or including it. A package cannot move past it.
  List files with competing directives explicitly in the intended order.
- Use `ordering: none` to check a hand-ordered component. A dependency
  cycle between files may require splitting them.

## Validate a list

To inspect the inputs and unused candidates for a top, run

```sh
vectra-stub-rtl compile-inputs soc -t synth --check-single-unit -o inputs.yml
```

The CLI writes the resolved list as YAML and reports candidates on stderr.
It exits with status 1 on compilation errors. Active duplicate module or
package declarations fail validation even if unused. Matching filenames
alone do not cause an error.

A flow can pass its loaded configuration to
`source_list`, `RtlPackage.sources` or `testbench_sources`. For manual
inspection, use `single_unit=True` without `config` to obtain the expanded
inputs before processing.

```python
from vectra.api.rtl import source_list
from vectra.api.single_unit import validate_single_unit

inputs = source_list(catalog, recipe, target="synth", single_unit=True)
report = validate_single_unit(inputs)
```

The report contains `diagnostics`, `unused_files` and `unused_vlibs`.
Candidate analysis requires a successful check and a selected top.

### Intentional omissions

Vectra suppresses an unknown module only when its exact name matches a
known black box or a module declared in an unselected File Set in the
root or a dependency. `--exclude-macros` uses the published macro tops
as black boxes. Python callers can set `SourceList.blackboxes`.

An explicit `exclude` of a required module still produces an error even
if an unselected File Set contains the same module. Missing packages,
includes and macros also remain errors.

### Handle a failed check

The CLI stops on failure. A Python flow can inspect the diagnostics and
decide whether to pass the prepared, unpruned list to its tool.

```python
from pathlib import Path

from vectra.api.config import VectraConfig
from vectra.api.errors import SingleUnitCheckError
from vectra.api.rtl import source_list

config = VectraConfig.load(Path("vectra.yaml"))
try:
    inputs = source_list(catalog, recipe, target="synth", config=config)
except SingleUnitCheckError as error:
    if not tool_accepts(error.diagnostics):
        raise
    inputs = error.sources
```

The flow supplies `tool_accepts`. Setup failures, missing files, cycles
and unsafe moves raise `InvalidPackage` without a verified list to forward.

## Narrow a list for an EDA tool

Use `narrow: true` or call `sort_packages(inputs, narrow=True)` to reuse
the checked compilation. `narrow_single_unit(inputs)` checks and narrows
the supplied order. Both functions are in `vectra.api.single_unit`.

- A source or individual library file qualifies only if it declares
  modules exclusively and none has an elaborated instance. Vectra keeps
  included files and files containing a backtick, even in a comment.
- An unused library directory can be removed as a whole. If a symlink
  obscures where a cell came from, Vectra keeps the search directories.
- Vectra removes candidates in one batch and compiles once more. It
  compares active syntax, loaded files, used definitions and instance
  counts, package settings and values, DPI exports and raw diagnostics.
  If verification fails, it keeps the entire checked list and logs why.

Resolve again when tops, defines or library paths change. PySlang checks
one configuration and cannot guarantee identical behavior in another tool.

## Debug a run

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log \
  compile-inputs --recipe conanfile.py -t synth > inputs.yaml
```

Fold `vectra.log` by indentation. Under `sort_packages`, look for the
declaration and use behind each move, then check the final diagnostics.
`Compile inputs` shows whether PySlang reused buffers. A fresh driver
also reports entered and skipped includes. For narrowing, inspect library
lookup, unused candidates and any fallback reason.
[Resolution reports](cli.md#resolution-reports) preserve the input and
output lists for comparison.
