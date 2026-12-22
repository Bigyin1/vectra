# Everyday commands

[Documentation](README.md) · [Project settings](configuration.md) · [Build a CLI](advanced/cli.md)

Vectra supplies commands for a flow to register. The examples use the
[stub flow executables](advanced/stub-run.md). Use `--help` to
see which commands your flow exposes. The stub CLIs offer
`--install-completion` and `--show-completion` at the root.

```sh
vectra-stub-rtl lock
vectra-stub-rtl tree
vectra-stub-rtl --log-level status tree --recipe conanfile.py
```

## Recipe commands

| Command | Arguments and options | Result |
|---|---|---|
| `lock [RECIPE] [--dev]` | Optional positional recipe path. `--update` checks for newer revisions and refreshes metadata for available binaries. | Creates or refreshes `conan.lock` next to the recipe. Without `--update`, Conan uses locally cached revisions when available. |
| `tree [--dev] [--explain-pins]` | `--recipe FILE` | Shows the Conan dependencies resolved using the recipe's lockfile. `(*)` marks a subtree shown earlier. `(editable)` marks a workspace dependency. |

Both commands default to `./conanfile.py`. Create and commit `conan.lock`
before adding editable dependencies. `lock` requires a profile and rejects
active editables. `tree` uses the existing lockfile and respects
active editables. `tree` shows resolved options such as `demo.cells/1.0 [tracks=9]`
without downloading binaries or checking out Git sources. Typed direct
inputs show their scope, any explicit pin and the local group when declared. The `Inherited pins` branch
names the stage that supplied each constraint, even if the package is
absent from the current input list.

```text
demo-soc--synth/1.0
├── demo-soc--dft-rtl/1.0 [build]
├── demo-cpu--pnr/1.0 [build, pinned]
└── Inherited pins
    └── demo-cpu--pnr/1.0 via demo-soc--dft-rtl/1.0
```

Use `tree --explain-pins` to replace the summary with a trace of both local
and inherited pins. The trace reads binary metadata without downloading archive contents. A pin declared
by several stages shows every source, with `(*)` marking a shared ancestor.
`Earlier history unavailable` identifies where the recorded chain ends.

```text
└── Pinned dependencies
    └── demo-cpu--pnr/1.0
        ├── [declared here]
        └── demo-soc--dft-rtl/1.0
            └── demo-soc--rtl/1.0
                └── [declared here]
```

For RTL, see [`init`](rtl/README.md#create-and-check-a-project) and
[`slang`](rtl/slang.md).

Use `lock --dev` to extend an existing lock with the working recipe's
development inputs (`dev` scope). Combine it with `--update` to resolve afresh. `tree --dev`
shows the extended graph. A normal `lock` regenerates only the regular
graph. A [pinned input](api/recipes.md#shared-constraints) participates
in an ordinary lock even when only a development tool uses its files.
The label `[dev, pinned, constraint only]` means the input is hidden from
`ctx.dev_inputs` in an ordinary run. Conan still resolves its runtime
requirements in the same host graph. A version conflict there can stop a
regular `lock`. Keep private implementation inputs of a layout in `build`.
Leave a development input unpinned if only `--dev` should resolve it.

## Workspace commands

Workspace commands take `--project-dir DIR` after the subcommand. It defaults
to the current directory and identifies the project with `conanws.yml`.

| Command | What it does |
|---|---|
| `init` | Creates the native Conan workspace. |
| `add RECIPE_DIR` | Registers a local directory containing `conanfile.py` as editable. Initializes the workspace if needed. |
| `open REF [--directory CHECKOUT]` | Opens the published Git checkout and registers the package's recipe subdirectory as editable. With no checkout path, the repository is placed beside the workspace project. |
| `list` | Prints registered package references and their recipe directories. |
| `remove RECIPE_DIR` | Removes the editable registration and preserves the checkout. |

```sh
vectra-stub-workspace add ../stdlib/rtl --project-dir .
vectra-stub-workspace list
```

The `open` command uses the published Git URL and commit. Packages from the
same repository and commit can share a checkout. When you already have the
checkout, use `add` with the directory containing the desired recipe.

## Conan and logging options

The stub team CLIs and workspace CLI accept these options before the subcommand.

| Option | Meaning |
|---|---|
| `--conan-home PATH` | Select a Conan home. With the flag omitted, Conan checks `.conanrc`, then `CONAN_HOME`, then `~/.conan2`. |
| `--remote NAME` | Select a configured Conan remote. Specify one when multiple remotes are enabled. |
| `--log-level LEVEL` | Set Vectra and Conan verbosity. Choose `quiet`, `warning` (default), `status`, or `debug`. |
| `--log-file PATH` | Append diagnostics from command execution to a file while keeping them on stderr. |

### Selecting Conan profiles

The Vectra commands use Conan's default profiles for the selected Conan home.
Conan tries the environment variable first, then the setting in that home's
`global.conf`, then the profile named `default`.

| Conan context | Override for one invocation | Persistent setting in `global.conf` |
|---|---|---|
| Host | `CONAN_DEFAULT_PROFILE` | `core:default_profile` |
| Build | `CONAN_DEFAULT_BUILD_PROFILE` | `core:default_build_profile` |

For each context, use a profile name from the selected home's `profiles/`
directory or an absolute path to a profile file.

```sh
CONAN_DEFAULT_PROFILE=rtl-host CONAN_DEFAULT_BUILD_PROFILE=build \
  vectra-stub-rtl --log-level status slang -t synth
```

Vectra uses the same profile settings for `lock`, dependency resolution and
publication. The native Conan flags `--profile:host` and `--profile:build` are
available when invoking `conan` directly. For a fresh Conan home, use
`conan profile detect` with that home to create a default profile.

### Logging

| Level | What you see |
| --- | --- |
| `quiet` | Errors |
| `warning` | Errors and warnings, including [package order warnings](rtl/compilation.md#sort-packages-only) |
| `status` | Profiles, target, tops, dependency counts and phase timings |
| `debug` | Each component's effective target, File Sets and detailed compiler steps |

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log slang -t synth
```

Progress and diagnostics go to stderr. `--log-file` appends a copy without
ANSI colors. Search for `Resolve RTL components` or `slang start`,
then fold the indented sections in your editor. At `debug` level, the
[Slang report](rtl/slang.md#slang-report) also lists package moves and include events.

With a log file, VS Code can open locations such as
`file:///work/rtl/top.sv#L12,7` using Cmd+click or Ctrl+click. Set
[`diagnostics.file_links`](configuration.md#diagnostics) to override this behavior.

`CONAN_LOG_LEVEL` controls Conan's verbosity independently. Vectra masks URL
credentials in Conan errors and warnings. Review tool output before sharing logs.
