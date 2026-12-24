# Vectra for VS Code

Use the Vectra activity bar icon to inspect a hardware project, switch
between Conan recipes, and run tools from the selected recipe directory.
The extension requires a trusted workspace, VS Code 1.108 or newer and
a Vectra CLI with `tree --json` and `requirements --json`. Install the CLI from the same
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

- **Recipe** shows the reference, package types, options, recipe path and available files.
  Open the recipe, lockfile, source manifest, declared output manifest or
  generated inputs. Use **Refresh lockfile** to create a missing lockfile.
  **Install inputs** runs Vectra in a VS Code task. Expand **Commands → RTL**
  to export a file list or run Slang. Expand **Xcelium** there for **Sim**,
  **Elab** and **GUI**. The play button follows the same menu. Enter a target
  for file list export and Slang when several are declared. Xcelium uses
  `sim` if left empty. Other recipes can export a list
  from a direct or transitive RTL input. The recipe and its input types determine the
  available commands, regardless of package names.
- **Dependencies** shows the selected recipe and its resolved tree.
  Hover to see full references with revisions. Shared subtrees expand
  at their first occurrence. The beaker toggles development inputs for
  the tree, install, file lists and Slang. Simulators use their normal
  CLI defaults. Refresh after changing a dependency or editing a lockfile.
- **Packages** searches installed and published versions. Use the versions
  button on a dependency to search its name and mark its selected revision.

## Check for dependency updates

In **Dependencies**, run **Check Dependency Updates** and choose the local
cache or one enabled remote. The check covers the displayed dependency tree,
including shared dependencies once. It skips editable packages while still
checking their published children. You can cancel the check.

- `↑ 1.10` indicates a newer version according to Conan's version range rules.
- `↑ Revision 87ac23de` indicates a newer recipe revision of the same version.
- `Up to date` applies only to the selected source. Missing revisions and
  ambiguous timestamps appear separately. For failed checks see **Vectra Output**.

The check only runs on request and uses Conan listings. It leaves the recipe
and lockfile unchanged and does not check binary availability or compatibility.
Refreshing the recipe clears the results.

## Explore published dependencies and artifacts

1. Search for a name or glob such as `demo.cpu`, `demo.*` or `demo.cpu/1.*`.
2. Select **Local Cache**, one or more enabled Conan remotes, or both.
   The cache is preselected. With no enabled remotes, search runs locally.
   Check `conan remote list` in the same Conan home if a registry is missing.
3. Expand a source, package and version to list recipe revisions by date.
   `latest` marks the newest known revision in that source. `selected` marks a
   reference from the resolved tree or the dependency used to start the search.
   Hover to see the full reference or use the copy button.
4. Expand a revision to see its published dependencies and package types.
   Each child follows the exact reference recorded at publication.
   Expand **Artifacts** under a revision in **Packages** or a resolved
   package in **Dependencies**. Each row shows an output role and its file or
   directory. Expand a multi-file role to see individual paths. Hover for the
   path inside the package. External files show their absolute paths.

The view uses the roles and paths recorded at publication. Expanding
**Artifacts** makes no requests, installs no packages and never probes
external paths. Packages without published outputs have no **Artifacts** row.

Listing revisions only reads the index. Expanding a remote revision can cache a
recipe, without installing binaries or fetching Git checkouts. Local searches
stay offline even when a dependency is missing. Dependency browsing requires
Vectra publication metadata. It includes runtime and private build inputs
without scope labels. Development inputs belong to the working recipe only.
Repeat the search to refresh results.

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

The Packages view uses `conan list` and lets you choose sources independently.
Install optional simulation or Slang dependencies in the same environment
as the CLI. Task output appears in the terminal. Use **Show Vectra Output**
to inspect a failed query.

## Development

From `editors/vscode` with Node.js, npm and the `vsce` CLI installed, run
`npm ci`, `npm test` and `npm run package`. The output is `vectra.vsix`.
For a development session use `code --extensionDevelopmentPath="$PWD" PROJECT`.

The optional Extension Host test exports sample recipe revisions, checks updates and runs an install.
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
