# RTL compilation

[RTL quickstart](README.md) · [`sources.yaml`](sources-yaml.md) · [Slang checks](slang.md)

The root [`vectra.yaml`](../configuration.md) controls compilation
and package ordering for the whole graph. The defaults are

```yaml
single_unit: true
sort_packages: true
```

Vectra keeps all selected sources, include directories and Verilog libraries.
Use File Sets, target selection and `exclude` to control the input set.

With `single_unit: true`, a macro or compilation-unit import can affect
later files. With `false`, PySlang parses each input in its own compilation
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
- **Use `sort_packages: false` for manual order.** A later call to
  `sort_packages(inputs)` still respects those boundaries.

A package dependency cycle within a File Set stops sorting. Vectra makes
one pass and warns if a move changes compiler settings, constants or active
code, leaves an early package use or makes a macro undefined. The sorted
list is still returned unless a selected top disappears. In that case,
inspect the ordering warnings and any preprocessing errors. Fully manual
lists skip the sorter.

In Python, pass the root configuration explicitly when you need the original order.

```python
from vectra.api.config import VectraConfig
from vectra.api.rtl import source_list
from vectra.api.slang import sort_packages

manual = VectraConfig(sort_packages=False)
inputs = source_list(catalog, recipe, config=manual)
ordered = sort_packages(inputs)
```

## Include search

Enable directory discovery in the root `vectra.yaml` when needed.

```yaml
auto_incdirs: true
tool_cwd: .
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
Globs expand separately. Debug logs show discovery time
per component.

By default PySlang searches `tool_cwd` first, then `incdirs`, even when
discovery is off. Set `tool_cwd` to the existing directory where the flow
launches the tool. Relative paths start at Vectra's working directory.
Vectra records the resolved directory in the source list and leaves the
process working directory unchanged. Set `tool_cwd: null` to search beside
the including file first instead.

## Time scale

The setting `slang.timescale` in `vectra.yaml` defaults to `1ns/1ps`. Vectra
passes it to PySlang during package sorting and validation.
Explicit RTL time scales take precedence. Invalid directives still produce
diagnostics. Set `slang.timescale` to `null` to restore PySlang's strict check for
mixed designs where only some elements have a time scale.

A flow can read `SourceList.slang.timescale` to match its simulator settings.
Vectra leaves external simulator arguments to the flow.
