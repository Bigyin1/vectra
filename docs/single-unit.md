# Single-unit RTL preparation and validation

The default in [`vectra.yaml`](cli.md#vectra-configuration) is
`single_unit: {ordering: packages, narrow: false}`. Set `single_unit: false`
at the root to skip both sorting and narrowing.

## Sort packages only

- **Packages come first in each glob or directory.** Vectra orders active
  package files by dependencies between packages. Other files keep their
  relative order. A file containing both a package and a module moves as a unit.
- **Order groups and compiled headers in [`sources.yaml`](sources-yaml.md#compilation-order-and-tops).**
  Place macros and shared directives before their users. Vectra stops on
  package cycles or detected changes in meaning after a move.
- **Use `ordering: none` for manual order.** Dependencies inherit the root
  `single_unit.ordering` unless they override it in their own `vectra.yaml`.

## Validate a list

Run [`check-single-unit`](cli.md#check-a-single-compilation-unit) for a strict
PySlang check before narrowing. Ordinary flow commands leave compiler
diagnostics to the EDA tool.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.

## Narrow a list

Set `single_unit: {narrow: true}` at the root to try removing unused
module files and `vlibs` for the selected tops. Vectra keeps the full list
if it cannot verify that the design and compiler errors stay the same.
