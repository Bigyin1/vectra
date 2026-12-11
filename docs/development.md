# Development and verification

The Conan 2.35 adapter lives in `src/vectra/_internal`.
[Flow design](flow-design.md) · [Experimental stub flow](stub-flow.md)

## Local checks

Use Python 3.10 or later and uv. Install the environment from `uv.lock`.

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
uv build
```

Tests use separate Conan homes and temporary servers on local ports. CI
requires 95% coverage across the unit and integration suites. To run only the
tests marked as registry integration tests, run
`uv run --frozen pytest -m 'conan_remote and not rtl_corpus'`.

The performance suite measures SDK overhead and checks Conan operation counts.
CI uploads its JSON report as the `api-performance` artifact.

```sh
mkdir -p .benchmarks
uv run --frozen pytest tests/performance -m performance --benchmark-json=.benchmarks/results.json
```

## RTL corpus

Tests in `tests/rtl_corpus/` use the `rtl_corpus` marker. The dedicated
`rtl-corpus` CI job runs them with Verilator.

- The AXI-Lite crossbar test publishes pinned PULP AXI and common_cells releases
  through a temporary Conan registry, resolves their RTL in a fresh cache, and
  elaborates the upstream crossbar with two ports. It checks dependency
  ordering, SystemVerilog packages, and target-specific inputs.
- The CVA6 test uses the RV64 configuration in the PULP EDA Benchmarks 0.2.0
  RTL archive. It splits the release filelist into a CVA6 project and four
  Conan packages for AXI, common_cells, CVFPU and its divide/square-root unit.
  Vectra resolves the shared dependencies once, moves a deliberately reordered
  config package before its users, and supplies all 196 RTL inputs to Verilator.

- The Cheshire SoC test uses the same archive. It publishes the selected
  benchmark dependencies as 24 Conan packages and resolves them from a fresh
  cache. It verifies that shared packages such as AXI and common_cells
  contribute their files once and elaborates the SoC with 434 RTL inputs.
- The VeeR EH1 test generates the upstream AHB-Lite configuration with Perl
  and compiles the core and its testbench with Verilator. Its source list puts
  `common_defines.vh` first so its macros are visible in later files, as in
  the upstream ModelSim single-unit configuration.
  [Upstream VeeR EH1 configuration](https://github.com/chipsalliance/Cores-VeeR-EH1/blob/d04b1c7ae675a63dc4307cacfd10547ec937b928/veer.core)

- The synthetic acquisition pipeline generates more than 250 HDL inputs
  across 12 channels, two targets, and two model libraries. It exercises
  macro aliases, package headers discovered transitively, and a globbed
  header that belongs only in a textual include. It drops 144 unused models
  per target and sends both target variants to Verilator.
- The synthetic packet router has 203 ordinary SystemVerilog inputs and one
  shared reset macro header. It checks package ordering and header discovery
  through the configured `order` mode, then verifies that a second ordering
  pass produces the same list and Verilator accepts it.

The regular suite also generates a 119-file registered datapath with two
lane implementations. It checks source ordering, configuration-specific
narrowing, and ambiguous macro preludes. A separate test checks chains of four
and five package headers at the reordering trial limit. These fixtures need no upstream
checkouts. Run the synthetic tests with a Verilator executable on PATH for
the corpus case.

```sh
uv run --frozen pytest tests/test_single_unit_projects.py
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

## Source schema

Regenerate the editor schema after changing the `sources.yaml` model.

```sh
uv run --frozen python - <<'PY'
import json
from pathlib import Path

from vectra._internal.rtl.manifest import SourcesManifest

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

from vectra.testing import environment


def test_published_artifact(tmp_path: Path, recipe_path: Path) -> None:
    with environment(tmp_path) as env:
        recipe = env.catalog.read_recipe(recipe_path)
        published = recipe.publish(env.catalog)

        downloaded = env.new_catalog().get(published.ref)
        assert downloaded.files["cpu.gds"].is_file()
```

The `recipe_path` fixture supplies your checked-in recipe and its adjacent
`conan.lock`. Prepare any dependencies and output files before publishing.
[Multi-repository integration test](../tests/test_stub_flow.py)
