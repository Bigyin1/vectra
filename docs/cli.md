# Vectra commands

Run commands in the directory containing `conanfile.py`. Global options
such as `--conan-home`, `--remote`, `--config`, `--log-level` and `--log-file`
precede the command. Vectra loads `vectra.yaml` from the working directory
when present. Specify a remote if several are enabled.

| Command | Effect |
| --- | --- |
| `vectra init demo.counter.rtl` | Create missing RTL templates and update `.gitignore`. |
| `vectra lock` | Create or refresh the adjacent Conan lock. Use `--update` to check remote revisions. |
| `vectra tree` | Show dependencies and options. |
| `vectra install` | Fetch RTL dependencies or prepare a [direct input manifest](recipes.md). |
| `vectra sources -t synth -o sources.f` | Write the ordered file list. Omit `-o` to use stdout. |
| `vectra sources --input demo.soc --format yaml` | Select a direct RTL dependency from another recipe. |
| `vectra publish` | Publish the current checkout or existing output files. |

Use `vectra workspace init` and `vectra workspace add PATH` for a local
checkout. `vectra workspace open demo.cpu/1.0` checks out a published Git
source. `vectra workspace list` shows the replacements. `vectra workspace
remove PATH` unregisters a directory and preserves the files.

## Simulation

```sh
vectra icarus run -t sim
vectra icarus run soc_tb
vectra xcelium run soc_tb --generate-only
```

Both commands default to `sim` and use the explicit top or each declared
top in turn. Their output goes into `.vectra/<tool>/<top>/`.
`--generate-only` skips the simulator invocation. Icarus uses Edalize and
writes `edam.json`. Install `vectra[edalize]`, Make, `iverilog` and `vvp`.
Xcelium generates `sources.f` and `run.sh`, uses `xrun` directly and
requires single-unit mode.

## Slang report

Install `vectra[slang]` to run `vectra slang soc -t synth`. This optional
check writes `.vectra/reports/slang.yaml`. Override the destination with
`-o PATH`. Errors cause a nonzero exit. The report separates input and
ordering issues from design diagnostics. `--local-only` hides diagnostics
from dependencies while preserving the failure status.

```yaml
slang:
  timescale: 1ns/1ps
  compat_vcs: false
  warnings: false
  local_only: false
  args: []
  report: .vectra/reports/slang.yaml
```

Only the check interprets this section. The `timescale` supplies a fallback
for units without a directive. Set it to `null` to leave this to Slang.

## Python

```python
from vectra.api.catalog import Catalog
from vectra.api.install import install
from vectra.api.rtl import source_list

catalog = Catalog()
recipe = catalog.read_recipe()
install(catalog, recipe)
inputs = source_list(catalog, recipe, "soc_tb", target="sim")
```

`vectra.api.rtl.sort_packages(inputs)` orders a standalone list.
`vectra.api.edam.to_edam(inputs, top="soc_tb")` builds a dictionary that a
tool adapter can extend. An explicit check returns diagnostics in memory.

```python
from vectra.api.slang import SlangOptions, run_slang

result = run_slang(inputs, options=SlangOptions(warnings=True))
for issue in result.issues:
    print(issue.file, issue.line, issue.code, issue.message)
```
