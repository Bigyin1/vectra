# Vectra for VS Code

Use the Vectra activity bar icon to inspect a hardware project, switch
between Conan recipes, and run tools from the selected recipe directory.
The extension requires a trusted workspace, VS Code 1.108 or newer and
a Vectra CLI with `vectra tree --json`. Install the CLI from the same
checkout as the extension.

## Getting started

1. Install Vectra with `python -m pip install .` from the repository root.
   Configure a Conan profile and any required remotes as for the CLI.
2. Install `vectra.vsix` with **Extensions → Install from VSIX…**.
3. Open a workspace folder and select **Vectra** in the activity bar.
   Choose **Select Recipe** or right-click a `conanfile.py` in Explorer.
   A single recipe is selected automatically. The selection is saved per
   workspace and stays fixed when changing editor tabs.

## Views

- **Recipe** shows the reference, options, recipe path and available files.
  Open the recipe, lockfile, source manifest, declared output manifest or
  generated inputs. Use **Refresh lockfile** to create a missing lockfile.
  **Install inputs** runs Vectra in a VS Code task. Expand **Commands → RTL**
  to export a file list or run Slang. Expand **Xcelium** there for **Sim**,
  **Elab** and **GUI**. The play button follows the same menu. Enter a target
  or leave it empty for the CLI default. Other recipes can export a list
  from a direct RTL input. The recipe and its input types determine the
  available commands, regardless of package names.
- **Dependencies** shows the selected recipe and its resolved tree.
  Hover to see full references with revisions. Shared subtrees expand
  at their first occurrence. The beaker toggles development inputs for
  the tree, install, file lists and Slang. Simulators use their normal
  CLI defaults. Refresh after changing a dependency or editing a lockfile.
- **Packages** searches the local Conan cache or one enabled remote.
  Search by name or glob, for example `demo.cpu`, `demo.*` or
  `demo.cpu/1.*`. Use the versions button on a tree node to search
  that package directly. The check marks the selected recipe version.
  Copy a reference from either view. Browsing does not modify requirements.

## Environment

The extension uses the workspace folder's `.venv` if it contains Vectra,
then falls back to PATH. For other environments set the following user
settings as needed. When connected to a remote workspace, configure the
tools on the extension host.

| Setting | Meaning |
| --- | --- |
| `vectra.executable` | Path to the Vectra executable |
| `vectra.conanExecutable` | Conan executable, normally found alongside Vectra |
| `vectra.conanHome` | Optional Conan home shared by both commands |
| `vectra.remote` | Registry name for Vectra when multiple remotes are enabled |

The Packages view uses `conan list` and asks for a source independently.
Install optional simulation or Slang dependencies in the same environment
as the CLI. Task output appears in the terminal. Use **Show Vectra Output**
to inspect a failed query.

## Development

From `editors/vscode` with Node.js, npm and the `vsce` CLI installed, run
`npm ci`, `npm test` and `npm run package`. The output is `vectra.vsix`.
For a development session use `code --extensionDevelopmentPath="$PWD" PROJECT`.

The optional Extension Host test creates two recipes and runs an install.
Use an empty disposable workspace, a separate VS Code profile, and a
test Conan home with a default profile. Run the following in a POSIX shell
with Vectra and Conan on PATH.

```sh
temp=$(mktemp -d)
export CONAN_HOME="$temp/home"
conan profile detect
mkdir "$temp/work"
code --user-data-dir="$temp/profile" --extensions-dir="$temp/extensions" \
  --extensionDevelopmentPath="$PWD" --extensionTestsPath="$PWD/test/host.cjs" \
  "$temp/work"
```
