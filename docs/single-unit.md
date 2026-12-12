# Single-unit RTL validation and narrowing

Use PySlang to sort SystemVerilog packages, check a compilation unit and
narrow its inputs for one build configuration.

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

Set `single_unit: false` to pass the expanded list through unchanged.
Specify the order of ordinary sources and standalone headers in
[`sources.yaml`](sources-yaml.md#compilation-order-and-tops).
Declare include directories in `incdirs`.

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
how Vectra orders that component's files. For example, a dependency
with a manually prepared list can keep its order under a root that sorts
packages.

```yaml
single_unit:
  ordering: none
```

Each component inherits a missing `ordering` directly from the root.
An intermediate dependency's settings apply only to its own files.
A dependency can request `packages` when the root uses `none`.
Files never move across Conan component boundaries.

Vectra reads the dependency's configuration from the workspace checkout,
the pinned Git revision or the published package for `track_sources = False`.
The root controls narrowing, logs and reports. All components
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
To sort an existing single-unit list and narrow it in one call, use

```python
from vectra.api.single_unit import sort_packages

tool_inputs = sort_packages(inputs, narrow=True)
```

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
For example, run the following from the project directory.

```sh
CONAN_LOG_LEVEL=warning vectra-stub-rtl --log-level debug --log-file vectra.log \
  compile-inputs --recipe conanfile.py -t synth > inputs.yaml
```

Open `vectra.log` with indentation-based folding. Start at the final error
or the operation's `stopped` line and expand the preceding section. A package move appears with the original
positions and the locations of the declaration and its use.

```text
vectra: sort_packages start ... target=synth tops=1 [top] files=2
    Package sort: files=2 reuse buffers=False vlibs=0
    Violated order constraints out of 1: 1
        #2 before #1: package words must precede its import ...
    Moved earlier: 1
        file:///work/rtl/words.sv #2 -> #1
    Package sort: files=2 reuse buffers=True vlibs=0
    Checking reordered design against the original compilation
vectra: sort_packages finished in 16.8 ms
```

- **Resolve RTL components** shows target fallback, dependency overrides,
  selected cases and File Set counts.
- **Package sort** shows the compiler inputs, include events, package
  dependencies and diagnostics. Check whether an unknown module was
  blackboxed, came from an unselected File Set or remained unresolved.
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

## When to set the order manually

- Put macro providers, compilation-unit imports, typedefs and other
  shared declarations before their consumers. Their relative order is
  preserved. PySlang can accept more than one order when a macro selects
  an `ifdef` branch. A successful check alone cannot establish intent.
- Include a standalone header in `add` explicitly or through a glob.
  Headers used only for textual inclusion belong on the include path.
  An input that includes a package declaration moves as one file.
- An active directive such as `timescale` or `default_nettype` pins the
  file containing it, including a file that loads it through an include.
  List files with competing state changes explicitly. A package move
  cannot cross such a file or a Conan component boundary.
- If a package move changes active syntax, Vectra stops. Resolve a cycle
  by changing the dependencies or splitting the source files. For a list
  with the intended package order already specified, use `ordering: none`
  to validate it as supplied.

A package sort uses one compilation for an already ordered list or two
when a move is necessary. For the second compilation Vectra can reuse
the source buffers. With `vlibs` it runs the driver again to repeat
library lookup. Narrowing may add one more compilation.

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
in Python, call `sort_packages(inputs, narrow=True)`. When there are candidates, Vectra tries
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
