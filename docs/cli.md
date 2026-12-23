# Vectra commands

Run commands next to `conanfile.py` or select a recipe with `--recipe`.
Put global options before the command. For example,
`vectra --log-level debug --log-file vectra.log xcelium elab soc_tb`
logs the preparation and elaboration steps. Use `--file-links` or
`--no-file-links` to override automatic file URLs when logging to a file.

| Command | Result |
| --- | --- |
| `vectra init demo.counter.rtl` | Create missing RTL templates and update `.gitignore`. |
| `vectra lock` | Refresh `conan.lock`. Add `--update` to check remote revisions. |
| `vectra tree` | Show scopes and options without installing binaries. |
| `vectra install` | Install dependencies and print the path to [`inputs.yaml`](recipes.md#dependency-installation). Use `--output-dir` to change its directory. |
| `vectra sources -t synth -o sources.f` | Write the file list. Omit `-o` for stdout or use `--format yaml` for scripts. |
| `vectra sources --input demo.soc` | Select a direct RTL input with the consumer's Conan options. |
| `vectra --remote NAME publish` | Publish the checkout or prepared files. |

## Development dependencies

Only the working recipe contributes [`test_requires`](recipes.md#dependency-scopes).

| Commands | Development inputs |
| --- | --- |
| `install`, `sources`, `tree`, `slang` | Off by default. Add `--dev`. |
| `icarus run`, `xcelium sim`, `xcelium elab`, `xcelium gui` | On by default. Add `--no-dev` to skip. |
| `lock` | Included. Conan checks version conflicts. |
| `publish` | Excluded from resolution and `conandata.yml` requirements. |

**For a simulation file list with verification packages, run**
`vectra sources -t sim --dev`. The target selects files and `--dev` adds packages.

Test requirements leave the package ID unchanged. The Python recipe retains
the declarations. A direct Conan invocation can resolve a different graph
if it omits Conan 2.35's experimental `tools.graph:skip_test` setting.

## Workspace

Run `vectra workspace init`, then `vectra workspace add PATH` for an existing
checkout or `vectra workspace open demo.cpu/1.0` to fetch one.
`vectra workspace list` shows replacements. `vectra workspace remove PATH`
unregisters a checkout and keeps its files. Create release locks and publish
without active editables.

## Simulation

Both simulators select the `sim` target by default. Pass `-t NAME` to change
the target. A positional top selects one testbench. Omit it to run each
declared top in order. Add `--generate-only` to prepare the files and skip
tool execution.

| Command | Action |
| --- | --- |
| `vectra xcelium sim soc_tb` | Compile, elaborate and simulate. |
| `vectra xcelium elab soc_tb` | Compile and elaborate with `xrun -elaborate`. |
| `vectra xcelium gui soc_tb` | Start an interactive simulation with `xrun -gui`. |
| `vectra icarus run soc_tb` | Generate EDAM and run Icarus through Edalize. |

Xcelium requires `single_unit: true` and uses `xrun` directly. Each mode
prepares its own `sources.f` and `run.sh` in `.vectra/xcelium/<top>/<mode>/`.
For example, inspect the GUI command before running it.

```sh
vectra xcelium gui soc_tb --generate-only
sh .vectra/xcelium/soc_tb/gui/run.sh
```

Icarus writes `.vectra/icarus/<top>/edam.json`. Install `vectra[edalize]`,
Make, `iverilog` and `vvp` to run it.

## Slang

Install `vectra[slang]` and run `vectra slang soc -t synth 2>slang.log`.
PySlang skips blackbox inputs, writes diagnostics to stderr and exits
nonzero on errors. Pass extra arguments in [`sources.yaml`](sources-yaml.md#rtl-settings).

```yaml
slang:
  args: ["--timescale", "1ns/1ps", "--compat", "vcs"]
```

`--ignore-unknown-modules` hides **all** unresolved modules, including typos.
