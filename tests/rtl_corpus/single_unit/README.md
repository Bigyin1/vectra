# Single-unit RTL corpus

Each directory is a project with an ordinary [sources.yaml](../../../docs/sources-yaml.md).
Static RTL and models live next to it. Repeated modules use HDL templates so the
same design can exercise both small and large compilation units.

## Inspect a design

From the repository root, choose a new output directory for each run.

```sh
uv run --frozen python -m tests.rtl_corpus.projects acquisition .build/acquisition
uv run --frozen python -m tests.rtl_corpus.projects fanout .build/fanout --size 1024
```

The output contains the RTL, the manifest and a local Conan recipe. The tests
use a private Conan home to create a lockfile alongside the generated recipe.
The renderer leaves existing output directories untouched.

| Design | What to exercise |
| --- | --- |
| [packet-router](packet-router) | Eight banks of 24 queues, two packages and one reset header. Only the reset macro requires shared preprocessor state. |
| [acquisition](acquisition) | Twelve channels of eight stages, nested headers, aliases and 144 spare models. Compare `capture` and `calibrated` with their `_auto` counterparts, which discover two packages in headers and drop a redundant standalone include. |
| [fabric](fabric) | A 119-file datapath with `synth` and `fast` implementations. The `explicit` and `ambiguous` targets exercise order-sensitive configuration headers. |
| [library](library) | Preserve library lookup order, distinguish an omitted model from an explicit exclusion and narrow unused libraries. |
| [cell-bank](cell-bank) | Retain two cells from two 32-cell libraries and remove the rest in one batch. |
| [macro-cycle](macro-cycle) | Two modules require macros defined by each other. The diagnostic should identify both edges. |

## Scale one input dimension

The `--size` option changes the `index` axis of a scalable project.
The performance tests resolve each manifest once. They count Slang driver
constructions and Python calls to `SourceManager.readHeader` in a separate
warm-up. Each timed sample runs only `order_single_unit` on the same raw inputs.
File creation, Conan, narrowing and the final correctness check are outside
the five timed samples. CI enforces compilation counts and records timings
in the benchmark JSON for comparisons on equivalent machines.

| Design | Meaning of size | Expected behavior |
| --- | --- | --- |
| [fanout](fanout) | Modules using one late macro | Move its provider once and retain the consumers' relative order. The `alias` target forwards a second macro. |
| [package-chain](package-chain) | Packages in reverse import order | Recover the full chain in at most two compilations. |
| [guarded-includes](guarded-includes) | Levels of two branches sharing the next guarded header | One compilation. Compare header lookups against the number of unique headers. Start small because the current traversal revisits shared subtrees. |
| [header-search](header-search) | Unused headers beside a required include | Compare automatic discovery and an explicit include path for the same RTL. |
| [trial-limit](trial-limit) | Packages discovered through successive header imports | Three promotions leave one trial for a macro repair. Four exhaust the trial budget. The `headers` target isolates promotion without a macro repair. |

## Reproduce open findings

Run `uv run --frozen pytest tests/test_single_unit_projects.py --runxfail`
to see the failures directly. The ordinary suite marks these cases as strict
expected failures. A fix that makes one pass requires removing its mark.

- [selection](selection) shows how a testbench header can supply a missing
  synthesis macro even when its File Set was omitted. The `sim` and
  `restricted` targets show explicit selection and exclusion.
- [shared-header](shared-header) includes the same guarded macro from two
  modules. The inferred order reports an ambiguity between the same source
  locations. The `explicit` target compiles.
- [scoped-port](scoped-port) references a package type in a port without an
  import. PySlang accepts a forward reference. Icarus requires the package
  first, as in the `explicit` target. The `local` and `unit` targets import
  `word_t` in the module header or earlier in the compilation unit. The
  `bare` and `other` targets demonstrate that neither declaring the package
  nor importing its members inside a different module makes `word_t` visible.

## Add a design

Put literal files in a new project directory. When the design repeats a unit,
add [templates/design.yaml](acquisition/templates/design.yaml) and the associated
Jinja templates. An integer axis expands to zero-based indices. A list supplies
named values. The placeholders in each output path select the axes to iterate,
including optional Python format specifiers such as `{channel:02}`. Each template
receives its indices, the axis lengths in `counts`, and the output filename's
`stem`. A path without placeholders produces one file, such as a top module.
