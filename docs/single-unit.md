# Single-unit RTL validation and narrowing

Use PySlang to validate, order, and narrow an RTL compilation list for one
build configuration.

## Configure an RTL flow

The CLI and Python source-list API default to package sorting and a strict
compilation check. These [`vectra.yaml`](cli.md#vectra-configuration)
settings are optional.

```yaml
single_unit:
  ordering: packages
  narrow: false
```

Choose the ordering strategy and narrowing independently. Every enabled
combination checks the list with PySlang before invoking the target tool.

| `ordering` | `narrow: false` | `narrow: true` |
|---|---|---|
| `none` | Check the supplied order | Check, then narrow |
| `packages` | Sort packages and check | Sort packages, check, then narrow |
| `full` | Resolve file order and header roles, then check | Resolve, check, then narrow |

Set `single_unit: false` to pass the expanded list through unchanged.
Changing the ordering strategy requires an explicit configuration change.
A failed full ordering never silently switches to package sorting.

Two options control `ordering: full`. Both default to `true`.

- `discover_headers` allows Vectra to infer include directories and promote
  needed headers where the File Set leaves header search open. Set it to
  `false` to use only declared inputs and include paths. Headers already
  selected by a glob still participate in textual inclusion checks.
- `respect_explicit_order` preserves the relative order of literal paths.
  Set it to `false` to let Vectra reorder them when dependencies require it.
  Explicitly listed headers stay standalone. Component boundaries,
  directive barriers and ambiguity checks still apply. Re-enable this
  option to resolve an ambiguity by listing paths in the intended order.

If no top is selected, Slang infers compilation roots. Vectra leaves
`SourceList.tops` empty and skips narrowing so a library keeps all its
modules. A component with only defines or library search paths can
contribute these without standalone compilation. Each selected simulation
bench gets its own check.

From Python, pass the loaded configuration to `source_list`,
`RtlPackage.sources`, or `testbench_sources`.

```python
from pathlib import Path

from vectra.api.config import VectraConfig
from vectra.api.rtl import source_list

config = VectraConfig.load(Path("vectra.yaml"))
inputs = source_list(catalog, recipe, target="synth", config=config)
```

### Ordering across components

Commit `vectra.yaml` next to each component's `conanfile.py` to override
how Vectra orders that component's files. For example, a dependency can
limit sorting to packages even when its consumer uses full ordering.

```yaml
single_unit:
  ordering: packages
```

Each component inherits missing values for `ordering`, `discover_headers`
and `respect_explicit_order` directly from the root configuration. An
intermediate dependency's settings apply only to its own files. A dependency
can request `full` even when the root uses `none` or `packages`. Files
never move across Conan component boundaries.

Vectra reads the dependency's configuration from the workspace checkout,
the pinned Git revision or the published package for `track_sources = False`.
The root controls narrowing, retry limits, logs and reports. All components
share one compilation check. Setting `single_unit: false` in a dependency
preserves its file order like `ordering: none`. At the root, `single_unit: false`
disables single-unit processing for the entire run.

### Sort packages only

Use `ordering: packages` when the only missing ordering information is which
SystemVerilog packages must precede their users. PySlang sees active imports
and qualified names such as `types_pkg::word_t` after preprocessing with
the selected defines and includes. A reference in an inactive branch adds
no constraint.

Vectra can move a package file even when listed literally in `add`. It sorts
inside each component using this mode and preserves the relative
order of other files. A required move across a component boundary or a
change in active syntax after the move fails with a diagnostic.
[Compiler directives](#when-to-set-the-order-manually) can also constrain the move.
Declare standalone headers and include paths in `sources.yaml`. This mode
leaves macro order, header roles and Verilog libraries alone.

If the initial order already satisfies all package references, Vectra reuses
that compilation for validation. A changed order gets one verification pass.
Use `order_single_unit(inputs, packages_only=True)` for the same operation
on an existing single-unit list.

### Handle a failed check

Compiler errors stop source resolution after Vectra accounts
for [intentional omissions](#intentional-omissions). For example, a model
from an unselected File Set can be absent, while an explicit `exclude` of
a required model still produces a diagnostic.

A Python flow decides whether its tool should run after a compilation
error. `SingleUnitCheckError.sources` preserves the prepared list with
any completed ordering. `diagnostics` contains the individual messages.
A failed check skips narrowing. Setup failures, missing input files,
cycles and ambiguous orderings raise `InvalidPackage` directly. They
provide no verified order to forward.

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

Here `tool_accepts` and `run_tool` belong to the flow. To check a list and
read its diagnostics without raising on compiler errors, use
[`validate_single_unit`](#validate-a-list).

## Debug a run

Use the same recipe, target, top and ordering strategy as the failing flow.
For example, with `single_unit.ordering` set to `full` in `vectra.yaml`,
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

The input preview prints define names and defaults to 12 examples.
Use `diagnostics.max_items` to change this limit. Enable
[resolution reports](cli.md#resolution-reports) to compare full input and
output lists without expanding the debug log.
For a report, include the command, the Vectra revision, and the failing run
from `RTL resolution` through the final diagnostic. Preserve the PySlang build,
relative file order and line numbers. Review paths, context values, Conan
messages and compiler excerpts for sensitive information before sharing.

Python callers can enable the `vectra.api.single_unit` logger at `DEBUG` with
their own logging handlers. The CLI supplies the indentation.

## Resolve the inputs

Installing `vectra` or `vectra[cli]` also installs
[PySlang](development.md#local-checks).

For manual processing, pass `single_unit=True` without `config` to `source_list`,
`RtlPackage.sources`, or `testbench_sources`. This preserves the expanded File
Set order within each component and places dependency components before their
consumers. Order macro and header inputs before their users in
[`sources.yaml`](sources-yaml.md#compilation-order-and-tops).

For manual validation, supply HDL sources. A top is optional. PySlang receives
the selected tops, defines, include directories, and Verilog libraries. It
opens an individual library file with `-v` and searches a library directory
with `-y`. These are instance search inputs. To use a library model as a
top, declare the source in `add` and select the top explicitly.
Vectra expands manifest globs during resolution. Resolved source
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
installation, raises `InvalidPackage`.

Vectra treats PySlang's `DuplicateDefinition` warning as an error. Two
active declarations of the same module or package fail validation even if
the top uses neither. The diagnostic identifies both locations. The default
strict policy rejects these conflicts. Inactive preprocessor branches and
matching filenames alone do not trigger this check.

From the CLI, pass `--check-single-unit`. Supply a top to obtain the unused-input report.

```sh
vectra-stub-rtl compile-inputs soc -t synth --check-single-unit -o inputs.yml
```

On success, the command writes the checked list as YAML and reports unused
candidates on stderr. With `ordering: none` and `narrow: false` the flag requests the report
in the same compilation. On failure it reports the error on stderr and exits
with status 1. Use the Python API below to obtain a reduced list.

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
- Each component has its own block. The root and every dependency can
  reorder files and promote headers inside their block. The order of
  blocks follows Conan. An edge that requires moving a provider across a
  component boundary stops the run.
- A package import can force a provider ahead of its user. It cannot
  establish which branch of `ifdef` the engineer intended. For example,
  if `words.sv` declares a package and defines `FEATURE` while `top.sv`
  imports that package and tests `FEATURE`, declare both paths literally
  in `add` in the intended order. A compiler error in one branch does
  not justify switching branches.
- Vectra preserves the placement of compiler directives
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

Vectra runs one initial PySlang compilation and allows up to
`single_unit.max_retries` additional ordering attempts (default 4).
A limit of 0 accepts an already ordered list and stops if a retry is
needed. Adding standalone headers, checking textual includes and reordering
files share this limit. Narrowing uses a separate verification pass.
Debug logging shows each retry and its purpose. If another attempt is
needed, the error identifies that operation
and includes the last compiler errors. A repeated order or a cycle stops
the search immediately. List the required headers and precedence-sensitive
paths explicitly in `add` to resolve these cases.

### When to set the order manually

In both `packages` and `full`, a file with an active directive such as
`timescale`, `default_nettype`, `celldefine`, `endcelldefine` or `resetall`
divides the input into regions. Vectra can sort each side independently.
It stops if a dependency requires moving that file or crossing it. A directive
in a textual include belongs to the primary file that includes it.

For example, `pre.sv` sets a time unit of 1 ns. Then `top.sv` sets it to
1 ps and imports a package from `words.sv`. Moving `words.sv` before
`top.sv` changes the package's `localparam time DELAY = 1ns` from 1000 to 1.
Both lists can compile. To keep the 1 ps unit, put that directive in a
separate file before `words.sv` and list `top.sv` after the package.
To check a fully manual list without moving anything, use `ordering: none`.

If two or more primary files in one component carry active state directives,
list all of them explicitly in the intended order. This applies even when the
current glob order compiles. Vectra treats the directives conservatively
without trying to prove that their effects are equivalent. A single such
file already in the list remains a barrier. A header discovered by `full`
that sets compiler state must be listed explicitly before it can serve as
a standalone input.

```yaml
filesets:
  rtl:
    add: [config/time.svh, config/defaults.svh, "rtl/*.sv"]
```

### What Vectra accepts automatically

| Situation | Decision |
|---|---|
| A package must precede an active user | Move the provider within its component if the order is unambiguous. |
| A required macro has one unconditional provider | In `full`, try placing the provider first. |
| A move switches an `ifdef` branch and changes active code | Stop and identify the affected file. |
| Adding or removing a standalone header changes other active code | Stop and require explicit inputs. |
| The order is ambiguous, cyclic, crosses a component boundary or exceeds the retry budget | Stop without returning an inferred order. |
| Slang cannot resolve all dependencies of a complex testbench construct | Warn about the limitation. Compilation errors still stop the run. |

When the original list compiles, Vectra compares active syntax, used definitions
and package settings and parameters. When repairing a failed compilation,
a missing macro permits new tokens at that expansion site. Slang's temporary
parser placeholders are ignored. Vectra checks the remaining active tokens
in inputs affected by preprocessing, including those in other components.
A promoted header can contribute its own declarations.

For example, fixing a missing `WIDTH` in a dependency must not enable an
unrelated `TRACE` branch in the consumer. This rule also applies if both
macros occur in the same file. Vectra compares compiler settings and resolved
package parameters available in both passes. A parameter with an unresolved
macro in its type or initializer can have a temporary Slang value, so Vectra
skips that parameter's value comparison.

These checks cannot prove design equivalence. If Vectra rejects a valid
repair, specify the intended sequence and include directories explicitly
and validate with `ordering: none` in the affected components.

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

When ordering and narrowing are enabled together, Vectra reuses the
checked compilation from the final ordering pass. For the same behavior
in Python, pass `narrow=True` to `order_single_unit`, optionally with
`packages_only=True`. When there are candidates, Vectra tries
to remove all of them in one batch and compiles the resulting list once.
The trial must preserve the identity and instance counts of used
definitions, package settings and parameters, DPI exports, raw PySlang
errors, and the active syntax of retained files. It must load no new source
paths, and every file that disappears must qualify as an unused candidate.
This comparison includes intentionally suppressed unknown-module errors.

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
