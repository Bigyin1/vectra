# Single-unit RTL preparation and validation

The default in [`vectra.yaml`](cli.md#vectra-configuration) is
`single_unit: {ordering: packages, narrow: false}`. The root configuration
applies to the entire graph. Vectra ignores dependency `vectra.yaml` files.

## Sort packages only

- **Each File Set is sorted independently.** Vectra moves active package
  files to the front in dependency order, across all `add` entries.
  Other files keep their relative order. A file containing both a package
  and a module moves as a unit.
- **Order File Sets in [`sources.yaml`](sources-yaml.md#compilation-order-and-tops).**
  Put compiled headers that define macros for packages in an earlier File Set.
  Vectra never moves a file across a File Set or component boundary.
- **Use `single_unit: {ordering: none}` for manual order.** A later call to
  `sort_packages(inputs)` still respects those boundaries.

A package dependency cycle within a File Set stops sorting. Vectra makes
one pass and warns if a move changes compiler settings, constants or active
code, leaves an early package use or makes a macro undefined. The sorted
list is still returned. Fully manual lists skip the sorter.

In Python, pass the root configuration explicitly when you need the original order.

```python
from vectra.api.config import Ordering, SingleUnitOptions, VectraConfig
from vectra.api.rtl import source_list
from vectra.api.single_unit import sort_packages, validate_single_unit

manual = VectraConfig(single_unit=SingleUnitOptions(ordering=Ordering.NONE))
inputs = source_list(catalog, recipe, config=manual)
ordered = sort_packages(inputs)
report = validate_single_unit(ordered)
```

## Validate a list

Run [`check-single-unit`](cli.md#check-a-single-compilation-unit) for a strict
check before narrowing. It also checks manual order. For example, `defs.sv`
must precede a file that imports `defs::*` or uses `defs::word_t`, even when
PySlang accepts the reverse order. The command shows both locations and
groups file-order and input problems separately from design diagnostics.

In Python, `report = validate_single_unit(inputs)` checks the supplied order.
Inspect `report.order_errors`, `report.design_errors`, `report.order_warnings`
and `report.design_warnings`. `report.diagnostics` combines both error groups.
`report.unused_files`, `report.unused_vlibs` and `report.unused_incdirs` list
candidates for the selected tops.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.

## Narrow a list

Set `single_unit: {narrow: true}` at the root to try removing unused
module files, `vlibs` and `incdirs` for the selected tops. Vectra tracks active
includes, including nested headers and headers used by libraries or omission
checks. If Slang finds a header beside its source or skips a repeated include
under a guard, Vectra keeps every declared directory that provides the same
relative path. Retained directories keep their search order. A header listed in
`add` remains a compilation input even if its directory leaves `incdirs`.
Vectra keeps the full list if a trial compilation changes the design or errors.
