# Vectra commands

Run commands next to `conanfile.py`. Vectra reads `vectra.yaml` from the
working directory. Put global options such as `--config`, `--conan-home`,
`--remote`, `--log-level` and `--log-file` before the command.

| Command | Result |
| --- | --- |
| `vectra init demo.counter.rtl` | Create missing RTL templates and update `.gitignore`. |
| `vectra lock` | Refresh `conan.lock`. Add `--update` to check remote revisions. |
| `vectra tree` | Show scopes and options without installing binaries. |
| `vectra install` | Fetch dependencies. For general recipes, write [`inputs.yaml`](recipes.md#dependency-installation). Use `--output-dir` to change its directory. |
| `vectra sources -t synth -o sources.f` | Write the file list. Omit `-o` for stdout or use `--format yaml` for scripts. |
| `vectra sources --input demo.soc` | Select a direct RTL input with the consumer's Conan options. |
| `vectra --remote NAME publish` | Publish the checkout or prepared files. |

## Development dependencies

Only the working recipe contributes [`test_requires`](recipes.md#dependency-scopes).

| Commands | Development inputs |
| --- | --- |
| `install`, `sources`, `tree`, `slang` | Off by default. Add `--dev`. |
| `icarus run`, `xcelium run` | On by default. Add `--no-dev` to skip. |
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

Both simulators default to `sim` and run each declared top unless you pass
one explicitly. `--generate-only` writes files to `.vectra/<tool>/<top>/`
and skips execution.

- `vectra icarus run soc_tb` writes `edam.json`. Install `vectra[edalize]`,
  Make, `iverilog` and `vvp`.
- `vectra xcelium run soc_tb` writes `sources.f` and `run.sh`. It requires
  `xrun` for execution and `single_unit: true`.

## Slang

Install `vectra[slang]` and run `vectra slang soc -t synth 2>slang.log`.
PySlang skips blackbox inputs, writes diagnostics to stderr and exits
nonzero on errors. Pass extra arguments in `vectra.yaml`.

```yaml
slang:
  args: ["--timescale", "1ns/1ps", "--compat", "vcs"]
```

`--ignore-unknown-modules` hides **all** unresolved modules, including typos.
