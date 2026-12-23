# Vectra commands

Run commands in the directory containing `conanfile.py`. Global options
such as `--conan-home`, `--remote`, `--config`, `--log-level` and `--log-file`
precede the command. Vectra loads `vectra.yaml` from the working directory
when present. Specify a remote if several are enabled.

| Command | Effect |
| --- | --- |
| `vectra init demo.counter.rtl` | Create missing RTL templates and update `.gitignore`. |
| `vectra lock` | Create or refresh the adjacent Conan lock. Use `--update` to check remote revisions. |
| `vectra tree` | Show active dependencies, their scopes and options. |
| `vectra install` | Fetch RTL dependencies or prepare a [direct input manifest](recipes.md). |
| `vectra sources -t synth -o sources.f` | Write the ordered file list. Omit `-o` to use stdout. |
| `vectra sources --input demo.soc --format yaml` | Select a direct RTL dependency from another recipe. |
| `vectra publish` | Publish the current checkout or existing output files. |

## Development dependencies

`install`, `sources`, `tree` and `slang` include runtime and private build
inputs by default. Pass `--dev` to include the working recipe's
[`test_requires`](recipes.md#dependency-scopes). Selecting the `sim` target
alone does not enable them. Both simulators enable them by default.
Use `--no-dev` to run a simulator without them.

```sh
vectra tree --dev
vectra install --dev
vectra sources -t sim --dev
vectra slang soc_tb -t sim --dev
vectra icarus run soc_tb --no-dev
```

`sources --input NAME` selects an active direct RTL input. It follows that
input's public dependencies. Private and development inputs of other
recipes stay out of the list. `vectra lock` always includes development
inputs of the working recipe. `vectra publish` always skips them.

## Workspace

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

## Slang

Install `vectra[slang]` and run `vectra slang soc -t synth`. Vectra uses
the PySlang driver directly. No separate executable is required. Pass a top
or declare `tops` in the selected target.

The command uses the same order as `vectra sources`, skips blackbox inputs
and prints Slang diagnostics to stderr. Errors produce a nonzero exit code.
To save diagnostics, use shell redirection such as
`vectra slang soc -t synth 2>slang.log`. The command writes no Vectra report.

Pass additional driver arguments as separate strings in `vectra.yaml`.
Only the Slang command reads this section.

```yaml
slang:
  args: ["--timescale", "1ns/1ps", "--compat", "vcs"]
```

By default Slang reports missing modules, including those from omitted
File Sets. The optional `--ignore-unknown-modules` flag affects **all**
missing modules, including misspelled names.

## Using Vectra from scripts

Run `vectra sources -t sim --dev --format yaml -o sim-inputs.yaml` to get the
resolved file list for a script. To generate an EDAM description, run
`vectra icarus run soc_tb --generate-only` and read
`.vectra/icarus/soc_tb/edam.json`.

See [Recipes](recipes.md) for the Python declarations used in `conanfile.py`.
