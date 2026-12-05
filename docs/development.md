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

from vectra.api.records import Ref
from vectra.testing import environment


def test_published_artifact(tmp_path: Path) -> None:
    with environment(tmp_path) as sandbox:
        ref = Ref("test.cpu.be.result/1.0")
        package = sandbox.package(ref, files={"cpu.gds": b"layout"})
        published = sandbox.publish(package)

        downloaded = sandbox.new_catalog().get(published.ref)
        assert downloaded.files["cpu.gds"].read_bytes() == b"layout"
```

To exercise checked-in recipes, pass the project tree as `projects` and list
the relative paths to Git repositories in `repositories`.
[Multi-repository integration test](../tests/test_stub_flow.py)
