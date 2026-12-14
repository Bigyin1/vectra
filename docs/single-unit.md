# RTL compilation modes, ordering and validation

The root [`vectra.yaml`](cli.md#vectra-configuration) controls compilation,
ordering and narrowing for the entire graph. The three settings are
independent. Their defaults are

```yaml
single_unit: true
ordering: packages
narrow: false
```

With `single_unit: true`, a macro or compilation-unit import can affect
later files. With `false`, PySlang parses each input in its own compilation
unit. Include headers where needed and import packages in each consumer.
Target `defines` apply to every unit.

Both modes support package ordering and narrowing. The flow should use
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
- **Use `ordering: none` for manual order.** A later call to
  `sort_packages(inputs)` still respects those boundaries.

A package dependency cycle within a File Set stops sorting. Vectra makes
one pass and warns if a move changes compiler settings, constants or active
code, leaves an early package use or makes a macro undefined. The sorted
list is still returned unless a selected top disappears. In that case,
inspect the ordering warnings and any preprocessing errors. Fully manual
lists skip the sorter.

After a package move in single-unit mode, Vectra reuses the RTL buffers.
With explicit `-v` libraries it can also reuse their separate syntax trees.
With `-y` directories, Slang repeats library lookup because a macro can change
which cells are needed. Vectra transfers the explicit input text to the new
driver and lets Slang reload files that cannot be decoded as UTF-8.

In Python, pass the root configuration explicitly when you need the original order.

```python
from vectra.api.config import Ordering, VectraConfig
from vectra.api.rtl import source_list
from vectra.api.single_unit import sort_packages, validate_single_unit

manual = VectraConfig(ordering=Ordering.NONE)
inputs = source_list(catalog, recipe, config=manual)
ordered = sort_packages(inputs)
report = validate_single_unit(ordered)
```

## Include search

To discover directories and then remove unused ones, set these options in
the root `vectra.yaml`. Both `auto_incdirs` and `narrow` default to `false`.

```yaml
auto_incdirs: true
tool_cwd: .
narrow: true
```

Each dependency can set `auto_incdirs` in its own `vectra.yaml`. For example,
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
For guarded includes, Vectra reuses the discovered filenames where possible.
Explicit paths outside the scan and nested include names may still require
filesystem lookups. Globs expand separately. Debug logs show discovery time
per component.

By default PySlang searches `tool_cwd` first, then `incdirs`, even when
discovery is off. Set `tool_cwd` to the existing directory where the flow
launches the tool. Relative paths start at Vectra's working directory.
Vectra records the resolved directory in the source list and leaves the
process working directory unchanged. Set `tool_cwd: null` to search beside
the including file first instead.

## Time scale

The top-level `timescale` in `vectra.yaml` defaults to `1ns/1ps`. Vectra
passes it to PySlang during package sorting, validation and narrowing.
Explicit RTL time scales take precedence. Invalid directives still produce
diagnostics. Use `timescale: null` to restore PySlang's strict check for
mixed designs where only some elements have a time scale.

A flow can read `SourceList.timescale` to match its simulator settings.
Vectra leaves external simulator arguments to the flow.

## Validate a list

Run [`check-single-unit`](cli.md#check-rtl-inputs) for a strict
check before narrowing. Both this command and `validate_single_unit(inputs)`
require at least one selected top. Pass a name such as `check-single-unit soc`
if the target provides none. Libraries without tops still support source
generation and package sorting. Source generation only requires an active
declaration for each requested top. Strict checks also elaborate the
selected roots with parameter defaults. If a tool must supply a parameter
value, use `compile-inputs` and pass the value to that tool. Narrowing
keeps the original inputs when PySlang cannot elaborate a selected root.

If PySlang finds 50 or more syntax errors in one file, Vectra stops before
elaboration and reports the first location and error count for each affected
file. This limit applies after parsing. Preprocessor and design diagnostics
do not count toward it. The check fails. Ordinary tool runs warn and keep
the original list without sorting, top validation or narrowing.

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
keeps its own package ordering advice. Set `diagnostics.pyslang_warnings: true`
in `vectra.yaml` or pass `pyslang_warnings=True` to `SourceList` to include
compiler warnings.

In Python, `report = validate_single_unit(inputs)` checks the supplied order.
Missing or invalid roots raise `InvalidPackage` before design diagnostics.
Use `report.issues` for typed diagnostics and `report.rollup` for counts.
For example, `issue.code`, `issue.component` and `issue.origin` are available
without parsing compiler output. The four error and warning properties still
return rendered text. `report.diagnostics` combines both error groups.
Check `report.unused_skipped_reason` before using `report.unused_files`,
`report.unused_vlibs` and `report.unused_incdirs`. See the
[report fields](cli.md#resolution-reports) for the corresponding YAML.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.

## Narrow a list

Set `narrow: true` at the root to try removing unused
module files, `vlibs` and `incdirs` for the selected tops. Vectra keeps the
files containing a preprocessed `bind` directive, its target definition and
the bound module or checker, even when the target has no instances.
It also preserves implementations declared by `extern module` and files
containing user-defined primitives.

[Leaf models](sources-yaml.md#leaf-models) marked `blackbox: true` are pruned
per File Set. Vectra compares `modules` with unresolved instances, active
definitions and names required by `bind` or `extern`. A match, an empty list,
a protected input or outstanding compiler errors keep the models. Shared
paths needed by another retained set stay in the list. Vectra preserves
include directories of components with leaf models. A standalone `SourceList`
treats its leaf models as one group and retains all include directories.
Removing skipped models alone needs no second PySlang compilation.

If a selected component has [encrypted models](sources-yaml.md#encrypted-models),
Vectra retains all its selected files, library paths and include directories,
including discovered ones. Other components remain eligible for narrowing.
A manually constructed `SourceList` with encrypted inputs lacks component
boundaries, so Vectra skips unused-input analysis and narrowing for that list.

Vectra tracks active includes, including nested headers and headers used by
libraries or omission checks. For implicit local lookups or includes skipped under a guard,
Vectra keeps all matching directories. Retained directories keep their
search order. A header listed in
`add` remains a compilation input even if its directory leaves `incdirs`.

Vectra first tries removing all candidates together. If that fails, it
tries the following groups in order.

1. Unused source files. If rejected, try a smaller independent subset
   that preserves files tied to errors and potential `-y` library lookups.
2. Unused Verilog libraries.
3. Unused include directories.

Each trial keeps earlier accepted removals and compares the result with
the original design and raw diagnostics. For example, a rejected library
removal still allows unused sources and include directories to be dropped.
Vectra skips empty groups and duplicate combinations, so there are at most
five trial compilations. See [attempt history](cli.md#resolution-reports).
