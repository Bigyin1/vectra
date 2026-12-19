# RTL compilation

[RTL quickstart](README.md) · [Source manifest](sources-yaml.md) · [Slang check](slang.md)

Put compilation settings at the top of `sources.yaml`. These are the defaults.

```yaml
single_unit: true
sort_packages: true
auto_incdirs: false
```

The root manifest sets `single_unit` and `sort_packages` for the entire design.
A flow reads `SourceList.single_unit` to select its compiler mode. Package
sorting works in both compilation modes and requires no compiler.

## Sort packages only

Vectra processes components in dependency order. Each selected File Set forms
one sorting group, including explicit paths, globs and matching `select` cases.
The first occurrence of a path owns it.

1. Scan compiled files for `package` declarations and `import` statements
   inside packages. Compiled `.svh` and `.vh` files participate too.
2. Place provider files before importers in the same group. Break ties by
   input position. Keep multiple packages from one file together.
3. Put the remaining files after the packages in their original order.
   On a cycle or duplicate providers, warn and preserve the entire group's order.

The scanner ignores comments, strings and macro definitions. It sees both
branches of `` `ifdef `` and `` `ifndef ``. It does not expand macros, follow
includes or infer dependencies from qualified names such as `types::word_t`.
The scanner skips Verilog libraries and blackbox models.

Use an earlier File Set for a required macro header or a dependency that
the scanner cannot infer. For example, CVA6 uses qualified names in
`build_config_pkg.sv`, so its manifest keeps `config_pkg.sv` earlier
in the upstream file list. Set `sort_packages: false` for manual ordering.
`SourceList.package_files` still lists detected package files in input order.

## Include search

Declare `incdirs` explicitly or enable `auto_incdirs` to collect directories
containing `.h`, `.svh` or `.vh` files across the component tree. Dependencies
inherit the root setting unless they override it in their own `sources.yaml`.
Explicit directories precede discovered directories.

Directory entries in `add` compile `.sv` and `.v` files. To compile a header
as a separate input, list its path or use a matching glob. An include
directory alone never adds compilation inputs.
