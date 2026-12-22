# Development and verification

[Documentation](README.md) · [Flow development](advanced/README.md) · [Experimental stub flow](stub-flow.md)

## Local checks

The repository pins Python 3.10 for development. uv installs
`pyslang-py310==12.2.0` from PyPI. The distribution provides the
`pyslang` module. Python 3.10 wheels are available for macOS and Linux
x86-64. Other platforms may need a C++ toolchain to build from source.

```sh
uv sync --frozen
```

Install prek with `uv tool install prek`, then activate the Git hooks with
`prek install`. If you already use pre-commit, run `pre-commit install`.
Ruff checks staged Python files using the project's locked environment.
Actionlint checks staged YAML files in `.github/workflows/`.

```sh
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen pytest
uv build --all-packages
```

Tests use separate Conan homes and temporary servers on local ports. CI
requires 95% coverage across the unit and integration suites. To run only the
tests marked as registry integration tests, run
`uv run --frozen pytest -m 'conan_remote and not rtl_corpus and not aegis'`.
The [Aegis integration suite](../examples/aegis-flow/README.md#run-locally)
uses Dart and ROHD in a separate CI job.

The performance suite measures SDK overhead and SystemVerilog package sorting.
It also checks the number of Conan commands and PySlang compilations.
CI uploads its JSON report as the `api-performance` artifact.

```sh
mkdir -p .benchmarks
uv run --frozen pytest tests/performance -m performance --benchmark-json=.benchmarks/results.json
```

## RTL resolution

The [RTL adapter](../extensions/rtl/src/vectra_rtl/_internal/resolution/adapter.py)
collects runtime inputs from a tool context or a catalog. It stops at excluded
macros before fetching files and captures the selected components, their
direct dependencies, options and macro metadata in dependency order.
Target selection and file list assembly use this snapshot. Keep Conan
queries in the adapter so target changes can be tested independently.

## RTL corpus

The dedicated `rtl-corpus` CI job runs tests marked `rtl_corpus` with Verilator.

- The AXI-Lite crossbar test publishes pinned PULP AXI and common_cells releases
  through a temporary Conan registry, resolves their RTL in a fresh cache, and
  elaborates the upstream crossbar with two ports. It checks dependency
  ordering, SystemVerilog packages, and target-specific inputs.
- The CVA6 test uses the RV64 configuration in the PULP EDA Benchmarks 0.2.0
  RTL archive. It splits the release filelist into a CVA6 project and four
  Conan packages for AXI, common_cells, CVFPU and its divide/square-root unit.
  One glob selects the active core packages with unused variants excluded.
  Vectra moves `config_pkg.sv` before its users inside this group and supplies
  all 196 RTL inputs to Verilator.
- The Cheshire SoC test uses the same archive. It publishes the selected
  benchmark dependencies as 24 Conan packages and resolves them from a fresh
  cache. It verifies that shared packages such as AXI and common_cells
  contribute their files once and elaborates the SoC with 434 RTL inputs.
- The VeeR EH1 test generates the upstream AHB-Lite configuration with Perl
  and compiles the core and its testbench with Verilator. Its first File Set contains only
  `common_defines.vh` so its macros are visible to the packages and modules, as in
  the upstream ModelSim single-unit configuration.
  [Upstream VeeR EH1 configuration](https://github.com/chipsalliance/Cores-VeeR-EH1/blob/d04b1c7ae675a63dc4307cacfd10547ec937b928/veer.core)

The [local single-unit corpus](../tests/rtl_corpus/single_unit/README.md)
contains complete designs, performance workloads and small reproductions of
ordering problems. Its files live in the repository. You can expand a project
for inspection without running pytest or fetching any upstream checkouts.

```sh
uv run --frozen python -m tests.rtl_corpus.projects packet-router .build/packet-router
uv run --frozen pytest tests/test_single_unit_projects.py
uv run --frozen pytest -m performance tests/performance/test_single_unit_order.py
uv run --frozen pytest -m rtl_corpus tests/rtl_corpus/test_synthetic_single_unit.py
```

CI uses the Verilator 5.48 wheel. Run the same check locally with a compatible
`verilator` or `verilator-cli` on your PATH.

```sh
bash scripts/fetch-rtl-corpus.sh
uv run --frozen pytest -m rtl_corpus tests/rtl_corpus
```

The fetch script places the upstream checkouts and verified benchmark archive
contents in the Git-ignored `rtl-corpus/` directory. The regular test suite
excludes the `rtl_corpus` marker. To use checkouts in another directory, set
`VECTRA_RTL_CORPUS_DIR` to that directory.

## Core code map

Flow code imports `Catalog`, `Workspace`, records and recipes from the
corresponding `vectra.api` modules. Import `PackageRecipe` from `vectra.api.recipes` and
`RtlRecipe` from `vectra_rtl.recipes` in checked-in Conan recipes.

Follow a request through these packages under `src/vectra`.

- `_internal/conan` runs Conan 2.35 commands, captures diagnostics and
  handles native graph data, locks, registry queries and workspaces.
- `_internal/packages` maps that graph to Vectra records. A lookup can
  return metadata alone, fetch files or locate a recipe inside a Git checkout.
  Graph lookups use the version as part of the key and check any requested
  revision against Conan's selection.
- `api/recipes.py` defines the common package recipe.
  `_internal/publication` pins direct requirements and
  snapshots declared artifacts for export and upload. `hooks.py` supplies
  working and editable behavior. `binary.py` is the template for the
  standalone `conanfile.py` staged during publication. Keep the import path
  for graph resolution and installation independent of the publishing flow.
- `api/runtime/context.py` provides tool inputs. `dependencies.py` handles
  queries on the shared graph. `execution.py` owns execution and publication.
  `api/package.py` defines `Package`, `Interface` and `Result`.
- `tools/cli.py` exports the reusable Typer commands. `tools/common` holds
  shared options and context managers. `tools/conan` handles locks, trees
  and workspaces.
- `testing/server.py` owns the temporary registry process.
  `testing/configuration.py` prepares isolated client homes and profiles.
  The stub flow exercises these APIs as an external consumer.


## Python extensions

The uv workspace includes the [extensions](api/extensions.md) in `extensions/`
and the [SoC](stub-flow.md) and [FPGA](../examples/aegis-flow/README.md) examples.
The development group installs them together. Build the distributions with
`uv build --all-packages`.
CI checks the installed core first, then adds extensions and runs the example CLI.

## RTL code map

`extensions/rtl/src/vectra_rtl/tools` implements RTL project initialization,
completion and checks.

The [RTL API](api/rtl.md) prepares tool inputs. See [package sorting](rtl/compilation.md)
and [optional validation](rtl/slang.md).

Inside `vectra_rtl._internal`, follow the inputs through these modules.

- `sources` reads one component's manifest, selects File Set cases and expands
  paths. Shell completion uses this layer without resolving a Conan graph.
- `resolution` selects dependency targets, runs component hooks and merges
  sources in dependency order. The shared `model` module holds the tool inputs
  and the original File Set boundaries.
- `ordering` scans compiled files and sorts packages by import.
- `slang.pipeline` checks the final inputs once for the optional CLI report.

## Source schema

Regenerate the editor schema after changing the `sources.yaml` model.

```sh
uv run --frozen python - <<'PY'
import json
from pathlib import Path

from vectra_rtl._internal.sources.manifest import SourcesManifest

schema = json.dumps(SourcesManifest.model_json_schema(), indent=2)
Path("schemas/sources.schema.json").write_text(schema + "\n", encoding="utf-8")
PY
```

## Integration tests for your flow

Install `vectra[testing]`. The `environment(tmp_path)` context starts a local
Conan server and stops it when the test ends. Use `sandbox.new_catalog()` to
retrieve a published result from a client with a separate cache.

```python
from pathlib import Path

from vectra.api.runtime import Context
from vectra.testing import environment


def test_published_artifact(tmp_path: Path, recipe_path: Path) -> None:
    with environment(tmp_path) as env:
        recipe = env.catalog.read_recipe(recipe_path)
        published = env.catalog.prepare(recipe, expected=Context).publish()

        downloaded = env.new_catalog().get(published.ref)
        assert downloaded.files["cpu.gds"].is_file()
```

The `recipe_path` fixture supplies a stage recipe with declared files and no transformation and its adjacent
`conan.lock`. Prepare any dependencies and output files before publishing.
[Multi-repository integration test](../tests/test_stub_flow.py)
