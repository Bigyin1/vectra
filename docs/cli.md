# Vectra commands

Run commands next to `conanfile.py` or select a recipe with `--recipe`.
Put global options before the command. For example,
`vectra --log-level debug --log-file vectra.log xcelium elab soc_tb`
logs the preparation and elaboration steps. Use `--file-links` or
`--no-file-links` to override automatic file URLs when logging to a file.

For `rtl sources` and `slang`, use `-t NAME` when the selected RTL input
declares multiple targets. A single target is selected automatically.
Shell completion lists only targets declared in the local source manifest.
With `--input` it skips target and top suggestions to avoid fetching dependencies.

| Command | Result |
| --- | --- |
| `vectra rtl init demo.counter.rtl` | Create RTL templates with one `export` target and update `.gitignore`. |
| `vectra lock` | Refresh `conan.lock`. Add `--update` to check remote revisions. |
| `vectra tree` | Show scopes and options without installing binaries. Use `--json` for editor integration. |
| `vectra --remote NAME requirements demo.cpu/1.0` | Show direct dependencies recorded at publication. Use `--no-remote` instead of `--remote NAME` for the local cache. |
| `vectra install` | Write [`inputs.yaml`](recipes.md#dependency-installation) without generating RTL file lists. Use `--output-dir` to change the directory. |
| `vectra rtl targets --json` | List local targets and tops without installing inputs. |
| `vectra rtl sources -t synth -o sources.f` | Write the file list. Omit `-o` for stdout or use `--format yaml` for scripts. |
| `vectra rtl sources --input demo.soc -t synth -o soc.f` | Select a direct or transitive RTL input with the consumer's Conan options. |
| `vectra --remote NAME publish` | Publish the checkout or prepared files. |

The [VS Code extension](../editors/vscode/README.md) uses `vectra tree --json`
from the selected recipe directory. The result contains `output_manifest` (a declared
filename or null) and a `root` node. The extension enables RTL commands
when `root.pkg_types` includes `rtl`.
Nodes expose `ref`, `pkg_types`, `options`, `scope`, `editable`, `repeated`, `artifacts` and
`children`. Shared subtrees appear once. Add `--dev` to include test inputs.

`vectra requirements REF --json` returns the resolved recipe `ref`, its
published `pkg_types`, `requires` and `artifacts`. Pass a reference with a revision to follow a
specific dependency. The command reads Vectra metadata without running
the recipe or installing binaries. An empty list means no recorded direct
dependencies. A missing recipe or missing metadata produces an error.

Both JSON commands group published artifacts by role. File lists use paths
relative to the package's `artifacts/` directory or absolute paths for external
files. A directory has a single entry such as `{"directory": "rtl"}`. An empty
list means the role matched no files. The working recipe, editable inputs
and packages without published artifacts have an empty `artifacts` object.

## RTL target selection

`vectra rtl targets` prints one line per target followed by its declared tops.
Use `--json` for a result such as
`{"ref":"demo.cpu/1.0","targets":{"sim":["cpu_tb"],"synth":[]}}`.
The command reads the working source manifest without resolving dependencies.
With `--input demo.cpu` it resolves the same Conan graph as `rtl sources --input`
and reads the selected package's manifest. This can fetch missing packages
and Git sources. No prior `vectra install` is needed. The command leaves
`.vectra/inputs.yaml` untouched.

## Development dependencies

Only the working recipe contributes [`test_requires`](recipes.md#dependency-scopes).

| Commands | Development inputs |
| --- | --- |
| `install`, `rtl sources`, `rtl targets --input`, `tree`, `slang` | Off by default. Add `--dev`. |
| `xcelium`, `vcs` and `verilator` (all modes) | On by default. Add `--no-dev` to skip. |
| `lock` | Included. Conan checks version conflicts. |
| `publish` | Excluded from resolution and `conandata.yml` requirements. |

**For a simulation file list with verification packages, run**
`vectra rtl sources -t sim --dev`. The target selects files and `--dev` adds packages.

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

Install `vectra[edalize]` to generate simulation projects. Running them
requires Make and the chosen simulator. Simulation commands default to the `sim`
target. Use `-t NAME` to change it. Select one top by name or omit it to run
all declared tops in order.

| Xcelium | VCS | Action |
| --- | --- | --- |
| `vectra xcelium sim soc_tb` | `vectra vcs sim soc_tb` | Compile, elaborate and simulate. |
| `vectra xcelium elab soc_tb` | `vectra vcs elab soc_tb` | Stop after compilation and elaboration. |
| `vectra xcelium gui soc_tb` | `vectra vcs gui soc_tb` | Compile and start an interactive simulation. |

For a SystemVerilog testbench, Verilator 5 can build and run a native
executable with `--binary`. Install a C++ compiler alongside Verilator.
Only the `sim` command is available for this simulator.

```sh
vectra verilator sim soc_tb
```

### Simulation phases

| Invocation | [Hooks](sources-yaml.md#simulation-hooks) in execution order |
| --- | --- |
| `sim` or `gui` | `pre_build`, `post_build`, `pre_run`, `post_run` |
| `elab` | `pre_build`, `post_build` |
| `sim --run-only` or `gui --run-only` | `pre_run`, `post_run` |
| `--setup-only` | None |

Use `--flag NAME` or `--flag NAME=VALUE` to set [global RTL flags](sources-yaml.md#global-flags)
during setup or a full launch. Repeat for multiple flags. A prepared run
reuses the existing selection, so `--run-only` rejects `--flag` and `--setup-only`.
`rtl sources` and `slang` accept flags and never execute simulation hooks.

### Where simulation files go

Vectra creates `.vectra/` beside the selected recipe. Each simulation project
lives in `.vectra/<tool>/<target>/<top>/`. The middle directory is the RTL
target from `sources.yaml`. For example, `vectra xcelium elab soc_tb` uses
`xcelium/sim/soc_tb/` because the default target is `sim`. Use `-t regression`
to select another target. Declare each target you use in `sources.yaml`.

On a fresh checkout, these commands build an Xcelium snapshot and generate
a VCS project for the same top.

```sh
vectra install
vectra xcelium elab soc_tb
vectra vcs sim soc_tb -t regression --setup-only
```

The main files are grouped as follows.

```text
.vectra/
├── inputs.yaml
├── xcelium/
│   └── sim/
│       ├── tops.txt
│       └── soc_tb/
│           ├── edam.json
│           ├── Makefile
│           ├── xrun.f
│           └── .vectra-elab
└── vcs/
    └── regression/
        ├── tops.txt
        └── soc_tb/
            ├── edam.json
            ├── Makefile
            ├── vcs.f
            └── parameters.txt
```

- `vectra install` writes [`inputs.yaml`](recipes.md#dependency-installation)
  by default. Simulators resolve their own inputs, so you can skip this step.
  `vectra slang` and `vectra rtl sources` create no project directories.
- Vectra saves the selected tops in `tops.txt` before processing them in
  order. It writes one `edam.json` per top. Edalize generates the Makefile
  and tool files such as `xrun.f`, `vcs.f` or Verilator's `vectra_<top>.vc`.
- Make creates `.vectra-elab` after a successful build. The VCS example
  stops at generation, so it has no build marker or `simv` executable yet.

Make runs in the top directory. The simulator can leave build products,
logs and waveforms there. `elab`, `sim` and `gui` share that directory.
Generating a project again replaces its generated files and leaves other
top directories in place. Save any results you need before rerunning a test.

### Build once and rerun

The following commands elaborate once, then run in batch and GUI modes.

```sh
vectra xcelium elab soc_tb
vectra xcelium sim soc_tb --run-only
vectra xcelium gui soc_tb --run-only
```

Normal launches force a rebuild. `--run-only` runs `make sim-only` or
`make gui-only` in the existing project. It skips Conan resolution,
`sources.yaml` processing and Edalize generation. It uses the `run_args`
already in the Makefile. Changes to `--dev` or `--no-dev` have no effect.

Pass a top to run just that project. Without a top, Vectra replays the
selection saved in `.vectra/<tool>/<target>/tops.txt` during the last
preparation, in order. A preparation for a single top saves just that top.

Vectra checks the Makefile and build marker for every selected top before
starting the first simulation. An interrupted or failed build invalidates
the previous build marker. Rebuild after changing sources or build options.
To change only `run_args`, refresh the Makefile with `--setup-only`
before using `--run-only`. A change to the generated `edam.json`, including
a new file list or defines selected by flags, invalidates the build marker.
Changes to the contents of existing source files still require a manual rebuild.

### Generate a standalone project

`--setup-only` writes `edam.json`, the Edalize Makefile and tool options
to `.vectra/<tool>/<target>/<top>/` without starting Make. The default Make
target runs the requested mode. You can also choose another mode directly.

```sh
vectra vcs elab soc_tb --setup-only
cd .vectra/vcs/sim/soc_tb
make -B elab
make sim-only
make gui-only
```

Use `make -B sim` or `make -B gui` to rebuild and run in one command.
Verilator supports `sim` and `sim-only`. Avoid concurrent launches that
write to the same project directory.

### Stop a running simulation

On Linux and macOS, Ctrl+C sends `SIGINT` to the current Make process group,
including the simulator and workers that remain in that group. Vectra waits
up to 10 seconds, sends `SIGTERM`, then allows two more seconds before
`SIGKILL`. Press Ctrl+C again to force the group to stop immediately.
Vectra exits with status 130 and skips any remaining tops. A `SIGTERM` from
CI starts at the termination step and exits with status 143. Detached
processes that start a separate process group require their own cleanup.

Use `vectra --log-level status xcelium sim soc_tb` to see input preparation,
project generation, the Make target and elapsed times on stderr.

### Simulator options

Set [per-target tool options](sources-yaml.md#rtl-settings) in `sources.yaml`.
All three adapters require `single_unit: true` (the default). Vectra passes
`args` at build time and `run_args` only for `sim` and `gui`.

- Verilator reads `vectra_<top>.vc`, builds `V<top>` and runs it with `run_args`.
- Xcelium uses `xrun.f` and runs the snapshot with `xrun -R`.
- VCS uses Edalize's two-stage flow. One `vcs` invocation reads `vcs.f` and
  the ordered sources and builds `simv`. `elab` and `gui` enable `-debug_access+all`
  unless `args` already specifies debug access. For `gui --run-only`,
  first build with `elab` or `gui`, or supply debug access explicitly for `sim`.

## Slang

Install `vectra[slang]` and run `vectra slang soc -t synth 2>slang.log`.
PySlang skips blackbox inputs, writes diagnostics to stderr and exits
nonzero on errors. Pass extra arguments in [`sources.yaml`](sources-yaml.md#rtl-settings).

```yaml
targets:
  synth:
    filesets: [rtl]
    tools:
      slang:
        args: ["--timescale", "1ns/1ps", "--compat", "vcs"]
```

`--ignore-unknown-modules` hides **all** unresolved modules, including typos.
