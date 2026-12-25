# Development and verification

## Local checks

Use Python 3.10 and uv. Optional Git hooks run Ruff and actionlint.
Enable them with `prek install` or `pre-commit install`.

```sh
uv sync --frozen
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen pytest
uv build
```

The default suite includes temporary Conan servers and isolated caches.
Install Verilator 5, Make and a C++ compiler to run the SystemVerilog
simulation tests locally. CI runs them with the Edalize adapter.
CI requires 95% coverage. Benchmarks and the RTL corpus run separately.

## RTL internals

Start at `_internal/rtl/inputs.py` for `source_list()`. The `sources` package
reads one manifest and expands its File Sets. The `resolution` package
selects Conan dependencies and targets, combines the File Sets in dependency
order and sorts SystemVerilog packages within each set.

The resulting `SourceList` feeds the exporters in `formats.py` and the
adapters in `tools`. Each simulator configures one Edalize project per top.
The CLI selects the simulator and passes its vendor to the entire RTL graph.

## Property tests

The default suite runs [Hypothesis tests](../tests/properties) for mixed Git
and packaged source paths, artifact publication and SystemVerilog package
ordering. Each example uses a fresh temporary tree or checks paths in memory.
These tests do not start a Conan server.

Run only these tests or increase the budget from 100 to 2,000 examples per
property with the extended profile.

```sh
uv run --frozen pytest tests/properties
uv run --frozen pytest tests/properties --hypothesis-profile=extended --hypothesis-show-statistics
```

For a reproducible run, add `--hypothesis-seed=42` and reuse the same
profile and dependency versions. Keep any minimal failing example
as a regression test when fixing the bug.

## Integration tests

Run `uv run --frozen pytest -m 'conan_remote and not rtl_corpus'` for
registry tests. The [SoC test](../tests/test_install.py) publishes the
[example packages](../examples/projects) in dependency order.

For external tests, install `vectra[testing]`. Start a local server with
[`with environment(tmp_path) as env:`](../src/vectra/testing/sandbox.py)
from `vectra.testing`. Call `env.new_catalog()` for a fresh consumer cache.

## Benchmarks

Measure cached installation and SystemVerilog package sorting.

```sh
mkdir -p .benchmarks
uv run --frozen pytest tests/performance -m performance --benchmark-json=.benchmarks/results.json
```

## RTL corpus

The [local designs](../tests/rtl_corpus/single_unit/README.md) need no downloads.

```sh
uv run --frozen python -m tests.rtl_corpus.projects packet-router .build/packet-router
uv run --frozen pytest tests/test_single_unit_projects.py
```

For the full suite including AXI, CVA6, Cheshire and VeeR EH1, install Perl
and put `verilator` or `verilator-cli` on your PATH. Set `VECTRA_RTL_CORPUS_DIR`
to reuse an existing corpus, or fetch it into `rtl-corpus/`.

```sh
bash scripts/fetch-rtl-corpus.sh
uv run --frozen pytest -m rtl_corpus tests/rtl_corpus
```

## Source schema

Regenerate the editor schema after changing the `sources.yaml` model.

```sh
uv run --frozen python - <<'PY'
import json
from pathlib import Path

from vectra._internal.rtl.sources.manifest import SourcesManifest

schema = json.dumps(SourcesManifest.model_json_schema(), indent=2, sort_keys=True)
Path("schemas/sources.schema.json").write_text(schema + "\n", encoding="utf-8")
PY
```
