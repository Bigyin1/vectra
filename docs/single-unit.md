# Single-unit RTL preparation and validation

Vectra uses PySlang to put SystemVerilog packages before their users.
The downstream EDA tool decides whether it accepts the RTL. For example,
PySlang reports a forward reference in the Cheshire design that Verilator
accepts. Vectra can still prepare the list and pass it to Verilator.

Run [`check-single-unit`](#validate-a-list) separately when you want PySlang
errors to fail a local check or CI job.

## Configure an RTL flow

This optional [`vectra.yaml`](cli.md#vectra-configuration) configuration matches the defaults.

```yaml
single_unit:
  ordering: packages
  narrow: false
```

| `ordering` | `narrow: false` | `narrow: true` |
|---|---|---|
| `none` | Keep the declared order | Try narrowing in the declared order |
| `packages` | Sort packages | Sort packages, then try narrowing |

Set `single_unit: false` at the root to skip both operations. With no
selected top, Vectra keeps all inputs. A component with only defines or
library paths can contribute them without a standalone compilation.

### Ordering across components

Dependency files stay before their consumers. Each component inherits
`ordering` directly from the root unless its own `vectra.yaml` overrides it.
For example, `single_unit: {ordering: none}` keeps a dependency's hand-written
order while the root sorts its packages. The reverse works too.

Commit the file next to the component's `conanfile.py`. Vectra reads the
workspace checkout, pinned revision or published package for components
with `track_sources = False`. In a dependency, `single_unit: false` keeps
that component's order. The root controls narrowing, logs and reports.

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

A standalone `.svh` or `.vh` in `add` can supply macros to later files,
whether selected by name or by glob. Vectra stops if a package would
cross that header, unless the header itself needs the package through
an active import, a qualified name or a transitive package dependency.
Each intervening header must satisfy this rule. A header declaring an
active package is itself a sortable package file. Headers used only
through textual inclusion do not create separate boundaries.

If the list is already ordered, Vectra does not recompile it. After a
move, Vectra checks once for changes to active syntax, compiler settings
and package values. With `vlibs` it repeats library lookup. Setup errors
and unsafe moves still stop preparation.

## When to set package order manually

- With `[top.sv, defs.svh, words.sv]`, an import of `words` in `top.sv`
  alone cannot move `words.sv` past `defs.svh`. Put `defs.svh` first
  if it supplies macros for `words`.
- Vectra does not infer macro dependencies. If `defs.svh` also imports
  `words`, the import permits the move even if `words` needs a macro
  from that header. Split the definitions and imports into separate
  files and list them as `[defs.svh, words.sv, aliases.svh, top.sv]`.
- An active directive such as `timescale` or `default_nettype` can affect
  later files. Vectra refuses to move a package across a file that sets
  such a directive, including through a textual include. This also applies
  if the package file itself sets the directive. If the package order is
  already correct, Vectra skips the directive scan.
- Packages can come from dependencies. Vectra cannot pull a package from
  a later component into an earlier one. Fix the dependency direction or
  split declarations that form a cycle.

For example, moving a package with `localparam time DELAY = 1ns` from
a `1ps` time unit to a `1ns` time unit changes the stored integer from
1000 to 1. Both orders can compile without errors.

Listing `[settings.svh, words.sv, top.sv]` puts the settings in effect
before `words.sv` and its consumer. Set `ordering: none` for that component
to preserve this exact order. Declare standalone headers in `add` and
textual include paths in `incdirs` as described in
[`sources.yaml`](sources-yaml.md#compilation-order-and-tops).

## Validate a list

```sh
vectra-stub-rtl check-single-unit soc -t synth
```

The command uses the selected target, tops, defines, include directories
and libraries. It applies the configured package order and checks the
list **before narrowing**. Even with `single_unit: false` it runs an
explicit check, using `none` as the root ordering policy.

On success the command reports unused candidates for the selected tops.
On compiler errors it writes diagnostics to stderr and exits with status 1.
Active duplicate module or package declarations fail this check, even
when unused. Matching filenames alone do not trigger it.

Python flows can check exactly the list they intend to pass to their tool.

```python
from vectra.api.rtl import source_list
from vectra.api.single_unit import validate_single_unit

inputs = source_list(catalog, recipe, target="synth")
report = validate_single_unit(inputs)
```

`validate_single_unit` preserves the supplied order and returns `diagnostics`,
`unused_files` and `unused_vlibs`. A failed check returns diagnostics only.
For the expanded order before package sorting, pass `single_unit=True`
without `config` to `source_list`.

### Intentional omissions

Vectra suppresses an unknown module only when its exact name matches a
known black box or a module declared in an unselected File Set in the
root or a dependency. `--exclude-macros` uses the published macro tops
as black boxes. Python callers can set `SourceList.blackboxes`.

An explicit `exclude` of a required module still produces an error even
if an unselected File Set contains the same module. Missing packages,
includes and macros also remain errors.

## Narrow a list for an EDA tool

Enable `narrow: true` or use `sort_packages(inputs, narrow=True)` to reuse
the package sort's compilation. `narrow_single_unit(inputs)` narrows the
supplied order. Both functions are in `vectra.api.single_unit`.

**An existing PySlang error does not disqualify a reduction.** If the
selected tops elaborate, Vectra can still identify unused modules. For
example, a missing cell in `top.sv` can remain unresolved while Vectra
removes `spare.sv`. If removing `spare.sv` also removes an error, the
diagnostics differ and Vectra keeps the whole list.

- A source or individual library file qualifies only if it declares
  modules exclusively and none has an elaborated instance. Vectra keeps
  included files and files containing a backtick, even in a comment.
- An unused library directory can be removed as a whole. If a symlink
  obscures where a cell came from, Vectra keeps the search directories.
- Vectra removes candidates in one batch and compiles once more. It
  compares active syntax, loaded files, used definitions and instance
  counts, package settings and values, DPI exports and raw error messages
  including their locations and any intentionally suppressed errors.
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
