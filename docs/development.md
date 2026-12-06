# Development and verification

The Conan 2.35 adapter lives in `src/vectra/_internal`.
[Flow design](flow-design.md) · [Experimental stub flow](stub-flow.md)

## Local checks

Use Python 3.10 or later and uv. `make install` installs the environment from
`uv.lock`.

| Command | What it does |
|---|---|
| `make check` | Runs Ruff and mypy |
| `make unit` | Runs tests that do not require a Conan server |
| `make integration` | Tests package publication and retrieval through a local Conan server |
| `make performance` | Measures SDK overhead and checks Conan operation counts |
| `make build` | Builds the wheel and source distribution |
| `make sources-schema` | Regenerates the JSON Schema for `sources.yaml` |

Tests use separate Conan homes and temporary servers on local ports. CI runs
the unit and integration suites with a combined coverage threshold of 95%.
A separate job writes benchmark results to `.benchmarks/results.json`.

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
