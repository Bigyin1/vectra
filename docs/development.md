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
`uv run --frozen pytest -m conan_remote`.

The performance suite measures SDK overhead and checks Conan operation counts.
CI uploads its JSON report as the `api-performance` artifact.

```sh
mkdir -p .benchmarks
uv run --frozen pytest tests/performance -m performance --benchmark-json=.benchmarks/results.json
```

## RTL corpus

The `rtl-corpus` CI job tests pinned revisions of PULP AXI and common_cells
with Verilator. The test publishes both through a temporary Conan registry,
resolves the crossbar's RTL inputs in a fresh cache, and elaborates the
upstream two-port AXI-Lite crossbar configuration. It checks dependency
ordering, SystemVerilog package ordering, and target-specific inputs.

With Verilator installed, run the same check locally.

```sh
bash scripts/fetch-rtl-corpus.sh
uv run --frozen pytest tests/test_rtl_corpus.py
```

The fetch script places the upstream checkouts in the Git-ignored
`rtl-corpus/` directory. The regular test suite skips the corpus test when
this directory is absent. To use checkouts in another directory, set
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
