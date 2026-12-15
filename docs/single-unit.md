# RTL compilation modes, ordering and validation

The root [`vectra.yaml`](cli.md#vectra-configuration) controls compilation
and package ordering for the whole graph. The defaults are

```yaml
rtl:
  single_unit: true
  sort_packages: true
```

Vectra keeps all selected sources, include directories and Verilog libraries.
Use File Sets, target selection and `exclude` to control the input set.

With `rtl.single_unit` enabled, a macro or compilation-unit import can affect
later files. When disabled, PySlang parses each input in its own compilation
unit. Include headers where needed and import packages in each consumer.
Target `defines` apply to every unit.

Both modes support package ordering. The flow should use
`SourceList.single_unit` to select the same mode in its EDA tool.

## Sort packages only

- **Each File Set is sorted independently.** Vectra moves active package
  files to the front in dependency order, across all `add` entries.
  Other files keep their relative order. A file containing both a package
  and a module moves as a unit.
- **Order File Sets in [`sources.yaml`](sources-yaml.md#compilation-order-and-tops).**
  In single-unit mode, put compiled headers that define macros for packages
  in an earlier File Set.
  Vectra never moves a file across a File Set or component boundary.
- **Disable `rtl.sort_packages` for manual order.** A later call to
  `sort_packages(inputs)` still respects those boundaries.

A package dependency cycle within a File Set stops sorting. Vectra makes
one pass and warns if a move changes compiler settings, constants or active
code, leaves an early package use or makes a macro undefined. The sorted
list is still returned unless a selected top disappears. In that case,
inspect the ordering warnings and any preprocessing errors. Fully manual
lists skip the sorter.

After a package move in single-unit mode, Vectra can reuse the RTL buffers
and the separate syntax trees of explicit `-v` libraries. If any `-y` directory
is passed to Slang, Vectra starts a fresh parse of all inputs. Reordering
can change which cells the preprocessor selects.

In Python, pass the root configuration explicitly when you need the original order.

```python
from vectra.api.config import RtlOptions, VectraConfig
from vectra.api.rtl import source_list
from vectra.api.slang import sort_packages, run_slang

manual = VectraConfig(rtl=RtlOptions(sort_packages=False))
inputs = source_list(catalog, recipe, config=manual)
ordered = sort_packages(inputs)
report = run_slang(ordered)
```

## Include search

Enable directory discovery in the root `vectra.yaml` when needed.

```yaml
rtl:
  auto_incdirs: true
slang:
  tool_cwd: .
```

Each dependency can set `rtl.auto_incdirs` in its own `vectra.yaml`. For example,
set it to `false` in a large memory package to skip its header scan while the
root uses `true`. A dependency can also opt in when the root uses `false`.
Omitting the field or file inherits the run's root setting, even for
transitive dependencies. A package's override affects only that package.

Explicit `incdirs` still work with discovery disabled. Directory and glob
entries in `add` still enumerate sources and apply Git ignore rules. Listing
only individual files avoids that Git scan. With discovery enabled, Vectra
scans the package from its root, independently of File Sets, `add` and
`exclude`. It skips `.git` and ignored untracked paths.
Any directory containing a `.h`, `.vh` or `.svh` file qualifies. Discovery
does not add compilation inputs. Explicit `incdirs` come first, followed by
discovered directories in component order and lexical order within each
component. Repeated paths keep their first position.

Recursive directory entries in `add` and header discovery share directory
listings during one resolution. A new resolution sees filesystem changes.
Globs expand separately. Debug logs show discovery time
per component.

By default PySlang searches `slang.tool_cwd` first, then `incdirs`, even when
discovery is off. Set `slang.tool_cwd` to the existing directory where the flow
launches the tool. Relative paths start at Vectra's working directory.
Vectra records the resolved directory in the source list and leaves the
process working directory unchanged. Set `slang.tool_cwd` to `null` to search beside
the including file first instead.

## Time scale

The setting `slang.timescale` in `vectra.yaml` defaults to `1ns/1ps`. Vectra
passes it to PySlang during package sorting and validation.
Explicit RTL time scales take precedence. Invalid directives still produce
diagnostics. Set `slang.timescale` to `null` to restore PySlang's strict check for
mixed designs where only some elements have a time scale.

A flow can read `SourceList.slang.timescale` to match its simulator settings.
Vectra leaves external simulator arguments to the flow.

## Validate a list

Run [`slang`](cli.md#check-rtl-inputs) for a strict
check and a [YAML report](cli.md#slang-report). Both this command and `run_slang(inputs)`
require at least one selected top. Pass a name such as `slang soc`
if the target provides none. Libraries without tops still support source
generation and package sorting. Source generation only requires an active
declaration for each requested top. Strict checks also elaborate the
selected roots with parameter defaults. If a tool must supply a parameter
value, pass the corresponding `-G` override in `slang.args`.

If PySlang finds 50 or more syntax errors in one file, Vectra stops before
elaboration and reports the first location and error count for each affected
file. This limit applies after parsing. Preprocessor and design diagnostics
do not count toward it. The check fails. Ordinary tool runs warn and keep
the original list without sorting or top validation.

Base64-like text near the first error suggests an encrypted model. Verify the
file format and move encrypted inputs to a [separate File Set](sources-yaml.md#encrypted-models)
with `encrypted: true`. Remove any direct Verilog includes of those files.
Vectra never excludes a file based on this heuristic.

The check also covers manual order. For example, `defs.sv`
must precede a file that imports `defs::*` or uses `defs::word_t`, even when
PySlang accepts the reverse order. The command shows both locations and
groups file-order and input problems separately from design diagnostics.

Vectra passes `-Wnone` to PySlang by default. Slang can still create raw
diagnostics internally. Vectra skips formatting compiler warnings and
keeps its own package ordering advice. Set `slang.warnings: true`
in `vectra.yaml` to enable `-Wextra`, including width truncation warnings.
For a manually constructed
`SourceList`, pass `slang=SlangOptions(warnings=True)` from `vectra.api.config`.

In Python, `report = run_slang(inputs)` checks the supplied order.
For raw input lists, `run_slang(inputs, sort_packages=True)` sorts packages
and checks the result in one call.
Missing or invalid roots raise `InvalidPackage` before design diagnostics.
Use `report.issues` for typed diagnostics and `report.rollup` for counts.
For example, `issue.code`, `issue.component` and `issue.origin` are available
without parsing compiler output. The four error and warning properties still
return rendered text. `report.diagnostics` combines both error groups.
The API returns a `SlangReport` in memory. Only the CLI writes YAML.
With `SlangOptions(local_only=True)`, use `report.visible_issues` to display
diagnostics for the root package and global failures. `report.issues`,
`report.diagnostics` and `report.failed` still cover the whole compilation.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.
