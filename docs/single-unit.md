# Compilation order

**Vectra sorts packages only within a File Set.** Dependencies precede
consumers. Vectra keeps the first occurrence of each file.

1. Files declaring packages come first, ordered by explicit `import`
   statements. Other files retain their relative order.
2. A cycle or duplicate package across files triggers a warning. Vectra
   keeps the original order of that File Set.
3. The scanner uses regular expressions. It cannot evaluate macros,
   includes, conditional branches or `pkg::type_t` references. Put required
   definitions in an earlier File Set.

In `sources.yaml`, `sort_packages: false` preserves manual order.
`single_unit` controls compilation independently and defaults to `true`.

## Include search

Declare `incdirs` in [sources.yaml](sources-yaml.md#source-paths).
Optional `auto_incdirs: true` scans each selected RTL package for directories
containing `.h`, `.vh` or `.svh`. A dependency can override this setting
in its own `sources.yaml`.

[Slang](cli.md#slang) searches `tool_cwd` (default `.`) before include
directories. Set `tool_cwd: null` for lookup relative to the including file.
