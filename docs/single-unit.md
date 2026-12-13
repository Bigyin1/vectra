# Single-unit RTL preparation and validation

The default in [`vectra.yaml`](cli.md#vectra-configuration) is
`single_unit: {ordering: packages, narrow: false}`. Set `single_unit: false`
at the root to skip both sorting and narrowing.

## Sort packages only

- **Packages come first in each glob or directory.** Vectra orders active
  package files by dependencies between packages. Other files keep their
  relative order. A file containing both a package and a module moves as a unit.
- **Order groups and compiled headers in [`sources.yaml`](sources-yaml.md#compilation-order-and-tops).**
  A package dependency cycle stops sorting. If PySlang detects changed
  settings, constants or active code after a move, Vectra warns and keeps
  the new order. List shared directives explicitly before their users.
- **Use `ordering: none` for manual order.** Dependencies inherit the root
  `single_unit.ordering` unless they override it in their own `vectra.yaml`.

When the sorter runs, it also warns about package uses before declaration
and macros that became undefined after a move. These warnings appear during
source generation, before the EDA tool starts. Fully manual lists skip the sorter.

## Validate a list

Run [`check-single-unit`](cli.md#check-a-single-compilation-unit) for a strict
check before narrowing. It also checks manual order. For example, `defs.sv`
must precede a file that imports `defs::*` or uses `defs::word_t`, even when
PySlang accepts the reverse order. The command shows both locations and
groups file-order and input problems separately from design diagnostics.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.

## Narrow a list

Set `single_unit: {narrow: true}` at the root to try removing unused
module files and `vlibs` for the selected tops. Vectra keeps the full list
if it cannot verify that the design and compiler errors stay the same.
