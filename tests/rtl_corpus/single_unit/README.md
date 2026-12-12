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
constructions, buffer reparses, cache hits, header lookups and source line lookups in a separate warm-up. Each timed sample runs only `order_single_unit` on the same raw inputs.
File creation, Conan, narrowing and the final correctness check are outside
the five timed samples. CI enforces compilation counts and records timings
in the benchmark JSON for comparisons on equivalent machines.

| Design | Meaning of size | Expected behavior |
| --- | --- | --- |
| [soft-unit](soft-unit) | Independent pipeline stages with a reset macro shared by two files | Compare raw and ordered inputs for `synth` and `typed`. Only the latter uses a package in its wrapper. At most two inputs require a separate macro scan regardless of pipeline depth. |
| [fanout](fanout) | Modules using one late macro | Move its provider once and retain the consumers' relative order. The `alias` target forwards a second macro. |
| [package-chain](package-chain) | Packages in reverse import order | Recover the full chain in at most two compilations. |
| [guarded-includes](guarded-includes) | Levels of two branches sharing the next guarded header | One compilation. Both header and line lookups should grow linearly as shared subtrees get deeper. |
| [header-search](header-search) | Unused headers beside a required include | Compare automatic discovery and an explicit include path for the same RTL. |
| [trial-limit](trial-limit) | Packages discovered through successive header imports | Three promotions leave one trial for a macro repair. Four exhaust the trial budget. The `headers` target isolates promotion without a macro repair. |

## Regression cases

Run `uv run --frozen pytest tests/test_single_unit_projects.py`.

- [unit-import](unit-import) moves a macro provider ahead of its first
  consumer. A shared import must still precede the provider when it uses
  a package type, function or constant. Other targets exercise local imports,
  qualified references and a local type with the same name.
- [macro-cycle](macro-cycle) also covers a multiline macro argument
  (`locked`) and nested expansions with competing providers (`conflicts`).
- [header-events](header-events) combines a macro-generated include path,
  nested guards, duplicate includes and an inactive include. Only `extra`
  loads all three headers textually after removing their standalone copies.
- [unit-scope](unit-scope) puts a testbench before its classes, typedef,
  function and task. Compare automatic ordering with a parameterized class
  and with an explicit order that keeps a forward reference.
- [duplicate-definitions](duplicate-definitions) declares a module and a
  package twice under `SECOND`. Both conflicts must fail before narrowing,
  even when the selected top uses neither definition.
- [selection](selection) keeps testbench headers out of synthesis. The
  `sim` and `restricted` targets exercise selection and exclusion.
- [shared-header](shared-header) includes the same guarded macro from two
  modules. The `early` and `reset` targets require explicit ordering due to
  a conditional read or an undefinition. The `guarded` target skips an
  inactive include before the first active inclusion.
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
