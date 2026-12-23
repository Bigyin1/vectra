# Compilation order

1. Dependencies precede their consumers. Each selected File Set forms one group.
   Vectra keeps the first occurrence of each file.
2. Within a group, files declaring packages come first. The sorter scans
   `package` and `import` with regular expressions and orders providers before
   importers. Other files retain their relative order.
3. List compiled `.svh` and `.vh` files explicitly or use a matching glob.
   Put macro definitions in a separate, earlier File Set when order matters.
4. Conditional branches, includes, macros and scoped names such as `pkg::type_t`
   are outside the import scan. Keep these dependencies in the intended
   order yourself. A cycle or duplicate package across files in a group
   triggers a warning and preserves the original group order.

Use `sort_packages: false` in `vectra.yaml` for fully manual order.
`single_unit` controls compilation mode independently and defaults to `true`.

## Include search

Declare `incdirs` in [sources.yaml](sources-yaml.md). With `auto_incdirs: true`
Vectra appends directories containing `.h`, `.vh` or `.svh` in each selected
RTL package. A dependency can override discovery for its own tree in
`vectra.yaml`. The default is off.

The optional Slang check searches `tool_cwd` before the include directories.
Set `tool_cwd: null` for lookup relative to the including file.
