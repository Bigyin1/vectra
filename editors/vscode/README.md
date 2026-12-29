# Vectra for VS Code

Use the Vectra activity bar icon to inspect a hardware project, switch
between Conan recipes, and run tools from the selected recipe directory.
The extension requires a trusted workspace, VS Code 1.108 or newer and
a Vectra CLI with `tree --json`, `requirements --json` and `rtl targets --json`.
Install the CLI from the same checkout as the extension.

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
  for a recipe with `sources.yaml` to export a file list or run Slang. Expand **Xcelium** or **VCS** for **Sim**,
  **Elab** and **GUI**. The play button follows the same menu.
- **Dependencies** shows the resolved tree. Hover to see complete references.
  Right-click a direct or transitive input with `sources.yaml` and choose **Export RTL File List…**
  to save its `.f` file. The picker resolves the input through Conan using
  the selected recipe's lockfile and **Dev inputs** setting. This can fetch
  missing packages and sources. If the revision changed, refresh the tree.
- **Packages** searches installed and published versions. Use the versions
  button on a dependency to search its name and mark its selected revision.

## Navigate dependencies

Use **Choose Dependency View…** in the **Dependencies** toolbar. VS Code
remembers the choice for each recipe.

- **Full tree** shows the paths from the recipe to its dependencies.
- **Direct dependencies** shows only packages requested by the recipe.
- **Flat list** lists each resolved reference once, keeping Conan tools separate.
- Select a package type to list matching dependencies at any depth. Types
  come from the packages in the current graph.

Changing the view uses the loaded graph and preserves artifact lists and
update results. Update checks still cover the entire resolved graph.

Right-click a dependency to **Show in conan.lock**, **Copy Package Name**
or **Copy Reference Without Revision**. The copy icon keeps the full
reference. Lockfile navigation selects the exact entry without editing it.

## Configure a recipe

Open **Recipe → Configuration**. The workspace remembers settings separately
for each recipe. Saving the recipe, lockfile or source manifest refreshes the panel.

- **Target** lists the targets in `sources.yaml`. A single target is automatic.
  With several targets, select one here or at the first launch.
- **Top** selects one module or all declared tops for that target. If none are
  declared, enter a module name for Xcelium or VCS.
- **Dev inputs** controls the tree, install, export, Slang and both simulators.
  It starts off. Enable it for test dependencies, including when simulating
  from the extension. Both simulator commands default to `--dev` in the CLI.
- **Exclude macros** applies to file list export and Slang.
- **Simulators · Setup only** prepares an Xcelium or VCS project without
  launching the simulator.

While a simulation is running, press Ctrl+C in its task terminal or click
**Stop Simulation** in the Recipe toolbar. With multiple running simulations
you can choose which one to stop. On macOS and Linux, a second stop request
forces the selected simulation group to exit.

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
   The picker remembers the last ten patterns in the workspace and the last
   source selection per folder. The first search defaults to the local cache.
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

Use Node.js 24 and npm in `editors/vscode`. Run `npm ci`, then `npm run lint`
and `npm test`. CI runs both checks. ESLint uses TypeScript project information
to check promises, unsafe casts, CLI response handling and exhaustive switches.
It also checks the JavaScript tests. Warnings fail the lint check.

With the `vsce` CLI installed, `npm run package` creates `vectra.vsix`.
For a development session use `code --extensionDevelopmentPath="$PWD" PROJECT`.

The optional Extension Host test uses Vectra with the `edalize` extra.
It checks revisions, recipe switching, installs and project generation for Xcelium and VCS.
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
