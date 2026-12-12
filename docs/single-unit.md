# Single-unit RTL validation and narrowing

Use PySlang to validate, order, and narrow an RTL compilation list for one
build configuration.

## Configure an RTL flow

The CLI and Python source-list API default to package sorting and a strict
compilation check. These [`.vectra.yaml`](cli.md#vectra-configuration)
settings are optional.

```yaml
experimental:
  single_unit: sort_packages
  on_check_error: error
```

| Mode | Order | Check with PySlang | Remove unused inputs |
|---|---|---|---|
| `sort_packages` (default) | Active package dependencies only | Yes | No |
| `off` | Declared order | No | No |
| `check` | Declared order | Yes | No |
| `narrow` | Declared order | Yes | Yes |
| `order` | Full ordering and header resolution | Yes | Yes |

For a soft IP without declared tops, `sort_packages` lets Slang determine the
roots and leaves `SourceList.tops` empty. This also supports package-only
lists. Empty targets with no tops or HDL inputs can supply defines alone.
Other checking modes require a top. Each selected simulation bench gets its
own check. `check` compiles once and skips unused-input analysis.

From Python, pass the loaded configuration to `source_list`,
`RtlPackage.sources`, or `testbench_sources`.

```python
from pathlib import Path

from vectra.api.config import VectraConfig
from vectra.api.rtl import source_list

config = VectraConfig.load(Path(".vectra.yaml"))
inputs = source_list(catalog, recipe, target="synth", config=config)
```

### Sort packages only

Use `sort_packages` when the only missing ordering information is which
SystemVerilog packages must precede their users. PySlang sees active imports
and qualified names such as `types_pkg::word_t` after preprocessing with
the selected defines and includes. A reference in an inactive branch adds
no constraint.

Vectra can move a package file even when listed literally in `add`. It sorts
inside each component, including dependencies, and preserves the relative
order of other files. A required move across a component boundary or a
change in active syntax after the move fails with a diagnostic.
Declare standalone headers and include paths in `sources.yaml`. This mode
leaves macro order, header roles and Verilog libraries alone.

If the initial order already satisfies all package references, Vectra reuses
that compilation for validation. A changed order gets one verification pass.
Use `order_single_unit(inputs, packages_only=True)` for the same operation
on an existing single-unit list.

### Handle a failed check

By default, compiler errors stop source resolution after Vectra accounts
for [intentional omissions](#intentional-omissions). For example, a model
from an unselected File Set can be absent, while an explicit `exclude` of
a required model still produces a diagnostic.

If a target tool accepts a construct that Slang rejects, use this policy
in `.vectra.yaml`.

```yaml
experimental:
  on_check_error: warn
```

Vectra still runs the check. It logs the remaining diagnostics and returns
the prepared list, keeping any completed ordering. A failed check skips
narrowing. The target tool can then decide whether to accept the design.
The policy only covers compiler diagnostics on a prepared list. Missing
inputs, a failed Slang setup, a package cycle or an ambiguous order still
stop the flow.

A Python flow can decide for each failure using the default strict policy.
The exception carries the prepared list and individual diagnostic messages.

```python
from vectra.api.errors import SingleUnitCheckError
from vectra.api.rtl import source_list

try:
    inputs = source_list(catalog, recipe, target="synth")
except SingleUnitCheckError as error:
    if not tool_accepts(error.diagnostics):
        raise
    inputs = error.sources

run_tool(inputs)
```

Here `tool_accepts` and `run_tool` belong to the flow. A flow that always
continues on check errors can instead pass
`VectraConfig.model_validate({"experimental": {"on_check_error": "warn"}})`
as `config`.

## Debug a run

Use the same recipe, target, top and experimental mode as the failing flow.
For example, with `experimental.single_unit` set to `order` in `.vectra.yaml`,
run the following from the project directory.

```sh
CONAN_LOG_LEVEL=warning vectra-stub-rtl --log-level debug --log-file vectra.log \
  compile-inputs --recipe conanfile.py -t synth > inputs.yaml
```

Open `vectra.log` with indentation-based folding. Start at the final error
or the operation's `stopped` line and expand the preceding section. A failed
intermediate compilation can be part of a successful repair. This shortened
example shows how to follow a macro from a failing use to its provider.

```text
vectra: order_single_unit start ... target=synth tops=1 [top] files=2
    Resolve header roles
        Order attempt 0: files=2 reuse buffers=False vlibs=2
            PySlang errors before omission filtering: 2
                file:///work/rtl/top.sv#L2,12 DiagCode(UnknownDirective) ...
    Resolve file order
        Violated order constraints out of 1: 1
            #2 before #1: macro WIDTH must be defined before use ...
        Moved earlier: 1
            file:///work/rtl/width.sv #2 -> #1
        Single-unit trial 1/4: reordering files
        Order attempt 1: files=2 reuse buffers=False vlibs=2
            ...
        Single-unit errors after omission filtering: 0
    Order accepted: retries=1/4 files=2 textual headers removed=0
vectra: order_single_unit finished in 16.8 ms
```

- **Resolve RTL components** shows target fallback, dependency overrides,
  selected cases and File Set counts. A literal path constrains file order.
- **Resolve header roles** records include events, skipped headers and
  standalone providers. Attempt 0 is the initial compilation.
- **Resolve file order** shows unsatisfied dependencies, one-based positions
  in that attempt, retries and the remaining errors. Check whether an
  unknown module was blackboxed, came from an unselected File Set or
  remained unresolved.
- **narrow_single_unit** shows library lookup, removal candidates and the
  outcome of recompiling the reduced list. A warning explains any fallback.

The input preview prints define names and limits long lists to 12 examples.
For a report, include the command, the Vectra revision, and the failing run
from `RTL resolution` through the final diagnostic. Preserve the PySlang build,
relative file order and line numbers. Review paths, context values, Conan
messages and compiler excerpts for sensitive information before sharing.

Python callers can enable the `vectra.api.single_unit` logger at `DEBUG` with
their own logging handlers. The CLI supplies the indentation.

## Resolve the inputs

In this checkout, follow the [local PySlang setup](development.md#local-checks).
When installing Vectra with pip on Python 3.10, install the fork's wheel
alongside `vectra` for the Python API or `vectra[cli]` for the CLI.
For manual processing, pass `single_unit=True` without `config` to `source_list`,
`RtlPackage.sources`, or `testbench_sources`. This preserves the expanded File
Set order within each component and places dependency components before their
consumers. Order macro and header inputs before their users in
[`sources.yaml`](sources-yaml.md#compilation-order-and-tops).

For manual validation, supply a top and an HDL source or library. PySlang receives
the selected tops, defines, include directories, and Verilog libraries. It
opens an individual library file with `-v` and searches a library directory
with `-y`. Vectra expands manifest globs during resolution. Resolved source
and library paths with literal `*` or `?` are rejected because PySlang would
expand them again.

## Validate a list

```python
from vectra.api.rtl import source_list
from vectra.api.single_unit import validate_single_unit

inputs = source_list(catalog, recipe, target="synth", single_unit=True)
report = validate_single_unit(inputs)
```

The report exposes `diagnostics`, `unused_files`, and `unused_vlibs`. Unused
candidates are reported when the list passes validation. A compilation error
appears in `diagnostics`. A setup failure, such as a missing PySlang
installation or missing tops, raises `InvalidPackage`.

Vectra treats PySlang's `DuplicateDefinition` warning as an error. Two
active declarations of the same module or package fail validation even if
the top uses neither. The diagnostic identifies both locations. The default
strict policy rejects these conflicts. Inactive preprocessor branches and
matching filenames alone do not trigger this check.

From the CLI, pass `--check-single-unit` and supply a top on the command line
or in the selected target.

```sh
vectra-stub-rtl compile-inputs soc -t synth --check-single-unit -o inputs.yml
```

On success, the command writes the checked list as YAML and reports unused
candidates on stderr. In `check` mode the flag requests this extra report
in the same compilation. On failure it reports the error on stderr and exits
with status 1, even with `on_check_error: warn`. Omit the flag to use the
flow's error policy. Use the Python API below to obtain a reduced list.

### Intentional omissions

Vectra suppresses an unknown-module error only for an exact name it can
identify as intentionally omitted.

- With `exclude_macros=True` in the resolver or `--exclude-macros` in the
  CLI, Vectra uses the published logical tops of excluded macro dependencies
  as black boxes.
- For a File Set omitted from the selected target, PySlang looks for the
  exact module declaration in its available files using the selected
  defines and include directories. Debug logging identifies the missing
  module, component, File Set, and target.
- An explicit `exclude` in a selected File Set leaves missing module
  references as errors. This also applies when an unselected File Set
  contains the same module.

Use explicit names in `SourceList.blackboxes` to allow additional missing
models by name. Errors involving other modules, packages, includes, or
macros are still reported.

## Resolve file order from dependencies

```python
from vectra.api.single_unit import order_single_unit

ordered = order_single_unit(inputs)
```

This opt-in step repairs order before validation or narrowing. It uses
PySlang for macro diagnostics, imports and qualified package references, and NetworkX
for precedence and cycle checks. The remaining `SourceList` fields keep their
resolved values.

- With no `incdirs` on a selected File Set, ordering searches for
  `.svh` and `.vh` headers in its source trees and shared component
  directories. Declared include paths stay first. An explicit list,
  including `[]`, skips automatic discovery for that File Set.
  Discovery skips headers and directories belonging only to unselected
  File Sets. Explicit include paths and direct textual includes still
  follow the compiler's normal lookup rules.
- An entry such as `add: [rtl]` makes headers under `rtl` candidates for
  discovery. They are available through textual inclusion. When PySlang
  reports a missing macro or package and a single candidate provides it,
  Vectra tries that header as a standalone compilation input. Multiple
  candidates for a missing package require explicit selection.
- If PySlang confirms that a globbed header is loaded through a textual
  include from a retained source, Vectra can remove the standalone
  occurrence. This includes nested headers and paths expanded from macros.
  A guard skip suggests a candidate, but Vectra must observe the header
  being read after removal. Inactive branches supply no such evidence.
  A literal header path requires standalone compilation.
- A unique, unconditional macro definition can move before a required
  expansion. Vectra also follows simple forwarding macros with unambiguous
  definitions. Multiple consumers can include the same private, guarded
  definition when each reads it only after inclusion. Reading it earlier,
  redefining it or using `undef` can still require an explicit order.
- Both an active import and a qualified use such as `types_pkg::word_t`
  require the package source to precede the consumer. This applies to
  port types and to references inside included headers. A package
  declaration alone does not make its members visible without qualification.
- For a visible compilation-unit import such as `import p::*;` or
  `import p::word_t;`, Vectra uses PySlang's `declaringPackage` to keep the
  import ahead of unqualified references to bound types, calls and values.
  This matters when another dependency moves the consumer earlier. An
  unresolved name alone cannot identify its package. Place the import
  before the first use. Re-exports and complex scopes can still require
  explicit ordering.
- For declarations outside modules and packages (`$unit`), Vectra follows
  simple class inheritance, direct variable and argument types, and calls
  to functions, tasks and class methods that PySlang binds. It keeps an
  existing constraint if a forward reference conflicts with it.
  Parameterized classes, unresolved bases, method prototypes, forward
  declarations, mutual references and imports at unit scope can require
  manual ordering. Vectra warns once per ordering run when
  it encounters these cases or a conflicting constraint. Check the indicated
  location and list the affected files explicitly. The warning does not
  suppress compilation errors or guarantee detection of every dependency.
- The relative order of literal paths in `add` is required. This also
  applies if a preceding glob already found the same path. For a list
  assembled directly in Python, the supplied sequence is also required.
  Conflicting dependencies are reported with the relevant files.
- Globs and directory entries enumerate files. Their expansion order breaks
  ties between independent inputs. A glob with one match still permits
  reordering, as in the [exact filename example](sources-yaml.md#compilation-order-and-tops).
  When several positions would change
  macro behavior, Vectra reports the macro and both locations. List the
  relevant files literally to choose their order.
- Files from dependencies keep their resolved sequence before files from
  the current target. Inference and header promotion apply to the current
  target's files. Vectra preserves the placement of compiler directives
  that affect a compilation unit. Textual includes contribute
  to the file that loads them. A computed include, a directive emitted by
  a macro, or an `undefineall` can require explicit ordering with other
  macro users. When an ordering constraint comes from a macro expansion,
  diagnostics show the call chain and the available definition locations.
  For a multiline macro argument the reported line points to the argument.
- Library search order comes from the resolved configuration. Ordering
  leaves `vlibs` intact and skips library-only directories during automatic
  header discovery. Declare shared headers separately in `incdirs` or `add`.

On designs with few cross-file macros, Vectra uses the original source
text loaded by PySlang to skip redundant directive scans. It also skips
the package traversal for self-contained declarations in files with no
possible package references, classes or preprocessor directives. These
shortcuts require no configuration. All inputs still go through PySlang
together, including files that need no reordering.

Each ordering call owns its Slang source cache. Retries reuse file contents
and parse the new order with fresh preprocessor state and a new compilation.
Only buffers from the current attempt count toward its include and design
checks. With `vlibs`, each attempt runs the full driver so library lookup
can follow the new order. A subsequent call reads the files again.

Vectra runs one initial PySlang compilation and at most four retries per
ordering request. Adding standalone headers, checking textual includes and
reordering files share this limit. Debug logging shows each retry and its
purpose. If another attempt is needed, the error identifies that operation
and includes the last compiler errors. A repeated order or a cycle stops
the search immediately. List the required headers and precedence-sensitive
paths explicitly in `add` to resolve these cases.

If the authored order already compiles, a repair must also preserve the active syntax and used
definitions. Compiler directives, ambiguous definitions, and dependency
cycles can require a manually ordered list.

## Narrow a list for an EDA tool

```python
from vectra.api.single_unit import narrow_single_unit

tool_inputs = narrow_single_unit(inputs)
```

Pass `tool_inputs` to the tool for the same tops and defines. The function
validates the original list itself and raises `InvalidPackage` if it fails.
It returns a `SourceList` whose remaining inputs keep their original order,
include directories, and compiler options.

### Removal rules

- A source file or individual Verilog library file is a candidate when its
  active top-level declarations consist of one or more modules and none of
  those modules has an elaborated instance. A file with even one used module
  stays.
- Include files and files containing a backtick are kept. This protects
  preprocessor directives conservatively, including cases where a backtick
  occurs only in a comment. Files containing packages or other top-level
  constructs also stay.
- A Verilog library directory can be removed as a whole when Slang found
  no required files through it. A primary input, textual include or direct
  `-v` file under the same directory does not by itself require a `-y` entry.
  Retained directories remain search directories in their original order.
  If a symlink points outside all search directories and Slang reports only
  its destination, Vectra conservatively keeps the directory list.
- A plain module file whose only instantiation is in an inactive `ifdef`
  branch can be a candidate. Resolve and narrow a fresh list whenever the
  tops or defines change.

### Verification and fallback

Vectra first compiles the original list. When there are candidates, it tries
to remove all of them in one batch and compiles the resulting list once.
The trial must preserve the identity and instance counts of used
definitions, DPI exports, raw PySlang errors, and the active syntax of retained
files. It must load no new source paths, and every file that disappears
must qualify as an unused candidate. This comparison includes intentionally
suppressed unknown-module errors.

For example, an unused module can cause PySlang to load a library file
containing `default_nettype`. If removing the unused module also drops that
protected library file, Vectra returns the original list and logs the reason.
Any failed or inconclusive trial returns the original list as a whole.
Vectra makes at most one removal attempt.

### Limits

The result is specific to the selected configuration and to PySlang's
interpretation of it. Use the same compilation mode, tops, defines, and
library search rules in the downstream tool. The comparison covers one
build configuration as interpreted by PySlang. Cross-tool equivalence and
minimum lists across targets are outside its scope. The flow controls the
order of inputs within the compilation unit.
